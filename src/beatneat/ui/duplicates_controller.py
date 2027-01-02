"""The Duplicates workspace's work, off the GUI thread (0.8.10).

The workspace (``ui/duplicates_workspace.py``) only shows; this controller runs the shared
automation operations of the duplicate-copies rule, the same as the HTTP API, MCP and the
terminal:

* ``library.duplicates.audit`` lists a page of groups (read-only; Compare more pages on);
* ``library.duplicates.remove.preview`` plans the selected group's removal for the comparison:
  the Plex rating and plays of each copy and what the removal carries to the kept copy, and the
  plan's ``confirmation_id`` (read-only). A copy the user chose to keep is ``keep``; a copy whose
  "Remove this copy" is cleared is left out of ``paths``, so it is kept;
* ``duplicates.verify`` (``paths``) checks the copies' bytes (read-only);
* ``library.duplicates.remove.execute`` removes the copies after the one structured confirmation
  (``ui/write_confirmation.py``, kind ``remove``): the carry of reviewed tags, Plex rating,
  plays, collections, labels, playlist entries and rating frames to the kept copy, then the
  Windows Recycle Bin or verified managed recovery, never a permanent deletion;
* ``library.duplicates.restore`` is the completion message's Undo, after its own confirmation.

0.8.61: the comparison has Start, Pause, Continue and Cancel. Pause holds after the groups in
progress and keeps the comparison's checkpoint on disk
(``automation/duplicate_compare_checkpoint``), also when the window closes; Continue picks up at
the next group, after a restart too; Start asks "Continue from group N of M" or Start over when a
paused comparison exists; Cancel asks, then discards the progress
(``ui/duplicates_compare_dialogs``).

Each kind of work has one slot; a result for a group that is no longer selected is dropped.
``shutdown`` stops listening when the window closes; a removal or restore still running keeps
the window open until it ends (``write_running``).
"""

from __future__ import annotations

import threading
import time
import traceback
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import suppress
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path, PureWindowsPath
from typing import Any, cast
from uuid import uuid4

from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QImage
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QInputDialog,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.duplicate_history import verified_page
from beatneat.application.removal_playlists import PlaylistRemovalChoice
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.automation.duplicate_compare_checkpoint import (
    CancelTakenBack,
    ComparisonCheckpoint,
)
from beatneat.automation.duplicate_copy_operations import (
    MAX_WAVEFORM_FILES,
    warm_plan_reads,
)
from beatneat.db.duplicate_removal_history import Removal
from beatneat.db.repositories import normalize_path
from beatneat.domain.duplicate_copies import group_id as plan_group_id
from beatneat.domain.user_frames import normalized_rating
from beatneat.installation_guard import check_installation_admission
from beatneat.logging import diagnostic_event
from beatneat.messages import Message, display_number, display_time, inline_field, viewing_draft
from beatneat.ui import duplicates_compare_dialogs as compare_dialogs
from beatneat.ui import messages_duplicates as ticks
from beatneat.ui import review_messages as msg
from beatneat.ui import thread_lifetime
from beatneat.ui.action_availability import ReadOnlyReason, read_only_reason
from beatneat.ui.background_workers import ScanCancellationToken
from beatneat.ui.change_names import file_result
from beatneat.ui.duplicate_approval import RemovalCards
from beatneat.ui.duplicate_history_view import location
from beatneat.ui.duplicate_preferences import KeeperPreferences, keeper_key
from beatneat.ui.duplicate_refusals import display_reasons
from beatneat.ui.duplicate_removal_job import DuplicateRemovalJob
from beatneat.ui.duplicate_why import copy_key
from beatneat.ui.duplicates_presenter import (
    REMOVAL_DESTINATION_LABELS,
    byte_check_text,
    combined_size,
    group_view,
    list_entry,
    megabytes,
    plays,
    quality_text,
    removal_destination,
    removal_destination_summary,
    removal_preview_refusal,
    removal_title,
    stars,
    summary_text,
    trash_label,
    video_tracks_left_out,
    video_tracks_unknown,
)
from beatneat.ui.duplicates_workspace import GROUP_ID_ROLE, DuplicatesWorkspace
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.image_decode import decode_to_fit
from beatneat.ui.job_controls import JobControlBar, tool_job, track_progress
from beatneat.ui.messages_duplicates import (
    DUP_CHOICES_LEFT,
    DUP_CHOICES_RESUME,
    DUP_CHOICES_STAY,
    DUP_REVIEW_AFTER,
    DUP_REVIEW_BEFORE,
)
from beatneat.ui.notices import show_notice
from beatneat.ui.path_words import path_end
from beatneat.ui.playlist_file_confirmation import (
    choose_playlist_removal,
    playlist_removal_arguments,
    playlist_removal_dialog_fields,
    playlist_removal_rows,
)
from beatneat.ui.playlists_left_words import playlists_left_words, removal_left_words
from beatneat.ui.restored_songs_words import (
    file_counts_words,
    kept_copies_keep_values,
    restored_songs_words,
)
from beatneat.ui.storage_sizes import removal_size
from beatneat.ui.tool_status_line import ago
from beatneat.ui.window_jobs import ITEM_LOOP, JobControls, JobState
from beatneat.ui.worker_delivery import WorkerLifetime
from beatneat.ui.write_access_question import WriteRefusal
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

AUDIT_PAGE = 200
# 0.8.61: the comparison's progress while it checks files for a video track
# (application/video_tracks).
VIDEO_CHECK_PREFIX = "Checking files for a video track"
# Shown while the selected group's removal is planned (what it carries to the kept copy).
PLANNING_NOTE = msg.DUP_JOBS_PLAN.text
# A cover's size has the multiplication sign (U+00D7) between its width and height.
# The pause before the selected group's details are read (arrowing through the list).
DETAIL_DELAY_MS = 250
_COVER_DELAY_MS = 100
_COVER_CACHE_SIZE = 40
_COVER_THUMBNAIL_SIDE = 256
_BYTE_RECHECK_MS = 2500
type _CoverKey = tuple[str, int | None]
type _FileRevisions = tuple[tuple[int, int], ...]


@dataclass(frozen=True, slots=True)
class _ByteCheck:
    paths: tuple[Path, ...]
    revisions: _FileRevisions | None
    text: str


def _file_revisions(paths: tuple[Path, ...]) -> _FileRevisions | None:
    try:
        stats = (path.stat() for path in paths)
        return tuple((stat.st_size, stat.st_mtime_ns) for stat in stats)
    except OSError:
        return None


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _entries(value: object) -> list[Mapping[str, Any]]:
    return (
        [entry for entry in value if isinstance(entry, Mapping)] if isinstance(value, list) else []
    )


def _clock(value: datetime) -> str:
    return display_time(value) if viewing_draft() else value.strftime("%H:%M")


def _removal_detail(result: Mapping[str, Any]) -> str:
    """Only confirmed changes for groups that actually lost copies.

    A carry can write file frames alone. An earlier successful carry in a refused group
    can also have been compensated when another member failed.
    """

    removed = {
        group["group_id"]
        for group in _entries(result.get("groups"))
        if group.get("group_id") and group.get("removed")
    }
    fields: set[str] = set()
    for carry in _entries(_mapping(result.get("user_data_carry")).get("carries")):
        if carry.get("group_id") not in removed or carry.get("state") != "CARRIED":
            continue
        applied = _mapping(carry.get("applied"))
        if applied.get("rating"):
            fields.add("ratings")
        if applied.get("plays_added"):
            fields.add("plays")
        if applied.get("tags"):
            fields.add("tags")
    words = [msg.DUP_ACTIONS_MOVED()]
    if proposals := int(result.get("proposals_removed") or 0):
        words.append(DUP_REVIEW_AFTER(n=proposals))
    if fields:
        labels = {
            "ratings": msg.DUP_ACTIONS_RATINGS,
            "plays": msg.DUP_ACTIONS_PLAYS,
            "tags": msg.DUP_ACTIONS_TAGS,
        }
        words.append(
            msg.DUP_ACTIONS_UPDATES(fields=", ".join(labels[field]() for field in sorted(fields)))
        )
    playlists = result.get("playlist_carry")
    batches = [playlists] if isinstance(playlists, Mapping) else _entries(playlists)
    if any(batch.get("carried_count") for batch in batches):
        words.append(msg.DUP_ACTIONS_PLAYLISTS())
    copies = (
        copy for group in _entries(result.get("groups")) for copy in _entries(group["removed"])
    )
    words.append(removal_left_words(copies))
    return " ".join(filter(None, words))


@dataclass(frozen=True, slots=True)
class _CopyCover:
    image: QImage | None
    notice: Message | None = None
    width: int = 0
    height: int = 0
    kb: int = 0

    @property
    def words(self) -> str:
        if self.notice is not None:
            return self.notice()
        return (
            f"{display_number(self.width)} \u00d7 {display_number(self.height)}"
            f" · {display_number(self.kb)} KB"
        )


def _read_copy_cover(path: str) -> _CopyCover:
    """Read a front cover in a worker; keep only a thumbnail and the factual size."""

    try:
        cover = read_media_embedded_front_cover(Path(path))
        if cover is None or not cover.data:
            return _CopyCover(None, msg.DUP_JOBS_NOCOVER)
        decoded = decode_to_fit(cover.data, _COVER_THUMBNAIL_SIDE)
        if decoded is None:
            return _CopyCover(None, msg.DUP_JOBS_COVER_ERROR)
    except Exception:  # unreadable tags must not block the comparison
        return _CopyCover(None, msg.DUP_JOBS_COVER_ERROR)
    image, width, height = decoded
    size = len(cover.data) / 1000
    return _CopyCover(image, width=width, height=height, kb=round(size))


class _ComparisonCancelled(Exception):
    """Raised in the audit's progress report when the user cancelled the comparison."""


CANCELLED_MESSAGE = "comparison cancelled"
CANCELLED_TEXT = msg.DUP_JOBS_CANCELLED.text
# 0.8.64 (T1017f): what a Cancel that failed, was never confirmed, or was not kept says.
CANCEL_FAILED = msg.DUP_JOBS_FAILED.text
CANCEL_UNCONFIRMED = msg.DUP_JOBS_UNCONFIRMED.text
CANCEL_UNCONFIRMED_ENDED = msg.DUP_JOBS_ENDED.text
# 0.8.64 (T1017g): a Cancel that could not be taken back for certain (its control was on its way
# without it, or it was being kept or honoured right then) may still discard the progress.
CANCEL_MAY_APPLY = msg.DUP_JOBS_PENDING.text
# 0.8.64 (T1017g): what waited for that Cancel's answer is not run blindly, and the window says so.
NEXT_NOT_STARTED = msg.DUP_JOBS_NEXT.text
CANCEL_NOT_KEPT = msg.DUP_JOBS_CLOSE.text
# 0.8.64 (T1017f): a Cancel is kept on disk before it is sent (``_KeptCancel``); closing the
# window waits at most this long for that. 0.8.64 (T1017g): its sending waits for it as long as
# the watchdog lets it (never sent without it while its write is pending), and the watchdog's
# take-back waits this long for one being written right then.
KEEP_CANCEL_SECONDS = 2.0
# The Cancel's worker as a whole (the service, the control lock, the status read) is bounded:
# after this long the Cancel is taken back and the window says so (``_control_timed_out``).
CONTROL_WATCHDOG_MS = 30_000
# 0.8.64 (T1017g): the take-back's own thread is bounded too: after its wait and this much more,
# what became of the Cancel is not known (``_took_back``).
TAKE_BACK_GRACE_MS = 2_000
# How often the Cancel's sender looks whether it was taken back while it waits for it to be kept.
_SEND_POLL_SECONDS = 0.05
# 0.8.64 (T1017f, the coordinator's fallback): False offers Cancel only from a settled pause; a
# Cancel asked while a segment runs then pauses it first and discards it by its exact receipt.
CANCEL_WHILE_RUNNING = True


def _answer_only(taken: Mapping[str, Any]) -> dict[str, Any]:
    """A withdrawn Cancel's answer without its receipt (read from the cache folder only, it
    does not say whether the comparison can continue: a page read does)."""

    return {name: value for name, value in taken.items() if name != "checkpoint"}


def _warn_on_close(parent: QWidget | None, text: str) -> None:
    show_notice("warning", parent, msg.NAV_DUPLICATES(), text)


# What says a confirmed Cancel was not kept as the window closed (tests replace it).
close_notice: Callable[[QWidget | None, str], None] = _warn_on_close


class _StoreWriter:
    """0.8.64 (T1017g): keeps a Cancel in the comparison's cache folder itself: no service is
    built first (a production-size one takes about 2 s, so the Cancel often was not kept before
    the window closed)."""

    def __init__(self, directory: Path) -> None:
        self._store = ComparisonCheckpoint(directory)

    def record(
        self,
        *,
        checkpoint_id: str | None,
        segment: str | None,
        groups_done: int | None,
        still_wanted: Callable[[], bool],
    ) -> str | None:
        return self._store.record_intent(
            checkpoint_id=checkpoint_id,
            segment=segment,
            groups_done=groups_done,
            still_wanted=still_wanted,
        )

    def withdraw(self, intent: str) -> Mapping[str, Any]:
        return self._store.withdrawal(intent)


class _ServiceWriter:
    """Keeps a Cancel through the window's service (``record_duplicate_cancel_intent``), when
    no service has said where its cache folder is yet. A service without that (a test's own)
    keeps nothing."""

    def __init__(self, factory: Callable[[], Any]) -> None:
        self._factory = factory
        self._service: Any = None

    def record(
        self,
        *,
        checkpoint_id: str | None,
        segment: str | None,
        groups_done: int | None,
        still_wanted: Callable[[], bool],
    ) -> str | None:
        service = self._factory()
        record = getattr(service, "record_duplicate_cancel_intent", None)
        if not callable(record):
            return None
        if not still_wanted():
            raise CancelTakenBack("taken back before it was kept")
        intent = record(checkpoint_id=checkpoint_id, segment=segment, groups_done=groups_done)
        self._service = service
        return intent if isinstance(intent, str) else None

    def withdraw(self, intent: str) -> Mapping[str, Any]:
        withdraw = getattr(self._service, "withdraw_duplicate_cancel_intent", None)
        if not callable(withdraw):
            return {"withdrawn": True}
        found = withdraw(intent)
        return found if isinstance(found, Mapping) else {"withdrawn": False}


class _KeptCancel:
    """A confirmed Cancel kept on disk before it is sent (0.8.64, T1017f): written on a thread
    of its own, separate from the control lock's wait, so closing the window or the process
    ending never loses it.

    0.8.64 (T1017g): written in the cache folder directly (``_StoreWriter``). Its control is
    never sent while it is being written (``wait_to_send``), and once the window stopped waiting
    for it (``take_back``) it is never sent, and never kept: one that lands after that is taken
    back the moment it lands."""

    def __init__(
        self,
        writer: _StoreWriter | _ServiceWriter,
        checkpoint_id: str | None,
        segment: str | None,
        groups_done: int | None,
    ) -> None:
        self.kept = threading.Event()
        self.intent: str | None = None
        self.error: str | None = None
        self.sent = False
        # A control that failed and whose take-back was not confirmed (it may still apply).
        self.unsure = False
        self._writer = writer
        self._lock = threading.Lock()
        self._abandoned = False  # the window stopped waiting for it
        self._landing = False  # its file is being put in place
        self._sending = False  # its control is on its way
        self._gave_up = False  # the take-back stopped waiting while it was landing
        self._withdraw_lock = threading.Lock()
        self._withdrawn: Mapping[str, Any] | None = None
        threading.Thread(
            target=self._keep,
            args=(checkpoint_id, segment, groups_done),
            name="dup-cancel-keep",
            daemon=True,
        ).start()

    def _keep(
        self, checkpoint_id: str | None, segment: str | None, groups_done: int | None
    ) -> None:
        intent: str | None = None
        try:
            intent = self._writer.record(
                checkpoint_id=checkpoint_id,
                segment=segment,
                groups_done=groups_done,
                still_wanted=self._may_land,
            )
        except CancelTakenBack:
            pass  # the window stopped waiting first: nothing was kept
        except Exception as exc:  # the Cancel is still sent; closing says it was not kept
            self.error = str(exc) or type(exc).__name__
        finally:
            with self._lock:
                self.intent = intent
                self._landing = False
                late = intent is not None and self._gave_up
            self.kept.set()
        if late:
            self._withdraw_once()  # it landed after the window stopped waiting for it

    def _may_land(self) -> bool:
        with self._lock:
            if self._abandoned:
                return False
            self._landing = True
            return True

    def wait_to_send(self) -> tuple[bool, str | None]:
        """(The control's worker.) Wait until it is kept, as long as the watchdog lets it:
        (False, None) when it was taken back meanwhile (nothing is sent); else (True, its id, or
        None when nothing could keep it: the control is sent alone)."""

        while not self.kept.wait(_SEND_POLL_SECONDS):
            with self._lock:
                if self._abandoned:
                    return False, None
        with self._lock:
            if self._abandoned:
                return False, None
            self._sending = True
            return True, self.intent

    def withdraw_after_failure(self) -> Mapping[str, Any] | None:
        """(The control's worker.) Its control failed: take it back. None: nothing was kept."""

        if self.intent is None:
            return None
        found = self._withdraw_once()
        if found is None or not (found.get("withdrawn") or isinstance(found.get("outcome"), str)):
            self.unsure = True  # being honoured right then, or the take-back failed
        return found

    def take_back(self, seconds: float) -> Mapping[str, Any] | None:
        """(A thread of its own: the watchdog.) The window stops waiting for it: never sent
        from now on, and never kept. ``withdrawn`` True: it never applies; an ``outcome``: it
        was honoured first; None: not known (its control is on its way without it, or it was
        still being kept after ``seconds``: it is taken back as it lands)."""

        with self._lock:
            self._abandoned = True
            landing, sending, intent = self._landing, self._sending, self.intent
        if intent is None and not landing:
            return None if sending else {"withdrawn": True}
        if intent is None:
            self.kept.wait(seconds)
            with self._lock:
                if self._landing:
                    self._gave_up = True
                    return None
                intent = self.intent
            if intent is None:
                return {"withdrawn": True}  # its write failed: nothing was kept
        return self._withdraw_once()

    def _withdraw_once(self) -> Mapping[str, Any] | None:
        """Take it back once (the watchdog and a failed control may both ask)."""

        intent = self.intent
        if intent is None:
            return {"withdrawn": True}
        with self._withdraw_lock:
            if self._withdrawn is None:
                try:
                    self._withdrawn = self._writer.withdraw(intent)
                except Exception:
                    return None
            return self._withdrawn

    def lost(self) -> bool:
        """Not kept (yet, or it failed) while it was not answered either."""

        return not self.sent and (not self.kept.is_set() or self.error is not None)


@dataclass(frozen=True, slots=True)
class _TakeBack:
    """The watchdog's take-back of a Cancel being settled (0.8.64, T1017g)."""

    token: int
    key: str
    queued: Callable[[], None] | None


# 0.8.61: the comparison's Pause, Continue and Cancel (no Stop: a Pause keeps the progress).
# 0.8.61 (job controls): the shared Pause, Continue and Cancel. Pause holds after the groups in
# progress and keeps the progress on disk; Cancel (it asks first) ends the comparison at its
# next group, or the paused one, and discards its progress.
def _compare_controls(persistent: bool) -> JobControls:
    if persistent:
        return JobControls(
            pause=True,
            stop=True,
            pause_note=msg.DUP_JOBS_PAUSE_TIP(),
            stop_note=msg.DUP_JOBS_STOP_TIP(),
            continue_note=msg.DUP_JOBS_RESUME_TIP(),
        )
    # Without a cache folder a page is compared in one go: Cancel ends it.
    return JobControls(
        stop=True,
        pause_note=msg.DUP_JOBS_NO_CACHE(),
        stop_note=msg.DUP_JOBS_CANCEL_PAGE(),
    )


# 0.8.60: what each slot's work is, in the diagnostic log's words.
_JOB_OPERATIONS: dict[str, str] = {
    "audit": "duplicates comparison",
    "detail": "duplicates removal plan",
    "bytes": "duplicates byte check",
    "write": "duplicates removal",
    "warm": "duplicates plan warm-up",
    "analysis": "duplicates audio analysis",
    "waveform": "duplicates waveforms",
    "plex_facts": "duplicates Plex facts",
}


_LOGGED_FRAMES = 12


def failure_frames(error: BaseException) -> list[str]:
    """The innermost frames of ``error`` as ``file.py:line``: file names only, never a path."""

    return [
        f"{PureWindowsPath(frame.filename).name}:{frame.lineno}"
        for frame in traceback.extract_tb(error.__traceback__)[-_LOGGED_FRAMES:]
    ]


def log_job_failure(kind: str, error: BaseException) -> None:
    """0.8.60: a failed Duplicates job in the diagnostic log (when it is on): the work, the
    error's class and where it happened. Until then only the status line said it, so a failed
    comparison left nothing to diagnose it by. T0971: never the error's message or a formatted
    traceback, which can name library paths that key-based redaction leaves in place; an
    ``OSError`` adds its error number."""

    fields: dict[str, Any] = {
        "operation": _JOB_OPERATIONS.get(kind, "duplicates job"),
        "error_type": type(error).__name__,
        "frames": failure_frames(error),
    }
    if isinstance(error, OSError) and type(error.errno) is int:
        fields["errno"] = error.errno
    diagnostic_event("duplicates_job_failed", **fields)


class _Job(QObject):
    """One call of the shared service on a worker thread; only signals reach the GUI."""

    finished = Signal(int, object)
    failed = Signal(int, str)

    def __init__(self, generation: int, work: Callable[[], object], kind: str = "") -> None:
        super().__init__()
        self._generation = generation
        self._work = work
        self._kind = kind

    @Slot()
    def run(self) -> None:
        try:
            check_installation_admission()
            result = self._work()
        except Exception as exc:  # every failure is shown, never raised
            if not isinstance(exc, _ComparisonCancelled):
                with suppress(Exception):  # the log never hides the failure itself
                    log_job_failure(self._kind, exc)
            self.failed.emit(self._generation, str(exc) or type(exc).__name__)
        else:
            self.finished.emit(self._generation, result)


@dataclass(slots=True)
class _Slot:
    thread: QThread | None = None
    job: _Job | None = None
    generation: int = 0
    queued: Callable[[], None] | None = None
    on_done: Callable[[object], None] | None = None
    on_failed: Callable[[str], None] | None = None


@dataclass(frozen=True, slots=True)
class DuplicatesHooks:
    """What the controller needs from the window."""

    service_factory: Callable[[], Any]
    confirm: Callable[[WriteConfirmationSpec], bool]
    announce: Callable[..., object]
    after_write: Callable[[], None]
    open_settings: Callable[[], None]
    play: Callable[[Path], None]
    format_duration: Callable[[float], str]
    # Why a write may not start now (Safe Mode, another job, read-only), or None. 0.9.7: at a
    # click (``ask=True``) a read-only refusal also asks whether to switch to writing.
    write_refusal: WriteRefusal
    restore_copies: Callable[[Mapping[str, str]], None] | None = None
    read_only_hint: Callable[[str], str] = read_only_reason
    open_tool: Callable[[str], None] = lambda _key: None
    ensure_removal_location: Callable[[Sequence[Path]], bool] = lambda _paths: True
    undo_removal: Callable[[dict[str, str]], None] = lambda _ops: None
    open_formats: Callable[[], None] = lambda: None
    keepers: KeeperPreferences = field(default_factory=KeeperPreferences)
    persistent_compare: bool = False
    pilot_groups: Callable[[], int] = lambda: 50
    collect_steps: Callable[[], bool] = lambda: True
    remember_exclusions: Callable[[], bool] = lambda: True
    offer_album_override: Callable[[], bool] = lambda: True
    play_samples: Callable[[Sequence[Path]], None] = lambda _paths: None
    switch_copy: Callable[[Path, Sequence[Path]], None] = lambda _path, _members: None
    # 0.8.59: Review's K key setting (``review_k_key``): "previous" makes K the previous group
    # in Step through too; "keep" (Keep as is) leaves K without an action here.
    review_k_key: Callable[[], str] = lambda: "keep"
    plex_in_use: Callable[[], bool] = lambda: False
    read_plex_facts: (
        Callable[
            [str, Callable[[int, int, str], None], ScanCancellationToken, str | None],
            Mapping[str, Any],
        ]
        | None
    ) = None
    # 0.8.61: Start with a paused comparison ("continue", "start_over" or "" for not now), and
    # the confirmations of Start over and Cancel (None: the window's message boxes).
    ask_paused_comparison: Callable[[Mapping[str, Any]], str] | None = None
    confirm_start_over: Callable[[Mapping[str, Any]], bool] | None = None
    confirm_cancel: Callable[[Mapping[str, Any]], bool] | None = None


@dataclass(frozen=True, slots=True)
class _CopyChoices:
    """Detached from the widgets and settings before the preview worker starts."""

    keep: dict[str, str]
    unchecked: dict[str, frozenset[str]]
    own: dict[str, frozenset[str]]
    saved: frozenset[str]
    revision: int

    def any(self) -> bool:
        return bool(self.keep or self.unchecked or self.own or self.saved)

    def excludes(self, item: Mapping[str, Any]) -> bool:
        group = item["group_id"]
        return (
            group in self.keep
            or group in self.unchecked
            or group in self.own
            or (
                bool(self.saved)
                and any(keeper_key(member["path"]) in self.saved for member in item["members"])
            )
        )


@dataclass(slots=True)
class _Plan:
    """The removal planned for one group's current choice."""

    paths: tuple[str, ...]
    keep: Mapping[str, Path] | None
    group_ids: tuple[str, ...] | None
    preview: Mapping[str, Any] = field(default_factory=dict, compare=False)
    allow_other_albums: bool = False
    recovery_revision: int = 0
    # 0.9.11: the ticked copies that the person made themselves.
    remove_own: tuple[str, ...] = ()
    kept: tuple[str, ...] = ()
    checked: tuple[str, ...] = ()
    songs: tuple[tuple[str, ...], ...] = ()
    revision: int = 0
    remember: bool = False


def _own_options(plans: Iterable[_Plan]) -> dict[str, Any]:
    """The preview's and the removal's argument for the person's own copies, when some go."""

    plans = tuple(plans)
    paths = [Path(path) for path in dict.fromkeys(it for plan in plans for it in plan.remove_own)]
    options = {"remove_own_copies": paths} if paths else {}
    kept = [Path(path) for plan in plans for path in plan.kept]
    if kept:
        options["kept_paths"] = kept
    return options


def _matches_ticks(preview: Mapping[str, Any], plans: Sequence[_Plan]) -> bool:
    """Reject stale, enlarged or incomplete plans, even after a nested dialog."""
    # Step through can leave an entire changed group out. A partial album cannot go.
    listed = {copy_key(p) for p in _listed_paths(preview)}
    included = [p for p in plans if any(copy_key(path) in listed for path in p.paths)]
    expected = {copy_key(path) for plan in included for path in plan.checked}
    # One preview can cover several songs. Each must keep one of its own files.
    songs: dict[str, frozenset[str]] = {}
    for plan in included:
        for paths in plan.songs or (plan.paths,):
            song = frozenset(copy_key(path) for path in paths)
            songs.update(dict.fromkeys(song, song))
    removed: list[str] = []
    for group in _entries(preview.get("groups")):
        going = [copy_key(path) for path in group.get("remove_paths", ())]
        staying = {copy_key(path) for path in _kept_paths(group)}
        if not going or not staying or staying & expected:
            return False
        song = songs.get(going[0], frozenset())
        if not staying <= song or not set(going) <= song:
            return False
        if any(
            member.get("kept") and copy_key(str(member.get("path") or "")) in expected
            for member in _entries(group.get("members"))
        ):
            return False
        removed.extend(going)
    return (
        bool(expected)
        and set(removed) == expected
        and len(removed) == len(expected) == preview.get("files_removed")
    )


def _read_going(service: Any, plans: Sequence[_Plan]) -> list[Any]:
    """The copies that go, read while they are there, for the choices to remember. Undo brings
    them back. Without them the choice covers the copies that stay, as before."""
    going: list[Any] = []
    for plan in plans:
        going.append(())
        if plan.remember and plan.kept:
            with suppress(Exception):
                going[-1] = service.duplicate_exclusion_evidence(
                    paths=[Path(p) for p in plan.checked]
                )
    return going


def _save_survivors(
    service: Any, result: Mapping[str, Any], plans: Sequence[_Plan], going: Sequence[Any]
) -> None:
    """A receipt, never the prediction, determines which files are still there."""
    if result.get("files_failed") or result.get("status") != "completed":
        return
    gone = {
        copy_key(str(entry["path"]))
        for group in _entries(result.get("groups"))
        if group.get("status") == "removed"
        for entry in _entries(group.get("removed"))
        if entry.get("path")
    }
    for plan, before in zip(plans, going, strict=True):
        if (
            not plan.remember
            or not plan.kept
            or gone & {copy_key(p) for p in plan.paths} != {copy_key(p) for p in plan.checked}
        ):
            continue
        service.remember_duplicate_exclusion(
            paths=[Path(p) for p in plan.paths if copy_key(p) not in gone],
            kept_paths=[Path(p) for p in plan.kept],
            gone=before,
        )


def _window_of(parent: QObject | None) -> QObject | None:
    """The main window the controller's jobs join (its parent, when it is one)."""

    current = parent
    while current is not None:
        if hasattr(current, "register_tool_job"):
            return current
        current = current.parent()
    return None


_PREPARATION = {
    "Reading file records.": msg.DUP_PREP_READ,
    "Checking file details.": msg.DUP_PREP_FILES,
    "Finding possible copies.": msg.DUP_PREP_MATCH,
    "Counting groups.": msg.DUP_PREP_COUNT,
}


class DuplicatesController(QObject):
    """Audit, compare, check, remove and restore duplicate copies for the workspace."""

    # The number of groups of copies the workspace lists, after each read or removal: the
    # rail's Duplicates count (none until the workspace has compared the copies once).
    groups_counted = Signal(int)
    # The audit's progress, emitted on its worker thread and shown on the GUI thread (queued):
    # look-alike groups compared, of how many.
    audit_progressed = Signal(int, int)
    pattern_progressed = Signal(int, int)
    preparation_progressed = Signal(int, int, str)
    removal_progressed = Signal(int, int, str)
    plex_facts_progressed = Signal(int, int)
    # 0.8.64 (T1017g): a Cancel's take-back (its token and what became of it), from its thread.
    cancel_taken_back = Signal(int, object)

    def __init__(
        self,
        workspace: DuplicatesWorkspace,
        hooks: DuplicatesHooks,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._workspace = workspace
        self._hooks = hooks
        self._saved_pager = workspace.group_pager
        self._saved_pager.page_requested.connect(self._show_saved_page)
        self._saved_pager.page_size_changed.connect(self._change_saved_page_size)
        # 0.8.23: the comparison and the writes on the job base, with the shared
        # controls in the activity strip and under Duplicates' progress bar (0.8.64: the status
        # line is in the title row, so the controls take a full row of their own under it).
        self.compare_job = tool_job(
            workspace,
            "duplicates_compare",
            msg.DUP_JOBS_COMPARE(),
            busy=lambda: self._comparing() or self._paused is not None,
            controls=_compare_controls(hooks.persistent_compare),
            unit=msg.DUP_JOBS_GROUPS(),
            window=_window_of(parent),
            anchor=workspace.progress_bar,
        )
        # 0.8.61: Pause holds after the groups in progress (the checkpoint is kept on disk);
        # Continue, from the job controls, the activity strip or Home, picks up at the next one.
        self.compare_job.on_pause = self.pause_compare
        self.compare_job.on_resume = self._resume_compare
        self.compare_job.on_continue = self.continue_compare
        self.compare_job.continue_ready = lambda: self._paused is not None
        # The shared Cancel (the job's bar, the activity strip, Home) has asked already.
        self.compare_job.on_cancel = lambda: self.cancel_compare(ask=False)
        # 0.8.64 (T1017c): about the comparison running when it asked, or the paused one shown.
        self.compare_job.subject = self._cancel_subject
        self.compare_job.on_cancel_missed = self._cancel_missed
        self.compare_job.on_state = self._compare_state
        self.write_job = tool_job(
            workspace,
            "duplicates_write",
            msg.DUP_JOBS_REMOVE(),
            busy=lambda: self._slots["write"].thread is not None,
            controls=JobControls(
                pause_note=(msg.DUP_JOBS_WRITE_PAUSE()),
                stop_note=(msg.DUP_JOBS_WRITE_CANCEL()),
                writes_files=True,
            ),
            window=_window_of(parent),
            anchor=workspace.progress_bar,
        )
        self._slots: dict[str, _Slot] = {
            kind: _Slot()
            for kind in (
                "audit",
                "history",
                "detail",
                "artwork",
                "bytes",
                "byte_recheck",
                "write",
                "warm",
                "analysis",
                "waveform",
                "plex_facts",
                # 0.8.64 (T1017e): a Cancel, sent as it is confirmed (the comparison's own slot
                # may still hold a comparison whose result has not arrived).
                "control",
            )
        }
        self._history_cancel = threading.Event()
        self.history_job = tool_job(
            workspace,
            "duplicate_history",
            ticks.DUP_BACK_CHECK(),
            busy=lambda: self._slots["history"].thread is not None,
            controls=JobControls(stop=True, discard_read=True),
            on_stop=self._history_cancel.set,
            window=_window_of(parent),
            anchor=workspace.progress_bar,
        )
        self.detail_job = tool_job(
            workspace,
            "duplicates_detail",
            ticks.DUP_TICK_READING(),
            busy=lambda: self._slots["detail"].thread is not None,
            controls=JobControls(),
            window=_window_of(parent),
            anchor=workspace.progress_bar,
        )
        self.plex_facts_job = tool_job(
            workspace,
            "duplicate_plex_facts",
            msg.DUP_JOBS_READ(),
            busy=lambda: self._slots["plex_facts"].thread is not None,
            controls=ITEM_LOOP,
            unit=msg.DUP_JOBS_ITEMS(),
            window=_window_of(parent),
            anchor=workspace.progress_bar,
        )
        self.plex_facts_job.on_continue = self.refresh_plex_facts
        self.plex_facts_job.continue_ready = lambda: (
            self._comparison_id is not None and self._comparison_id == self._plex_comparison_id
        )
        # 0.8.61: Cancel forgets the paused read, so the next refresh starts over.
        self.plex_facts_job.on_discard = self._forget_plex_resume
        self._plex_resume_id: str | None = None
        self._plex_comparison_id: str | None = None
        self.plex_facts_progressed.connect(self._show_plex_facts_progress)
        workspace.patterns.plex_refresh_requested.connect(self.refresh_plex_facts)
        self.pattern_job = DuplicateRemovalJob(
            workspace,
            lambda: self._hooks.service_factory(),
            anchor=workspace.progress_bar,
            window=_window_of(parent),
            read_only_hint=self._hooks.read_only_hint,
            allow_resume=self._allow_pattern_resume,
        )
        self.pattern_job.changed.connect(self._pattern_run_changed)
        self.pattern_job.finished.connect(self._pattern_removed)
        self.pattern_job.failed.connect(self._pattern_failed)
        # One counter for every job: a result names its job by this number.
        self._generation = 0
        self._byte_results: dict[str, _ByteCheck] = {}
        self._byte_compare_epoch = 0
        self._byte_check_group: str | None = None
        self._byte_recheck_timer = QTimer(self)
        self._byte_recheck_timer.setSingleShot(True)
        self._byte_recheck_timer.timeout.connect(self._recheck_displayed_bytes)
        self._items: list[dict[str, Any]] = []
        self._next_offset: int | None = None
        self._page_offset: int | None = None
        self._pattern: str | None = None
        self._comparison_id: str | None = None
        # 0.8.60: the comparisons of this session that another process wrote during.
        self._changed_comparisons: set[str] = set()
        self._reading_saved = False
        # 0.8.64 (T1017): the saved groups' page under the search and subsets, to read once the
        # audit slot is free. Kept apart from the slot's queued call, which a comparison asked
        # for meanwhile (a scan's) holds: the page read used to replace it there.
        self._filters_read_pending = False
        # 0.8.64 (T1017b, T1017e): how the last comparison settled, in words (cancelled, or a
        # Cancel that changed nothing), kept at the front of the status line by every page read
        # until a comparison starts or a read fails (a search entered meanwhile wrote the
        # comparison's time and count over it).
        self._status_note: str | None = None
        # Why a write could not start, as the page still says it (``refresh_write_access``).
        self._refusals: set[str] = set()
        # 0.8.64 (T1017e): the running segment's nonce (the service's comparison takes it, so a
        # Cancel names the segment) and the paused comparison it continues (None: a new one).
        self._segment_nonce: str | None = None
        self._segment_continues: str | None = None
        # The answers to the Cancels sent, by the segment (nonce) or pause they named (None: on
        # its way), the segments that ended cancelled, a comparison's paused result waiting for
        # its Cancel's answer, and what waits for the Cancel to be answered.
        self._cancel_answers: dict[str, Mapping[str, Any] | None] = {}
        self._ended_cancelled: set[str] = set()
        self._awaiting_answer: Mapping[str, Any] | None = None
        self._after_cancel: Callable[[], None] | None = None
        # 0.8.64 (T1017f): the comparison each segment started here works on, as the service
        # planned it (an automatic Continue of a pause this window never saw); whether the
        # running segment's result has settled it; the Cancels kept on disk and not answered
        # yet; the watchdog of the Cancel being sent; a Cancel waiting for the pause it asked
        # for (``CANCEL_WHILE_RUNNING`` False).
        self._segment_plans: dict[str, str] = {}
        self._segment_settled = True
        self._kept_cancels: list[_KeptCancel] = []
        self._control_watch: QTimer | None = None
        self._cancel_once_paused = False
        # 0.8.64 (T1017g): the cache folder the services here keep the comparison in (learnt
        # on their worker threads; a Cancel is kept there without building a service), and the
        # watchdog's take-back of a Cancel, settled on its own thread (never joined here).
        self._checkpoint_dir: Path | None = None
        self._taking_back: _TakeBack | None = None
        self._take_backs = 0
        self._take_back_timer: QTimer | None = None
        self.cancel_taken_back.connect(self._took_back)
        # 0.8.64 (T1017b, T1017c): the pattern, search and subsets of the saved page being read
        # (None: none is), and of the saved page shown (None: none, or a comparison's own page).
        # A search typed again is not read again when its page is one of them; a page read and
        # then dropped (the search changed meanwhile) is neither, so it is read when typed again.
        self._reading_filters: tuple[str | None, str, tuple[str, ...]] | None = None
        self._shown_filters: tuple[str | None, str, tuple[str, ...]] | None = None
        self._pattern_stop = threading.Event()
        self._step_active = False
        self._step_done = False
        self._step_listen = 0
        self._step_choices: dict[str, _Plan] = {}
        self._step_history: list[tuple[str, _Plan | None, str | None, bool, str | None]] = []
        self._skipped_groups: set[str] = set()
        self._step_exclusions_dirty = False
        self._attempted_saved_load = False
        self._last_removal: Removal | None = None
        self._last_timer = QTimer(self)
        self._last_timer.setInterval(30_000)
        self._last_timer.timeout.connect(self._show_last)
        workspace.removals.requested.connect(self.read_removals)
        workspace.removals.undo.connect(hooks.undo_removal)
        workspace.last_undo.clicked.connect(self._undo_last)
        self._copies_changed = False
        self._recovery_revision = 0
        self._audited = False
        # 0.8.10: Duplicates compares only when asked (Compare copies); the last
        # finished comparison of this session, when it finished, and a cancel of the running one.
        self._compared_at: datetime | None = None
        # 0.8.61: the stage the running comparison last reported (its progress message).
        self._audit_stage = ""
        self._preparing = threading.Event()
        self._preparation_stage = ""
        self.preparation_progressed.connect(self._show_preparation)
        self.removal_progressed.connect(self._show_removal_progress)
        self._cancel = threading.Event()
        # 0.8.61: a Pause asked for (the running comparison holds after the groups in progress),
        # the paused comparison's checkpoint (None: none that can continue), its last status,
        # and the groups done and active seconds the running segment began from.
        self._pause = threading.Event()
        self._paused: Mapping[str, Any] | None = None
        self._checkpoint: Mapping[str, Any] = {}
        self._segment: tuple[int, float | None] = (0, None)
        # 0.8.64 (T1017c): each comparison started in this window, counted (Cancel's subject).
        self._segments_started = 0
        self._continue_after_pause = False
        self._closed = False
        # The user's choices per group: the copy kept instead, the copies kept too.
        self._choices: dict[str, str] = {}
        self._choice_revision = 0
        self._revisions: dict[str, int] = {}
        self._remember: dict[str, bool] = {}
        self._asked: set[str] = set()
        self._changed_since_preview: set[str] = set()
        self._unchecked: dict[str, set[str]] = {}
        # 0.9.11: the ticked copies of a group that the person made (they are never ticked by
        # themselves).
        self._own: dict[str, set[str]] = {}
        self._plans: dict[str, _Plan] = {}
        self._cover_cache: OrderedDict[_CoverKey, _CopyCover] = OrderedDict()
        self._cover_timer = QTimer(self)
        self._cover_timer.setSingleShot(True)
        self._cover_timer.setInterval(_COVER_DELAY_MS)
        self._cover_timer.timeout.connect(self._read_visible_covers)
        self._waveforms: dict[str, tuple[float, ...]] = {}
        self._waveform_group: str | None = None
        self._waveform_cancel = threading.Event()
        self._detail_timer = QTimer(self)
        self._detail_timer.setSingleShot(True)
        self._detail_timer.setInterval(DETAIL_DELAY_MS)
        self._detail_timer.timeout.connect(self._read_selected_details)
        comparison = workspace.comparison
        comparison.copy_selected.connect(self._update_visible_covers)
        comparison.waveforms_requested.connect(self.show_waveforms)
        self.audit_progressed.connect(self._show_audit_progress)
        self.pattern_progressed.connect(self._show_pattern_progress)
        workspace.patterns.remove_requested.connect(self.remove_pattern)
        workspace.patterns.step_requested.connect(self.start_step)
        workspace.patterns.samples_requested.connect(self.play_samples)
        workspace.step_action_requested.connect(self.step_action)
        workspace.group_selected.connect(self._group_selected)
        workspace.compare_more_requested.connect(self.compare_more)
        workspace.compare_previous_requested.connect(self.compare_previous)
        workspace.patterns.pattern_selected.connect(self.select_pattern)
        workspace.patterns.filters_changed.connect(self._filters_edited)
        workspace.refresh_requested.connect(self.refresh)
        workspace.tool_requested.connect(hooks.open_tool)
        comparison.keep_chosen.connect(self.choose_keep)
        comparison.remove_toggled.connect(self.set_remove)
        comparison.remember.clicked.connect(self._remember_changed)
        comparison.byte_check_requested.connect(self.check_bytes)
        comparison.analyse_requested.connect(self.analyse_current_group)
        comparison.remove_requested.connect(self.remove)
        comparison.remove_anyway_requested.connect(lambda: self.remove(allow_other_albums=True))
        comparison.settings_requested.connect(hooks.open_settings)
        comparison.album_settings.clicked.connect(hooks.open_formats)
        comparison.play_requested.connect(lambda path: hooks.play(Path(path)))

    # -- lifetime ------------------------------------------------------------------------------

    @property
    def audited(self) -> bool:
        return self._audited

    def write_running(self) -> bool:
        slot = self._slots["write"]
        return self.pattern_job.active or (slot.thread is not None and slot.thread.isRunning())

    def busy(self) -> bool:
        return (
            self.pattern_job.active
            or self._taking_back is not None
            or any(slot.thread is not None for slot in self._slots.values())
        )

    def shutdown(self) -> None:
        """The window closes: stop the timer and drop every later result."""

        self._closed = True
        self._last_timer.stop()
        self._workspace.flush_layout_preferences()
        # 0.8.61: a running comparison pauses after the groups in progress and keeps its
        # checkpoint, so the next start continues it.
        self._pause.set()
        self._detail_timer.stop()
        self._cover_timer.stop()
        self._byte_recheck_timer.stop()
        self._waveform_cancel.set()
        self._history_cancel.set()
        self.plex_facts_job.request_cancel()
        self.pattern_job.shutdown()
        self._filters_read_pending = False
        for slot in self._slots.values():
            slot.queued = None
            slot.on_done = None
            slot.on_failed = None
        if self._control_watch is not None:
            self._control_watch.stop()
        if self._take_back_timer is not None:
            self._take_back_timer.stop()
        self._taking_back = None  # its thread ends on its own; nothing waits for its answer
        self._wait_for_kept_cancels()

    def _wait_for_kept_cancels(self) -> None:
        """0.8.64 (T1017f): closing waits only for the confirmed Cancels to be kept on disk (at
        most ``KEEP_CANCEL_SECONDS`` in all), not for their answers: the comparison honours a
        kept one at its next look. One not kept by then is said plainly."""

        deadline = time.monotonic() + KEEP_CANCEL_SECONDS
        for kept in self._kept_cancels:
            kept.kept.wait(max(0.0, deadline - time.monotonic()))
        if any(kept.lost() for kept in self._kept_cancels):
            with suppress(Exception):  # the window closes whatever the notice does
                close_notice(self._workspace, msg.DUP_JOBS_CLOSE())

    def _run(
        self,
        kind: str,
        work: Callable[[], object],
        on_done: Callable[[object], None],
        on_failed: Callable[[str], None],
    ) -> bool:
        slot = self._slots[kind]
        if self._closed:
            return False
        if slot.thread is not None:
            if kind == "detail":

                def again() -> None:
                    self._run(kind, work, on_done, on_failed)

                slot.queued = again
            return False
        self._generation += 1
        slot.generation = self._generation
        slot.on_done = on_done
        slot.on_failed = on_failed
        if kind == "detail":
            self.detail_job.begin(None)
        thread = QThread(self)
        job = _Job(slot.generation, work, kind)
        job.moveToThread(thread)
        slot.thread = thread
        slot.job = job
        # Bound slots of this GUI-thread object: the results arrive queued on the GUI thread.
        job.finished.connect(self._job_finished)
        job.failed.connect(self._job_failed)
        job.finished.connect(thread.quit)
        job.failed.connect(thread.quit)
        lifetime = WorkerLifetime(thread, job)
        lifetime.ended.connect(self._thread_finished, Qt.ConnectionType.QueuedConnection)
        thread_lifetime.start_worker(thread, job)
        if kind != "byte_recheck":
            self._show_busy()
        return True

    def _slot_of(self, generation: int) -> _Slot | None:
        return next((slot for slot in self._slots.values() if slot.generation == generation), None)

    @Slot(int, object)
    def _job_finished(self, generation: int, result: object) -> None:
        slot = self._slot_of(generation)
        if slot is not None and slot.on_done is not None and not self._closed:
            slot.on_done(result)

    @Slot(int, str)
    def _job_failed(self, generation: int, message: str) -> None:
        slot = self._slot_of(generation)
        if slot is not None and slot.on_failed is not None and not self._closed:
            slot.on_failed(message)

    @Slot(object)
    def _thread_finished(self, thread: object) -> None:
        kind = next((name for name, slot in self._slots.items() if slot.thread is thread), None)
        if kind is None or not isinstance(thread, QThread):
            return
        slot = self._slots[kind]
        if thread_lifetime.release_worker(thread, slot.job):
            thread.deleteLater()
        slot.thread = None
        slot.job = None
        queued, slot.queued = slot.queued, None
        if kind != "byte_recheck":
            self._show_busy()
        if self._closed:
            return
        if kind in {"history", "detail"}:
            job = self.history_job if kind == "history" else self.detail_job
            if isinstance(job.bar, JobControlBar):
                job.bar.refresh()
        if kind == "write":
            self.write_job.label = msg.DUP_JOBS_REMOVE()
        if kind == "write" and self._slots["audit"].thread is None:
            self._workspace.set_progress(None)
        if kind == "audit":
            self.compare_job.unit = msg.DUP_JOBS_GROUPS()
            self._preparation_stage = ""
            # 0.8.64 (T1017f): a Cancel answered after the comparison's result but before its
            # thread ended settles the result held for it here too (it stayed "Cancelling").
            self._settle_held_answer()
        if queued is not None:
            queued()
        if kind == "control":
            self._run_after_cancel()
        if kind == "audit" and self._copies_changed and slot.thread is None:
            self.refresh_after_copies_changed()
        if kind == "audit" and self._filters_read_pending and slot.thread is None:
            # After what was queued, once nothing it started holds the slot.
            self._filters_read_pending = False
            self._audit_page(0, replace=True, saved=True)

    def _show_busy(self) -> None:
        reading = self._slots["audit"].thread is not None
        comparing = reading and not self._reading_saved
        writing = self._slots["write"].thread is not None or self.pattern_job.active
        self._workspace.comparison.set_busy(
            writing, checking_bytes=self._slots["bytes"].thread is not None
        )
        self._workspace.set_comparing(
            comparing, compared=self._audited, paused=self._paused is not None
        )
        self._workspace.compare_more_button.setEnabled(not reading)
        self._workspace.compare_previous_button.setEnabled(not reading)
        self._saved_pager.setEnabled(not reading)
        self._workspace.patterns.set_busy(reading or writing or self.pattern_job.can_continue)
        self._workspace.patterns.set_plex_busy(self.plex_facts_job.active())
        self._workspace.comparison.waveforms_button.setEnabled(
            self._slots["waveform"].thread is None
        )

    # -- the audit ---------------------------------------------------------------------------------

    @property
    def compared_at(self) -> datetime | None:
        """When the last comparison of this session finished (None: not compared yet)."""

        return self._compared_at

    def read_removals(self, offset: int = 0) -> None:
        slot = self._slots["history"]
        if slot.thread is not None:
            slot.queued = lambda: self.read_removals(offset)
            return
        page = self._workspace
        factory = page.session_factory

        def done(result: object) -> None:
            if slot.queued is not None:
                return
            if result is None or self._history_cancel.is_set():
                self._last_removal = None
                self._show_last()
                page.removals.show_rows([], False, 0)
                page.removals.empty.setText(ticks.DUP_BACK_CANCELLED())
                return
            rows, more = cast(tuple[list[Removal], bool], result)
            page.removals.show_rows(rows, more, offset)
            if not offset:
                self._last_removal = rows[0] if rows else None
                self._show_last()

        def failed(_error: str) -> None:
            self._last_removal = None
            self._show_last()
            page.removals.show_rows([], False, 0)
            page.removals.empty.setText(msg.DUP_HISTORY_FAILED())
            page.set_status("", error=msg.DUP_HISTORY_FAILED())

        page.removals.table.hide()
        if not offset:
            self._last_removal = None
            self._show_last()
        self._history_cancel.clear()
        self.history_job.begin(None)
        report = self.history_job.relay(self).report
        self._run(
            "history",
            lambda: verified_page(
                factory, offset, cancelled=self._history_cancel.is_set, progress=report
            ),
            done,
            failed,
        )

    def _show_last(self) -> None:
        page = self._workspace
        row = self._last_removal
        if row is None or row.restored == row.count:
            page.last_row.hide()
            page.last_undo.hide()
            self._last_timer.stop()
            return
        page.last_removal.setText(
            f"{msg.DUP_LAST_REMOVAL(n=row.count, age=ago(row.at))} · {location(row)}"
        )
        page.last_undo.setVisible(bool(row.available))
        page.last_row.show()
        self._last_timer.start()

    def _undo_last(self) -> None:
        row = self._last_removal
        if row and row.available:
            self._hooks.undo_removal(row.available)

    def load_saved(self) -> None:
        self.read_removals()
        if self._hooks.persistent_compare and not self._attempted_saved_load:
            self._attempted_saved_load = True
            self.pattern_job.load_pending()
            self._audit_page(0, replace=True, saved=True)

    def select_pattern(self, pattern: str) -> None:
        selected = pattern or None
        if self._pattern == selected:
            return
        self._pattern = selected
        self._read_saved_filters()

    @Slot(int, int)
    def _show_plex_facts_progress(self, done: int, total: int) -> None:
        if not self._closed and self.plex_facts_job.active():
            self.plex_facts_job.advance(done, total or None)

    def _forget_plex_resume(self) -> None:
        self._plex_resume_id = None

    def refresh_plex_facts(self) -> bool:
        snapshot = self._comparison_id
        read = self._hooks.read_plex_facts
        if self._closed or snapshot is None or read is None or self.plex_facts_job.active():
            return False
        if snapshot != self._plex_comparison_id:
            self._plex_resume_id = None
        self._plex_comparison_id = snapshot
        resume = self._plex_resume_id
        token = ScanCancellationToken()
        self.plex_facts_job.cancellation = token
        self.plex_facts_job.begin(None)

        def progress(done: int, total: int, _message: str) -> None:
            with suppress(RuntimeError):
                self.plex_facts_progressed.emit(done, total)

        def work() -> object:
            return read(snapshot, progress, token, resume)

        def done(result: object) -> None:
            payload = _mapping(result)
            # 0.8.61: a Cancel forgets the paused read; a Pause keeps it for Continue.
            cancelled = self.plex_facts_job.cancel_requested
            stopped = not cancelled and bool(payload.get("stopped") or payload.get("paused"))
            run_id = payload.get("run_id")
            self._plex_resume_id = run_id if stopped and isinstance(run_id, str) else None
            self.plex_facts_job.release()
            if cancelled:
                self._workspace.set_status(msg.DUP_JOBS_READ_CANCEL())
            elif stopped:
                self.plex_facts_job.state = "stopped"
                self._workspace.set_status(msg.DUP_JOBS_READ_PAUSE())
            else:
                self._workspace.set_status(msg.DUP_JOBS_READ_DONE())
                self._read_saved_filters()

        def failed(message: str) -> None:
            self.plex_facts_job.release()
            self._workspace.set_status(msg.DUP_JOBS_READ_FAILED(), error=message)

        return self._run("plex_facts", work, done, failed)

    @Slot()
    def _filters_edited(self) -> None:
        """The search or a subset changed (after the view's pause before reading): their page,
        unless it is the page shown or being read (0.8.64, T1017b: a comparison's end read the
        search typed during it, then the view's timer read the same page again; T1017c: a page
        read and dropped was taken as read, and typing its search again left it unread)."""

        search, subsets = self._workspace.patterns.selected_filters()
        if (self._pattern, search, subsets) in {self._reading_filters, self._shown_filters}:
            return
        self._read_saved_filters()

    def _read_saved_filters(self) -> None:
        if self._closed:
            return
        if self._slots["audit"].thread is None:
            self._audit_page(0, replace=True, saved=True)
        else:
            self._filters_read_pending = True

    def refresh_after_copies_changed(self) -> None:
        """Replace an existing comparison once per batch, after any page read or Cancel.

        A restore from Activity before the first visit waits for the saved page. Never start a
        first comparison for the user, or silently continue or discard a paused comparison.
        """

        if self._closed:
            return
        self.read_removals()
        self._copies_changed = True
        if not self._attempted_saved_load or self._slots["audit"].thread is not None:
            return
        self._copies_changed = False
        if not self._audited:
            return
        if self._cancel_in_flight():
            self._after_cancel = self._then(self._after_cancel, self.refresh_after_copies_changed)
            return
        if not self._hooks.persistent_compare:
            self.refresh()
            return

        def checked(status: Mapping[str, Any]) -> None:
            if status.get("exists") or status.get("running"):
                self._workspace.set_status(msg.DUP_JOBS_CHANGED() + self._checkpoint_line())
                return
            self.refresh_after_scan()

        self._read_checkpoint(checked)

    def refresh_after_scan(self) -> None:
        if not self._hooks.persistent_compare:
            return
        if self._cancel_in_flight():
            # 0.8.64 (T1017e): after the Cancel sent is answered (it could continue the
            # comparison the Cancel is about).
            self._after_cancel = self.refresh_after_scan
            return
        slot = self._slots["audit"]
        if slot.thread is not None:
            slot.queued = self.refresh_after_scan
            return
        self._attempted_saved_load = True
        self._audit_page(0, replace=True)

    def refresh(self) -> None:
        """Compare the library's copies (Compare copies / Compare again: Start): the audit's first
        page, read off the GUI thread; never started by opening the workspace.

        0.8.61: with a paused comparison, Start asks first: Continue from the next group (the
        default) or Start over (asked again: it discards the progress)."""

        if self._slots["audit"].thread is not None:
            return
        self._attempted_saved_load = True
        if not self._hooks.persistent_compare:
            self._start_compare("start_over")
            return
        self._read_checkpoint(self._offer_checkpoint)

    def _comparing(self) -> bool:
        return self._slots["audit"].thread is not None and not self._reading_saved

    def _start_compare(self, from_checkpoint: str) -> None:
        if self._slots["audit"].thread is not None or self._closed:
            return
        if self._cancel_in_flight():
            self._after_cancel = lambda: self._start_compare(from_checkpoint)
            return
        self._attempted_saved_load = True
        self._byte_compare_epoch += 1
        self._byte_check_group = None
        self._byte_results.clear()
        self._byte_recheck_timer.stop()
        comparison = self._workspace.comparison
        if comparison.view is not None:
            comparison.set_byte_result(comparison.view.group_id, "")
        self._audit_page(0, replace=True, from_checkpoint=from_checkpoint)
        self._warm_plans()

    def _read_checkpoint(self, then: Callable[[Mapping[str, Any]], None]) -> None:
        """The paused comparison's status (``patterns: "checkpoint"``, read-only), then ``then``."""

        def work() -> object:
            service = self._hooks.service_factory()
            self._learn_store(service)
            return service.audit_duplicate_copies(patterns="checkpoint")

        def done(result: object) -> None:
            status = _mapping(_mapping(result).get("checkpoint"))
            self._note_checkpoint(status)
            # Once this read's slot is free (a comparison it starts takes the slot).
            self._slots["audit"].queued = lambda: then(status)

        def failed(message: str) -> None:
            self._workspace.set_status(
                msg.DUP_JOBS_CHECKPOINT(), error=msg.DUP_JOBS_CHECKPOINT_REASON(detail=message)
            )

        self._reading_saved = True
        self._run("audit", work, done, failed)

    def _ask(self, kind: str, status: Mapping[str, Any]) -> object:
        hooks = self._hooks
        parent = self._workspace
        if kind == "choose":
            choose = hooks.ask_paused_comparison
            return (
                choose(status)
                if choose is not None
                else compare_dialogs.ask_paused_comparison(parent, status)
            )
        if kind == "start_over":
            confirm = hooks.confirm_start_over
            return (
                confirm(status)
                if confirm is not None
                else compare_dialogs.confirm_start_over(parent, status)
            )
        cancel = hooks.confirm_cancel
        return (
            cancel(status) if cancel is not None else compare_dialogs.confirm_cancel(parent, status)
        )

    def _offer_checkpoint(self, status: Mapping[str, Any]) -> None:
        """Start: a new comparison, or (asked) the paused one's next group."""

        if self._closed:
            return
        if not status.get("exists"):
            self._start_compare("start_over")
            return
        if status.get("running"):
            self._workspace.set_status(compare_dialogs.paused_sentence(status))
            return
        choice = self._ask("choose", status)
        if choice == "continue" and status.get("can_continue"):
            self._continue_from(status)
        elif choice == "start_over" and (
            not status.get("can_continue") or self._ask("start_over", status)
        ):
            self._start_compare("start_over")

    def _continue_from(self, status: Mapping[str, Any]) -> None:
        done = status.get("groups_done")
        seconds = status.get("active_seconds")
        self._segment = (
            done if isinstance(done, int) else 0,
            float(seconds) if isinstance(seconds, (int, float)) else None,
        )
        self._start_compare("continue")

    # -- Pause, Continue and Cancel (0.8.61) ----------------------------------------------------

    def pause_compare(self) -> None:
        """Pause: the comparison holds after the groups in progress and keeps its progress."""

        if self._comparing():
            self._pause.set()
            self._workspace.set_status(msg.DUP_JOBS_PAUSING())

    def continue_compare(self) -> bool:
        """Continue: the paused comparison goes on from its next group (asked while it is still
        pausing: once it holds)."""

        if self._comparing():
            if self._preparing.is_set():
                self._pause.clear()
                return True
            self._continue_after_pause = self._pause.is_set()
            return self._continue_after_pause
        status = self._paused
        if status is None or self._slots["audit"].thread is not None:
            return False
        self._continue_from(status)
        return True

    def _resume_compare(self) -> None:
        self.continue_compare()

    def _compare_state(self, state: JobState) -> None:
        # Pause is asked: "Pausing" until the comparison holds at its boundary.
        if state == "paused" and self._comparing():
            self.compare_job.state = "pausing"

    def _note_checkpoint(self, status: Mapping[str, Any]) -> None:
        """The paused comparison's status (from a saved read, a comparison, a status read): the
        job controls offer Continue while it can continue."""

        self._checkpoint = dict(status)
        usable = bool(status.get("exists") and status.get("can_continue"))
        self._paused = dict(status) if usable and not status.get("running") else None
        job = self.compare_job
        if self._comparing():
            return
        if self._paused is None:
            if job.state in {"paused", "pausing"}:
                job.state = "finished"
                job.progress.pause()
            self._show_busy()
            return
        done = int(status.get("groups_done") or 0)
        total = status.get("groups_total")
        seconds = status.get("active_seconds")
        if job.state not in {"paused", "pausing"} or job.progress.done != done:
            job.begin(total if isinstance(total, int) and total > 0 else None, done=done)
            job.progress.rebase(
                done, carried_seconds=float(seconds) if isinstance(seconds, (int, float)) else None
            )
        job.progress.pause()
        job.state = "paused"
        self._show_busy()

    def _checkpoint_line(self) -> str:
        return compare_dialogs.paused_sentence(self._checkpoint)

    def _warm_plans(self) -> None:
        """While the copies are compared, read what the first group's removal plan needs (the
        write journal's index); a failure here only means the first plan reads it itself."""

        def work() -> object:
            factory = getattr(self._hooks.service_factory(), "session_factory", None)
            if factory is not None:
                warm_plan_reads(factory)
            return None

        self._run("warm", work, lambda _result: None, lambda _message: None)

    def compare_more(self) -> None:
        if self._next_offset is not None:
            saved = self._page_offset is not None
            self._audit_page(self._next_offset, replace=saved, saved=saved)

    def compare_previous(self) -> None:
        if self._page_offset:
            self._show_saved_page(max(0, self._page_offset // self._saved_page_size - 1))

    def _show_saved_page(self, page: int) -> None:
        self._audit_page(page * self._saved_page_size, replace=True, saved=True)

    @property
    def _saved_page_size(self) -> int:
        return self._workspace.group_preferences.page_size or AUDIT_PAGE

    def _change_saved_page_size(self, size: int) -> None:
        self._workspace.group_preferences.set_page_size(size)
        self._workspace.group_preferences.flush()
        self._show_saved_page(0)

    def cancel_compare(self, *, ask: bool = True) -> None:
        """Cancel (asked first): the running comparison ends at its next group boundary, or the
        paused one, and its progress is discarded; the groups listed stay listed until a new
        comparison replaces them (the last finished comparison, if any). ``ask`` False: the
        shared Cancel has asked already (``ui/job_choices``).

        0.8.64 (T1017e): the Cancel is sent to the comparison as it is confirmed, naming what it
        was asked about: the running segment (its nonce) or the paused comparison's exact pause
        (its receipt). The comparison applies it, and only to that (``_send_cancel``), also when
        the window closes before the comparison's result arrives.

        0.8.64 (T1017f): the Cancel is kept on disk first (``_KeptCancel``), naming the comparison
        the service planned for a segment started here. With ``CANCEL_WHILE_RUNNING`` False a
        Cancel asked while a segment runs pauses it first, and is sent for the exact pause."""

        comparing = self._comparing()
        paused = self._paused
        if not comparing and paused is None:
            return
        asked_about = self._cancel_subject()
        status: Mapping[str, Any] = self._checkpoint
        if comparing:
            progress = self.compare_job.progress
            status = {
                "exists": progress.total is not None,
                "groups_done": progress.done,
                "groups_total": progress.total,
                "percent": progress.percent,
            }
        if ask and not self._ask("cancel", status):
            return
        if ask and self._cancel_subject() != asked_about:
            self._cancel_missed()  # another comparison is running or paused now
            return
        self._continue_after_pause = False
        if comparing and self._hooks.persistent_compare and not CANCEL_WHILE_RUNNING:
            self._cancel_once_paused = True
            self._pause.set()
            self._workspace.set_status(msg.DUP_JOBS_DISCARDING())
            return
        if comparing:
            self._cancel.set()
            self._workspace.set_status(msg.DUP_JOBS_CANCELLING())
            nonce = self._segment_nonce
            if self._hooks.persistent_compare and nonce is not None:
                # 0.8.64 (T1017g): the comparison the service planned for the segment, before
                # the pause this window knew (the server may have started over since).
                named_now = self._segment_plans.get(nonce) or self._segment_continues
                self._send_cancel(nonce, segment=nonce, checkpoint_id=named_now)
            return
        if paused is None:
            return
        self._cancel_pause(paused)

    def _cancel_pause(self, paused: Mapping[str, Any]) -> None:
        """Send Cancel for the paused comparison's exact pause (its receipt)."""

        named = paused.get("checkpoint_id")
        segment = paused.get("segment_id")
        done = paused.get("groups_done")
        self._send_cancel(
            self._receipt_key(paused),
            checkpoint_id=named if isinstance(named, str) else None,
            segment=segment if isinstance(segment, str) else None,
            groups_done=done if isinstance(done, int) else None,
        )

    @staticmethod
    def _receipt_key(paused: Mapping[str, Any]) -> str:
        segment = paused.get("segment_id")
        if isinstance(segment, str) and segment:
            return segment
        return f"{paused.get('checkpoint_id')}:{paused.get('groups_done')}"

    def _cancel_subject(self) -> object:
        """What a Cancel asked now is about: the running segment (its nonce) or the paused
        comparison's exact pause (the segment that wrote it, or for one written before
        0.8.64 its comparison and groups done); None: nothing to cancel.

        0.8.64 (T1017e): a segment's own pause has the segment's nonce, so a question asked
        while it ran still stands once it paused (it said the comparison had ended)."""

        if self._comparing():
            return ("segment", self._segment_nonce or self._segments_started)
        paused = self._paused
        if paused is None:
            return None
        return ("segment", self._receipt_key(paused))

    def _cancel_missed(self) -> None:
        """A Cancel confirmed after the comparison it asked about ended: nothing was cancelled
        (the comparison running or paused now is another one, or none is: T1017d)."""

        if self._cancel_subject() is None:
            self._workspace.set_status(msg.DUP_JOBS_FINISHED() + " " + self._compared_text())
            return
        self._workspace.set_status(msg.DUP_JOBS_MISSED())

    def _cancel_in_flight(self) -> bool:
        return self._slots["control"].thread is not None or self._taking_back is not None

    def _learn_store(self, service: object) -> None:
        """(A worker thread.) 0.8.64 (T1017g): where the service keeps the comparison (its
        cache folder), so a Cancel is kept there without building a service first. A service
        that keeps no Cancel (a test's own) says nothing."""

        if not callable(getattr(service, "record_duplicate_cancel_intent", None)):
            return
        folder = getattr(getattr(service, "paths", None), "cache_dir", None)
        if isinstance(folder, Path):
            self._checkpoint_dir = folder

    def _cancel_writer(self) -> _StoreWriter | _ServiceWriter:
        folder = self._checkpoint_dir
        if folder is not None:
            return _StoreWriter(folder)
        return _ServiceWriter(self._hooks.service_factory)

    def _send_cancel(
        self,
        key: str,
        *,
        checkpoint_id: str | None = None,
        segment: str | None = None,
        groups_done: int | None = None,
        kept: _KeptCancel | None = None,
    ) -> None:
        """Send Cancel to the comparison now, naming a segment or an exact pause (0.8.64,
        T1017e). The comparison deletes the progress only while it is still that; its answer
        settles the comparison here (``_cancel_answered``).

        0.8.64 (T1017f): it is kept on disk first, on a thread of its own (``_KeptCancel``), so
        a Cancel waiting behind another one, or for the control lock, is never lost when the
        window closes. A control that fails takes it back (the window says it failed), unless a
        look at the comparison honoured it first: then that is the answer. The worker as a
        whole is bounded (``CONTROL_WATCHDOG_MS``).

        0.8.64 (T1017g): it is kept in the cache folder directly (no service is built first),
        and the control is never sent while it is being kept: sent without it, a control the
        window then took back could still discard the progress. A control that failed and could
        not be taken back for certain says the Cancel may still apply."""

        if kept is None:
            kept = _KeptCancel(self._cancel_writer(), checkpoint_id, segment, groups_done)
            self._kept_cancels.append(kept)
        factory = self._hooks.service_factory

        def work() -> object:
            send, intent = kept.wait_to_send()
            if not send:
                # Taken back by the watchdog, which dropped this worker's result already.
                return {"control": "cancel", "outcome": "requested"}
            options: dict[str, Any] = {
                "patterns": "checkpoint",
                "control": "cancel",
                "checkpoint_id": checkpoint_id,
                "segment": segment,
                "groups_done": groups_done,
            }
            if intent is not None:
                options["intent"] = intent
            try:
                service = factory()
                self._learn_store(service)
                return service.audit_duplicate_copies(**options)
            except Exception:
                taken = kept.withdraw_after_failure()
                if taken is not None and isinstance(taken.get("outcome"), str):
                    return _answer_only(taken)  # honoured before it failed here: its answer
                raise

        def done(result: object) -> None:
            self._control_settled(kept)
            self._cancel_answered(key, _mapping(result))

        def failed(message: str) -> None:
            self._control_settled(kept)
            self._cancel_answers.pop(key, None)
            words = msg.DUP_JOBS_FAILED()
            if kept.unsure:
                words = msg.DUP_JOBS_PENDING()
                if self._after_cancel is not None:
                    self._after_cancel = None  # never run blindly (N2: said here)
                    words = f"{words} {msg.DUP_JOBS_NEXT()}"
            # 0.8.64 (T1017f): the words stay in front of the comparison's result and page.
            self._status_note = words
            held, self._awaiting_answer = self._awaiting_answer, None
            if held is not None:
                self._show_paused_result(held)
            self._workspace.set_status(
                f"{words} {self._checkpoint_line()}".strip(),
                error=msg.DUP_JOBS_ERROR(detail=message),
            )

        def later() -> None:
            self._send_cancel(
                key,
                checkpoint_id=checkpoint_id,
                segment=segment,
                groups_done=groups_done,
                kept=kept,
            )

        # 0.8.64 (T1017h): a Cancel waiting already goes first, and this one after it (one that
        # replaced it was never sent from here, and its answer never shown).
        slot = self._slots["control"]
        pending = self._taking_back
        if slot.thread is not None:
            slot.queued = self._then(slot.queued, later)
            return
        if pending is not None:  # 0.8.64 (T1017g): after the take-back being settled
            self._taking_back = replace(pending, queued=self._then(pending.queued, later))
            return
        self._cancel_answers[key] = None
        if self._run("control", work, done, failed):
            self._watch_control(key, kept)

    def _control_settled(self, kept: _KeptCancel) -> None:
        kept.sent = True
        if kept in self._kept_cancels:
            self._kept_cancels.remove(kept)
        if self._control_watch is not None:
            self._control_watch.stop()

    def _watch_control(self, key: str, kept: _KeptCancel) -> None:
        """0.8.64 (T1017f): nothing waits for the Cancel's worker forever."""

        if self._control_watch is not None:
            self._control_watch.stop()
            self._control_watch.deleteLater()
        generation = self._slots["control"].generation
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(CONTROL_WATCHDOG_MS)
        timer.timeout.connect(lambda: self._control_timed_out(generation, key, kept))
        self._control_watch = timer
        timer.start()

    def _control_timed_out(self, generation: int, key: str, kept: _KeptCancel) -> None:
        """The Cancel's worker gave no answer in time: the window stops waiting for it (its
        thread finishes on its own, its result is dropped). The Cancel is taken back, then
        settled against the same receipt: honoured meanwhile, that is its answer; else the
        comparison is still paused, and queued work goes on. When even that is not known, what
        waited for the answer (a comparison it could continue) is dropped, never run blindly.

        0.8.64 (T1017g): the take-back runs on a thread of its own and is settled when it
        answers (``_took_back``), or once it has had its time: never joined on this thread."""

        slot = self._slots["control"]
        if self._closed or slot.thread is None or slot.generation != generation:
            return
        thread, job = slot.thread, slot.job
        slot.thread = slot.job = None
        slot.on_done = slot.on_failed = None
        queued, slot.queued = slot.queued, None
        thread_lifetime.leave_behind(thread, job)
        kept.sent = True
        if kept in self._kept_cancels:
            self._kept_cancels.remove(kept)
        self._take_backs += 1
        token = self._take_backs
        self._taking_back = _TakeBack(token, key, queued)

        def take_back() -> None:
            found = kept.take_back(KEEP_CANCEL_SECONDS)
            with suppress(RuntimeError):  # the window is gone: nothing to settle
                self.cancel_taken_back.emit(token, found)

        threading.Thread(target=take_back, name="dup-cancel-take-back", daemon=True).start()
        if self._take_back_timer is not None:
            self._take_back_timer.stop()
            self._take_back_timer.deleteLater()
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(int(KEEP_CANCEL_SECONDS * 1000) + TAKE_BACK_GRACE_MS)
        timer.timeout.connect(lambda: self._took_back(token, None))
        self._take_back_timer = timer
        timer.start()
        self._show_busy()

    @Slot(int, object)
    def _took_back(self, token: int, taken: object) -> None:
        """The watchdog's take-back answered (or had its time: ``taken`` None, not known)."""

        pending = self._taking_back
        if pending is None or pending.token != token:
            return
        self._taking_back = None
        if self._take_back_timer is not None:
            self._take_back_timer.stop()
        if self._closed:
            return
        found = taken if isinstance(taken, Mapping) else None
        if found is not None and isinstance(found.get("outcome"), str):
            self._cancel_answered(pending.key, _answer_only(found))
        else:
            self._cancel_unconfirmed(pending.key, found)
        self._show_busy()
        if pending.queued is not None:
            pending.queued()
        self._run_after_cancel()

    def _cancel_unconfirmed(self, key: str, taken: Mapping[str, Any] | None) -> None:
        """A Cancel the window stopped waiting for. Taken back for certain (``withdrawn``): it
        never applies, so the comparison is as it was. Else it may still apply (0.8.64, T1017g:
        the window said "still paused", and the Cancel discarded the progress afterwards), and
        what waited for it is not started, which the window says (it was dropped silently)."""

        self._cancel_answers.pop(key, None)
        known = taken is not None and taken.get("withdrawn") is True
        dropped = not known and self._after_cancel is not None
        if dropped:
            self._after_cancel = None  # never run blindly
        if key == self._segment_nonce and not self._segment_settled:
            if dropped:
                self._status_note = msg.DUP_JOBS_NEXT()  # in front of the segment's own result
            return  # this window's own segment still runs: its own Cancel and result settle it
        held, self._awaiting_answer = self._awaiting_answer, None
        if held is not None:
            self._show_paused_result(held)
        if known:
            # The receipt read as it was taken back (from the cache folder only): still paused?
            checkpoint = (taken or {}).get("checkpoint")
            still = (
                bool(checkpoint.get("exists"))
                if isinstance(checkpoint, Mapping)
                else self._paused is not None
            )
            words = msg.DUP_JOBS_UNCONFIRMED() if still else msg.DUP_JOBS_ENDED()
        else:
            words = msg.DUP_JOBS_PENDING()
        if dropped:
            words = f"{words} {msg.DUP_JOBS_NEXT()}"
        self._status_note = words
        self._workspace.set_status(f"{words} {self._checkpoint_line()}".strip())

    def _cancel_answered(self, key: str, answer: Mapping[str, Any]) -> None:
        """A Cancel's answer: it settles the comparison it named, now or (a segment whose
        result has not arrived) with that result.

        0.8.64 (T1017f): a result held for it is settled now, also while the comparison's
        thread is still ending (it returned early, and the job stayed "Cancelling")."""

        self._cancel_answers[key] = answer
        if key == self._segment_nonce:
            held = self._awaiting_answer
            if held is not None:
                self._awaiting_answer = None
                if self._discarded(answer):
                    self._ended_cancelled.add(key)
                    self._comparison_cancelled(_mapping(answer.get("checkpoint")))
                    return
                self._show_paused_result(held)
            elif not self._segment_settled:
                return  # its result settles it (``_settle_comparison``)
        if key in self._ended_cancelled:
            return  # it ended cancelled already
        if self._discarded(answer):
            self._comparison_cancelled(_mapping(answer.get("checkpoint")))
            return
        self._show_cancel_answer(answer)

    def _show_cancel_answer(self, answer: Mapping[str, Any]) -> None:
        """A Cancel that discarded nothing says why, and keeps saying it in front of the pages
        read after it (0.8.64, T1017f: a later result or page dropped it)."""

        outcome = answer.get("outcome")
        if outcome == "requested":
            return  # the comparison running is that segment: its end settles it
        checkpoint = answer.get("checkpoint")
        if isinstance(checkpoint, Mapping):
            self._note_checkpoint(checkpoint)
        if self._paused is None and self.compare_job.state != "finished":
            # A comparison that finished stays shown as finished (its answer came after it).
            self.compare_job.forget()
        if outcome in {"already_finished", "already_completed"}:
            words = msg.DUP_JOBS_FINISHED()
        else:
            message = answer.get("message")
            words = str(message) if isinstance(message, str) and message else msg.DUP_JOBS_NOTHING()
        self._status_note = words
        line = self._checkpoint_line()
        self._workspace.set_status(f"{words} {line or self._compared_text()}")
        self._show_busy()

    def _settle_held_answer(self) -> None:
        """The comparison's thread ended: a result held for its Cancel's answer, which has
        arrived, is settled (``_cancel_answered``), and a job its result ended is no longer
        shown as running or cancelling (forgetting it waited for the thread)."""

        key = self._segment_nonce
        if self._awaiting_answer is not None and key is not None:
            answer = self._cancel_answers.get(key)
            if answer is not None:
                self._cancel_answered(key, answer)
        job = self.compare_job
        if (
            self._segment_settled
            and self._awaiting_answer is None
            and self._paused is None
            and job.state in {"running", "cancelling"}
        ):
            job.forget()

    @staticmethod
    def _discarded(answer: Mapping[str, Any]) -> bool:
        """The Cancel discarded the progress it named (a service without an outcome, the
        tests' own, discards whatever is paused)."""

        outcome = answer.get("outcome")
        return outcome == "cancelled" or (outcome is None and "control" not in answer)

    def _run_after_cancel(self) -> None:
        """What waited for a Cancel to be answered (a comparison it could continue)."""

        then, self._after_cancel = self._after_cancel, None
        if then is None or self._closed:
            return
        slot = self._slots["audit"]
        if slot.thread is None:
            then()
        elif slot.queued is None:
            slot.queued = then

    def _shown_comparison(self) -> str:
        return (
            " " + msg.DUP_JOBS_SHOWN(time=_clock(self._compared_at))
            if self._compared_at is not None
            else ""
        )

    def _audit_page(
        self,
        offset: int,
        *,
        replace: bool,
        saved: bool = False,
        from_checkpoint: str = "auto",
    ) -> None:
        requested_pattern = self._pattern
        filters = self._workspace.patterns
        requested_search, requested_subsets = filters.selected_filters()
        skipped_groups = tuple(self._skipped_groups) if saved else ()
        persistent = self._hooks.persistent_compare
        page_size = self._saved_page_size if persistent else AUDIT_PAGE
        cancel = self._cancel
        pause = self._pause
        nonce = uuid4().hex
        continues = None
        if not saved:
            cancel.clear()
            pause.clear()
            self._status_note = None
            self._continue_after_pause = False
            if from_checkpoint != "continue":
                self._segment = (0, None)
            # 0.8.64 (T1017e): this segment's nonce, and the paused comparison it may continue.
            paused_now = self._paused if from_checkpoint != "start_over" else None
            named = None if paused_now is None else paused_now.get("checkpoint_id")
            continues = named if isinstance(named, str) else None
        plans = self._segment_plans

        def planned(checkpoint_id: str) -> None:
            # 0.8.64 (T1017f): on the worker thread, as the segment takes the comparison: which
            # one it works on, so this window's Cancel names it (an automatic Continue of a
            # pause this window never saw named none, and the Cancel answered "replaced").
            plans[nonce] = checkpoint_id

        last_stage = ""
        last_report = 0.0

        def progress(done: int, total: int | None, message: str) -> None:
            nonlocal last_stage, last_report

            # On the worker thread: a cancel stops the audit here (every 25 groups), and the
            # signal is delivered on the GUI thread (a controller already gone, the window
            # closed, raises RuntimeError: nothing to show then). 0.8.64 (T1017b): a saved
            # comparison's Cancel is the comparison's own (``cancel_requested`` below).
            if cancel.is_set() and not persistent:
                raise _ComparisonCancelled(CANCELLED_MESSAGE)
            # 0.8.61: which stage reports (the files checked for a video track, then the groups).
            if message in _PREPARATION:
                self._preparing.set()
                try:
                    # Counting can finish hundreds of chunks in one window turn. Keep
                    # stage boundaries and check for Pause and Cancel on every chunk.
                    now = time.monotonic()
                    if (
                        message != last_stage
                        or done == total
                        or pause.is_set()
                        or now - last_report >= 0.075
                    ):
                        self.preparation_progressed.emit(done, total or 0, message)
                        last_stage, last_report = message, now
                    if pause.is_set():
                        self.preparation_progressed.emit(done, total or 0, "paused")
                        while pause.is_set() and not self._closed and not self._cancel_once_paused:
                            if cancel.wait(0.05):
                                break
                finally:
                    self._preparing.clear()
                return
            self._audit_stage = message
            with suppress(RuntimeError):
                self.audit_progressed.emit(int(done), int(total or 0))

        def work() -> object:
            # 0.8.37 (part SC, U-01): the library read (every file, its look-alike groups and
            # whole albums, kept for later pages) is a large, long-lived build: no automatic
            # full collection while it runs (each held the interpreter lock 0.6-1.2 s at
            # 300,000 tracks while the window waited).
            with long_lived_build():
                service = self._hooks.service_factory()
                if persistent:
                    self._learn_store(service)
                if persistent and saved:
                    return service.audit_duplicate_copies(
                        patterns="saved",
                        pattern=requested_pattern,
                        limit=page_size,
                        offset=offset,
                        progress=progress,
                        search=requested_search,
                        subsets=requested_subsets
                        if "kept" in requested_subsets
                        else (*requested_subsets, "removable"),
                        skipped_groups=skipped_groups,
                    )
                if persistent:
                    # 0.8.61: the comparison keeps a checkpoint; a Pause holds it after the
                    # groups in progress, and a Continue goes on from the next one.
                    # 0.8.64 (T1017b): a Cancel ends it at its next report or group, and the
                    # comparison discards its own progress while it still holds the comparison
                    # (``set_aside: "cancelled"``). Nothing is discarded after it: a discard
                    # asked once it let go removed another comparison's progress.
                    return service.audit_duplicate_copies(
                        patterns="compare",
                        pattern=requested_pattern,
                        limit=page_size,
                        offset=offset,
                        progress=progress,
                        from_checkpoint=from_checkpoint,
                        pause_requested=pause.is_set,
                        cancel_requested=cancel.is_set,
                        segment=nonce,
                        on_plan=planned,
                    )
                return service.audit_duplicate_copies(
                    statuses=["copies"], limit=AUDIT_PAGE, offset=offset, progress=progress
                )

        read = (requested_pattern, requested_search, requested_subsets)

        def done(result: object) -> None:
            if saved:
                self._reading_filters = None
            if requested_pattern != self._pattern:
                if not saved:
                    # Another pattern was chosen meanwhile: its page is read next, and this
                    # comparison's job is still settled (T1017b: it stayed Running).
                    self._workspace.set_progress(None)
                    self._settle_comparison(_mapping(result))
                    self._filters_read_pending = True
                return
            if saved and (requested_search, requested_subsets) != filters.selected_filters():
                return  # dropped: the page shown stays what it was
            self._shown_filters = read if saved else None
            self._audit_done(result, replace, saved=saved)
            if not saved and (
                filters.has_filters()
                or (
                    persistent
                    and any(
                        pattern.get("removable_groups", pattern.get("groups"))
                        != pattern.get("groups")
                        for pattern in _entries(
                            _mapping(_mapping(result).get("summary")).get("patterns")
                        )
                    )
                )
            ):
                self._filters_read_pending = True

        self._reading_saved = saved
        started = self._run("audit", work, done, self._audit_failed)
        if started:
            self._reading_filters = read if saved else None
        if started and not saved:
            self._copies_changed = False
            self._segments_started += 1
            self._segment_nonce = nonce
            self._segment_continues = continues
            self._segment_settled = False
            for earlier in [key for key in list(plans) if key != nonce]:
                plans.pop(earlier, None)
            # Reading the library takes seconds on a large one: a busy bar until the groups
            # are compared, then how many are.
            job = self.compare_job
            job.controls = _compare_controls(persistent)
            job.begin(None)
            self._workspace.set_progress(0)
            self._workspace.set_status(msg.DUP_JOBS_START())

    @Slot(int, int, str)
    def _show_preparation(self, done: int, total: int, stage: str) -> None:
        if self._closed or not self._comparing() or self._cancel.is_set():
            return
        job = self.compare_job
        if stage == "paused":
            if self._pause.is_set():
                job.state = "paused"
                job.progress.pause()
                self._workspace.set_status(msg.DUP_PREP_HOLD())
            return
        if self._preparation_stage != stage:
            job.unit = "files"
            job.begin(total or None)
            self._preparation_stage = stage
        job.advance(done, total or None)
        self._workspace.set_progress(done, total)
        self._workspace.set_status(
            msg.DUP_PREP_PROGRESS(stage=_PREPARATION[stage](), line=job.line())
        )

    @Slot(int, int)
    def _show_audit_progress(self, done: int, total: int) -> None:
        if self._closed or self._slots["audit"].thread is None:
            return
        self._workspace.set_progress(done, total)
        if not total:
            return
        stage = self._audit_stage
        if self._preparation_stage:
            self._preparation_stage = ""
            self.compare_job.unit = msg.DUP_JOBS_GROUPS()
            self.compare_job.begin(None)
        if stage.startswith(VIDEO_CHECK_PREFIX):
            # 0.8.61: files never checked for a video track are checked first (read once).
            line = stage.rstrip(".")
            if line == f"{VIDEO_CHECK_PREFIX}: {done:,} of {total:,}":
                line = msg.DUP_JOBS_VIDEO(done=done, total=total)
            self._workspace.set_status(msg.DUP_JOBS_PROGRESS(line=line))
            return
        # 0.8.61: the whole comparison's scope (every look-alike group), counted on from the
        # groups compared before a Pause, with the time left from the measured rate.
        job = self.compare_job
        progress = job.progress
        if progress.total != total or done < progress.done:
            start, seconds = self._segment
            state = job.state
            job.begin(total, done=done)
            if done and done == start:
                progress.rebase(done, carried_seconds=seconds)
            if state in {"paused", "pausing"}:
                job.state = "pausing"
                progress.pause()
        job.advance(done, total)
        progress_label = (
            msg.DUP_JOBS_PROGRESS if job.state in {"paused", "pausing"} else msg.DUP_JOBS_COMPARING
        )
        self._workspace.set_status(progress_label(line=job.line()))

    def _audit_done(self, result: object, replace: bool, *, saved: bool = False) -> None:
        self._workspace.set_progress(None)
        persistent = self._hooks.persistent_compare
        if self._cancel.is_set() and not saved and not persistent:
            # Cancelled as it finished: discarded like any cancelled comparison.
            self._audit_failed(CANCELLED_MESSAGE)
            return
        document = _mapping(result)
        if saved:
            checkpoint = document.get("checkpoint")
            if isinstance(checkpoint, Mapping):
                self._note_checkpoint(checkpoint)
        elif not self._settle_comparison(document):
            return
        snapshot = bool(document.get("compared"))
        if saved and not snapshot:
            line = self._checkpoint_line()
            note = self._status_note
            if line or note:
                self._workspace.set_status(f"{note} {line}".strip() if note else line)
            return
        matching = int(document.get("matching") or 0)
        offset = int(document.get("offset") or 0)
        if saved and offset and offset >= matching:
            self._filters_read_pending = True
            return
        items = [dict(item) for item in _entries(document.get("items"))]
        selected = self._workspace.selected_group_id()
        if replace:
            self._leave_step()
            self._step_choices.clear()
            self._step_history.clear()
            self._clear_waveforms()
        if replace and not saved:
            # A comparison replaces the temporary checkboxes, never a keeper preference.
            self._unchecked.clear()
            self._remember.clear()
            self._asked.clear()
            self._changed_since_preview.clear()
            self._revisions.clear()
            self._own.clear()
            self._plans.clear()
            self._skipped_groups.clear()
            self._workspace.patterns.set_skipped_count(0)
        self._items = items if replace else [*self._items, *items]
        try:
            self._choices = self._hooks.keepers.choices(self._items)
        except OSError:
            self._workspace.set_status(msg.DUP_ACTIONS_NOTHING(), error=msg.DUP_KEEP_BLOCKED())
            return
        self._audited = True
        compared_at = document.get("compared_at")
        self._compared_at = (
            datetime.fromisoformat(compared_at).astimezone()
            if isinstance(compared_at, str)
            else datetime.now().astimezone()
        )
        self._page_offset = offset if snapshot else None
        single = snapshot and matching <= self._saved_page_size
        self._saved_pager.setProperty("singlePage", single)
        self._saved_pager.setVisible(snapshot and not single)
        if snapshot:
            self._saved_pager.set_state(
                offset // self._saved_page_size, self._saved_page_size, matching
            )
        patterns = _entries(_mapping(document.get("summary")).get("patterns")) if snapshot else []
        self._workspace.patterns.setVisible(snapshot)
        current = document.get("comparison_id")
        self._comparison_id = current if isinstance(current, str) else None
        if document.get("changed_while_comparing") and self._comparison_id is not None:
            self._changed_comparisons.add(self._comparison_id)
        self._workspace.patterns.set_counts(
            patterns,
            self._pattern,
            pilot_count=self._hooks.pilot_groups(),
            stale=bool(document.get("stale")),
        )
        self._workspace.patterns.set_skipped_count(
            len(self._skipped_groups), matching=document.get("matching_skipped")
        )
        self._workspace.patterns.set_filter_results(snapshot, matching)
        observed = document.get("plex_facts_observed_at")
        self._workspace.patterns.set_plex_facts(
            bool(document.get("plex_facts_configured")),
            observed if isinstance(observed, str) else None,
        )
        self._workspace.patterns.set_plex_busy(self.plex_facts_job.active())
        next_offset = document.get("next_offset")
        self._next_offset = next_offset if isinstance(next_offset, int) else None
        line = self._checkpoint_line()
        said = self._compared_text(document) + (f" · {line}" if line else "")
        note = self._status_note
        self._workspace.set_status(f"{note} {said}" if note else said)
        # 0.8.61: how many files the comparison left out because they hold a video track.
        self._workspace.set_video_note(
            video_tracks_left_out(document), video_tracks_unknown(document)
        )
        self._workspace.show_compared(True)
        self._workspace.set_groups(
            self._items,
            more=not snapshot and self._next_offset is not None,
            keep_selection=selected,
        )
        total = sum(
            int(entry.get("removable_groups", entry.get("groups")) or 0) for entry in patterns
        )
        if snapshot and not self._items:
            panel = self._workspace.comparison
            filters = self._workspace.patterns
            if filters.has_filters():
                search, keys = filters.selected_filters()
                names = [filters.subset_buttons[key].text().replace("&", "") for key in keys]
                if search:
                    names.append(search)
                hidden = filters.selected_group_count()
                panel.empty_label.setText(
                    msg.DUP_FILTER_HIDDEN(
                        filters=", ".join(names), groups=msg.DUP_FILTER_GROUPS(n=hidden)
                    )
                )
                panel.clear_filters.show()
            else:
                panel.empty_label.setText(msg.DUP_NO_ACTIONS())
        self.groups_counted.emit(total if snapshot else len(self._items))

    def _compared_text(self, document: Mapping[str, Any] | None = None) -> str:
        """ "Compared at 14:05 · 6 groups · 200 of 1,234 look-alike groups compared; Compare more
        for the rest" (local time)."""

        at = self._compared_at
        words = [msg.DUP_JOBS_AT(time=_clock(at)) if at is not None else msg.DUP_JOBS_COMPARED()]
        if document is None or not document.get("compared"):
            words.append(msg.DUP_FILTER_GROUPS(n=len(self._items)))
        if document is not None and document.get("compared"):
            if document.get("changed_while_comparing") or (
                document.get("stale") and document.get("comparison_id") in self._changed_comparisons
            ):
                # 0.8.60: the automation server (or another window) wrote meanwhile.
                words.append(msg.DUP_JOBS_DURING())
            elif document.get("stale"):
                words.append(msg.DUP_JOBS_STALE())
            elif int(document.get("matching") or 0) > len(self._items):
                words.append(msg.DUP_JOBS_VIEW(count=int(document.get("matching") or 0)))
            return " \u00b7 ".join(words)
        if document is not None:
            compared = int(document.get("offset", 0) or 0) + int(document.get("scanned", 0) or 0)
            total = int(document.get("clusters_total", 0) or 0)
            words.append(
                msg.DUP_JOBS_SOME(count=compared, total=total)
                if self._next_offset is not None
                else msg.DUP_JOBS_ALL(n=total)
            )
        return " · ".join(words)

    def _compare_paused(self) -> None:
        """The comparison holds at a group boundary with its checkpoint (0.8.61)."""

        job = self.compare_job
        status = self._paused
        if status is not None:
            # The checkpoint's own count: the progress reports came every 25 groups.
            done, total = status.get("groups_done"), status.get("groups_total")
            if isinstance(done, int) and isinstance(total, int) and total > 0:
                job.progress.advance(done, total)
        job.progress.pause()
        job.state = "paused" if status is not None else "finished"
        self._pause.clear()
        line = self._checkpoint_line() or msg.DUP_JOBS_PAUSED()
        note = self._status_note
        self._workspace.set_status(f"{note} {line}" if note else line)
        if self._cancel_once_paused:
            # 0.8.64 (T1017f, ``CANCEL_WHILE_RUNNING`` False): the Pause a Cancel asked for
            # holds: the Cancel goes to that exact pause.
            self._cancel_once_paused = False
            if self._paused is not None:
                self._cancel_pause(self._paused)
            return
        if self._continue_after_pause and self._paused is not None:
            self._continue_after_pause = False
            self._slots["audit"].queued = self._resume_compare

    def _settle_comparison(self, document: Mapping[str, Any]) -> bool:
        """The comparison ended: its job and checkpoint say how (cancelled, paused or finished).
        True when it finished and its page is to be shown.

        0.8.64 (T1017b): the result says how it ended, not the Cancel: one pressed after it
        finished left the older comparison shown and said it cancelled. Also called when its
        page is not shown (another pattern was chosen meanwhile): the job stayed Running.

        0.8.64 (T1017e): with the answer to the Cancel sent for this segment. It paused and let
        go before the Cancel reached it: the answer says whether its pause was discarded, and
        a paused result waits for that answer (what was queued waits too)."""

        self._cancel.clear()
        self._segment_settled = True
        key = self._segment_nonce
        checkpoint = document.get("checkpoint")
        if isinstance(checkpoint, Mapping) and checkpoint.get("set_aside") == "cancelled":
            self._cancel_once_paused = False
            if key is not None:
                self._ended_cancelled.add(key)
            self._comparison_cancelled(checkpoint)
            return False
        answer = None if key is None else self._cancel_answers.get(key)
        if document.get("paused"):
            if answer is not None and self._discarded(answer):
                if key is not None:
                    self._ended_cancelled.add(key)
                self._comparison_cancelled(_mapping(answer.get("checkpoint")))
                return False
            if key is not None and key in self._cancel_answers and answer is None:
                self._awaiting_answer = document
                slot = self._slots["audit"]
                queued, slot.queued = slot.queued, None
                if queued is not None:
                    self._after_cancel = self._then(self._after_cancel, queued)
                return False
            self._show_paused_result(document)
            if answer is not None:
                # 0.8.64 (T1017f): its Cancel's answer came first (``continued``, ``replaced``):
                # it stays in front of this result and of the pages read after it.
                self._show_cancel_answer(answer)
            return False
        self._cancel_once_paused = False
        if isinstance(checkpoint, Mapping):
            self._note_checkpoint(checkpoint)
        self.compare_job.state = "finished"
        self.compare_job.progress.pause()
        if answer is not None and answer.get("outcome") != "requested":
            self._status_note = msg.DUP_JOBS_FINISHED()
        return True

    @staticmethod
    def _then(first: Callable[[], None] | None, second: Callable[[], None]) -> Callable[[], None]:
        if first is None:
            return second

        def both() -> None:
            first()
            second()

        return both

    def _show_paused_result(self, document: Mapping[str, Any]) -> None:
        checkpoint = document.get("checkpoint")
        if isinstance(checkpoint, Mapping):
            self._note_checkpoint(checkpoint)
        self._compare_paused()

    def _comparison_cancelled(self, checkpoint: Mapping[str, Any]) -> None:
        """The comparison ended cancelled and discarded its own progress (0.8.64, T1017b): the
        last finished comparison stays shown."""

        self._pause.clear()
        self._note_checkpoint(checkpoint)
        self.compare_job.forget()
        self._status_note = msg.DUP_JOBS_CANCELLED()
        self._workspace.set_status(msg.DUP_JOBS_CANCELLED() + self._shown_comparison())
        self._show_busy()

    def _audit_failed(self, message: str) -> None:
        self._workspace.set_progress(None)
        self._reading_filters = None  # the page shown stays what it was
        # 0.8.64 (T1017c): the failure's words replace a cancellation's; a later page read put
        # the cancellation back in front of its own.
        self._status_note = None
        cancelled = self._cancel.is_set() or message == CANCELLED_MESSAGE
        self._cancel.clear()
        self._pause.clear()
        if not self._reading_saved:
            self._segment_settled = True
            self._cancel_once_paused = False
        persistent = self._hooks.persistent_compare
        if cancelled and not persistent:
            # Nothing of the cancelled comparison is kept; the last finished one stays shown.
            self.compare_job.forget()
            self._workspace.set_status(msg.DUP_JOBS_CANCELLED() + self._shown_comparison())
            return
        if cancelled:
            # 0.8.64 (T1017b): a saved comparison cancels itself and returns; this one failed
            # first. Its checkpoint is left as it is (the status read below says what is left;
            # Cancel on it discards it), never discarded unasked.
            self.compare_job.forget()
        elif self.compare_job.state not in {"paused", "pausing"}:
            self.compare_job.state = "finished"
        self._workspace.set_status(
            msg.DUP_JOBS_COMPARE_FAILED(), error=msg.DUP_JOBS_COMPARE_ERROR(detail=message)
        )
        if self._hooks.persistent_compare:
            # A comparison that could not continue says why; its status follows.
            self._slots["audit"].queued = lambda: self._read_checkpoint(lambda _status: None)

    # -- one group -----------------------------------------------------------------------------

    def item(self, group: str) -> dict[str, Any] | None:
        return next((item for item in self._items if item.get("group_id") == group), None)

    def _group_selected(self, group: str) -> None:
        if group != self._waveform_group:
            self._clear_waveforms(group)
        self._show(group)
        self._detail_timer.start()

    def _clear_waveforms(self, group: str | None = None) -> None:
        self._waveform_cancel.set()
        self._waveforms.clear()
        self._waveform_group = group

    def _shown_item(self, group: str) -> dict[str, Any] | None:
        """The audit's group, with the user's chosen kept copy marked until the plan says so.

        The choice replaces the kept copy of its own format class: when the ranking kept one
        copy of each class, the other class's kept copy stays kept (the preview then says
        exactly what is kept).
        """

        item = self.item(group)
        chosen = self._choices.get(group)
        if item is None or not chosen:
            return item
        entries = _entries(item.get("members"))
        chosen_member = next(
            (entry for entry in entries if copy_key(str(entry.get("path"))) == copy_key(chosen)),
            None,
        )
        kept = [entry for entry in entries if entry.get("kept") and not entry.get("own_copy_of")]
        own = {copy_key(str(entry.get("path"))) for entry in entries if entry.get("own_copy_of")}
        others: set[str] = set()
        if chosen_member is not None and len({bool(entry.get("lossless")) for entry in kept}) > 1:
            others = {
                copy_key(str(entry.get("path")))
                for entry in kept
                if bool(entry.get("lossless")) != bool(chosen_member.get("lossless"))
            }
        members = [
            {
                **member,
                "kept": copy_key(str(member.get("path"))) in {copy_key(chosen), *others, *own},
            }
            for member in entries
        ]
        return {**item, "members": members, "kept_by": "you", "kept_path": chosen}

    def _display_choices(self, item: Mapping[str, Any]) -> Mapping[str, Any]:
        group = item["group_id"]
        if not (
            self._unchecked.get(group)
            or self._own.get(group)
            or group in self._choices
            or self._revisions.get(group)
        ):
            return item
        updated = self._shown_item(group) or item
        chosen = (
            set(self._candidates(updated)) - self._unchecked.get(group, set())
        ) | self._own.get(group, set())
        members = [{**m, "kept": m["path"] not in chosen} for m in _entries(updated.get("members"))]
        size = combined_size(m.get("size_bytes") for m in members if not m["kept"])
        return {**updated, "members": members, "bytes_freed": size, "removable": bool(chosen)}

    def _write_refusal(self, action: str = "remove copies", *, ask: bool) -> str | None:
        """Why a write may not start now. What the page then says is kept in mind, so that
        ``refresh_write_access`` can take it back."""

        refusal = self._hooks.write_refusal(action, ask=ask)
        if refusal:
            self._refusals.add(str(refusal))
        return refusal

    def refresh_write_access(self) -> None:
        """This window writes now, or a job has ended: a refusal shown before (under the shown
        group, or after a click) goes, and the group can be removed."""

        if self._closed or not self._refusals:
            return
        # Taken out first: reading the reason can report who writes, which comes back here.
        shown, self._refusals = self._refusals, set()
        if self._hooks.write_refusal(ask=False) in shown:
            self._refusals |= shown
            return
        page = self._workspace
        if page.shown_error in shown:
            page.set_status(page.status_label.text())
        if group := page.selected_group_id():
            self._show(group)

    def _show(self, group: str) -> None:
        item = self._shown_item(group)
        if item is None:
            self._workspace.summary_label.setText(summary_text(self._items))
            self._workspace.comparison.show_group(None)
            return
        plan = self._plans.get(group)
        current = self._plan_for(group)
        preview_group = None
        plex_status = None
        # A group the audit already keeps whole (nothing to remove) shows the audit's reasons;
        # its removal is never planned.
        selected_preview = None
        ticked = self._own.get(group, set())
        planned = bool(item.get("removable") or ticked)
        if planned and plan is not None and plan == current:
            selected_preview = plan.preview
            preview_group = self._preview_group(plan, item)
            plex_status = self._plex_status(plan.preview)
        display = [self._display_choices(row) for row in self._items]
        self._workspace.summary_label.setText(summary_text(display, selected_preview))
        for index, shown_row in enumerate(display):
            if shown_row is not self._items[index]:
                self._workspace.update_plan(
                    index, shown_row, bool(self._unchecked.get(shown_row["group_id"]))
                )
        view = group_view(
            item,
            format_duration=self._hooks.format_duration,
            preview_group=preview_group,
            plex_status=plex_status,
            refusal_messages=display_reasons,
            unchecked=frozenset(self._unchecked.get(group, set())),
            ticked=frozenset(ticked),
        )
        unchecked = self._unchecked.get(group, set())
        related = self._related(group)
        album_paths = (
            tuple(path for row in related for path in self._candidates(row))
            if view.album_decided and planned
            else ()
        )
        follows = ""
        if selected_preview:
            rows, _, _ = follow_rows(selected_preview)
            follows = "\n".join(
                f"{row.track} · {row.field} · {row.before} → {row.after}" for row in rows[:6]
            )
        elif current and planned:
            follows = ticks.DUP_TICK_READING()
        view = replace(
            view,
            remember=self._remember.get(group, False),
            bytes_freed=combined_size([self._display_choices(item).get("bytes_freed")]),
            keep_all=bool(unchecked and current is None and all(copy.keep for copy in view.copies)),
            changed=group in self._changed_since_preview,
            album_paths=album_paths,
            follows=follows,
            unticked=frozenset(unchecked),
        )
        if self._waveforms and self._waveform_group == group:
            view = replace(
                view,
                copies=tuple(
                    replace(copy, waveform=self._waveforms.get(normalize_path(Path(copy.path))))
                    for copy in view.copies
                ),
            )
        if current is None and planned:
            view = replace(
                view,
                removable=False,
                note=view.note or msg.DUP_ACTIONS_ALL(),
            )
        elif item.get("removable") and preview_group is None:
            # The removal's plan is read off the GUI thread (seconds on a large library).
            view = replace(view, note=view.note or msg.DUP_JOBS_PLAN())
        if (
            item.get("pattern") == "different_albums"
            and not view.album_decided
            and self._hooks.offer_album_override()
        ):
            view = replace(view, open_album_override=True)
        if view.album_decided and not item.get("removable"):
            view = replace(view, note=f"{view.note} {msg.DUP_ALBUM_HINT()}".strip())
        if (
            (item.get("removable") or view.open_album_override)
            and not self.write_running()
            and (reason := self._write_refusal(ask=False))
        ):
            view = (
                # Only read-only: the button stays clickable, and its click asks (0.9.7, owner).
                replace(view, note=reason)
                if isinstance(reason, ReadOnlyReason)
                else replace(
                    view, removable=False, keep_all=False, open_album_override=False, note=reason
                )
            )
        if group in self._choices:
            view = replace(view, note=f"{view.note} {msg.DUP_RELEASE_CHOICE()}".strip())
        comparison = self._workspace.comparison
        previous = comparison.view
        comparison.show_group(
            view,
            busy=self._slots["write"].thread is not None or self.pattern_job.active,
            files_removed=selected_preview.get("files_removed") if selected_preview else None,
        )
        if group == self._byte_check_group:
            comparison.set_byte_result(group, msg.DUP_ACTIONS_BYTES())
        elif checked := self._byte_results.get(group):
            if checked.revisions is None:
                comparison.set_byte_result(group, checked.text)
            elif previous is None or previous.group_id != group:
                self._byte_recheck_timer.start(0)

    def _apply_cached_covers(self) -> list[tuple[_CoverKey, str]]:
        pending: list[tuple[_CoverKey, str]] = []
        for card in self._workspace.comparison.cards:
            if card.isHidden():
                continue
            copy = card.copy
            key = (copy_key(copy.path), copy.cover_revision)
            if artwork := self._cover_cache.get(key):
                self._cover_cache.move_to_end(key)
                card.set_cover(artwork.image, artwork.words, artwork.width * artwork.height)
            else:
                pending.append((key, copy.path))
        return pending

    def _update_visible_covers(self, _path: str = "") -> None:
        if not self._closed and self._apply_cached_covers():
            self._cover_timer.start()

    def _read_visible_covers(self) -> None:
        slot = self._slots["artwork"]
        if slot.thread is not None:
            slot.queued = self._read_visible_covers
            return
        pending = self._apply_cached_covers()
        if not pending:
            return

        def work() -> tuple[tuple[_CoverKey, _CopyCover], ...]:
            return tuple((key, _read_copy_cover(path)) for key, path in pending)

        def done(result: object) -> None:
            for key, artwork in cast(tuple[tuple[_CoverKey, _CopyCover], ...], result):
                self._cover_cache[key] = artwork
            while len(self._cover_cache) > _COVER_CACHE_SIZE:
                self._cover_cache.popitem(last=False)
            # Apply only to the current cards. A previous selection may have finished meanwhile.
            self._apply_cached_covers()

        self._run("artwork", work, done, lambda _message: None)

    @staticmethod
    def _plex_status(preview: Mapping[str, Any]) -> str | None:
        user_data = _mapping(preview.get("user_data"))
        status = str(user_data.get("status") or "")
        if status == "off":
            return "off"
        plex = user_data.get("plex")
        if isinstance(plex, Mapping):
            return str(plex.get("status") or "") or None
        if isinstance(plex, str):
            return plex
        return None

    def _preview_group(self, plan: _Plan, item: Mapping[str, Any]) -> Mapping[str, Any] | None:
        """The preview's group of this audit group: removable, or refused with its reasons."""

        paths = {
            copy_key(str(member.get("path") or "")) for member in _entries(item.get("members"))
        }
        for entry in [
            *_entries(plan.preview.get("groups")),
            *_entries(plan.preview.get("refused")),
        ]:
            members = {
                copy_key(str(member.get("path") or "")) for member in _entries(entry.get("members"))
            }
            if members & paths:
                return entry
        return None

    def _related(self, group: str) -> list[Mapping[str, Any]]:
        item = self._shown_item(group)
        if not item:
            return []
        cluster = item.get("album_cluster_id")
        if cluster and item.get("album_rule") in {"whole_album", "album_vs_album"}:
            return [
                item,
                *(
                    other
                    for other in self._items
                    if other.get("album_cluster_id") == cluster and other["group_id"] != group
                ),
            ]
        return [item]

    @staticmethod
    def _candidates(item: Mapping[str, Any]) -> tuple[str, ...]:
        return tuple(
            str(m["path"])
            for m in _entries(item.get("members"))
            if not m.get("kept") and not m.get("own_copy_of") and m.get("path")
        )

    def _plan_for(self, group: str) -> _Plan | None:
        related = self._related(group)
        if not related:
            return None
        item = related[0]
        named = [str(m["path"]) for m in _entries(item.get("members"))]
        if len(named) < 2:
            return None
        paths = list(named)
        checked = list(self._candidates(item))
        for other in related[1:]:
            sibling = other["group_id"]
            if self._unchecked.get(sibling) or self._own.get(sibling) or sibling in self._choices:
                return None
            paths.extend(str(m["path"]) for m in _entries(other.get("members")))
            checked.extend(self._candidates(other))
        kept = tuple(path for path in named if path in self._unchecked.get(group, ()))
        own = tuple(path for path in named if path in self._own.get(group, ()))
        checked = [path for path in checked if path not in kept] + list(own)
        if not checked or len(checked) >= len(paths):
            return None
        plan_id = plan_group_id(normalize_path(Path(path)) for path in named)
        chosen = self._choices.get(group)
        return _Plan(
            paths=tuple(dict.fromkeys(paths)),
            keep={plan_id: Path(chosen)} if chosen else None,
            group_ids=(plan_id,),
            recovery_revision=self._recovery_revision,
            remove_own=own,
            checked=tuple(checked),
            songs=tuple(
                tuple(str(m["path"]) for m in _entries(row.get("members"))) for row in related
            ),
            kept=kept,
            remember=bool(kept and self._remember.get(group, False)),
            revision=self._revisions.get(group, 0),
        )

    def recovery_settings_changed(self) -> None:
        """Refresh the selected plan. Older reads for the same paths no longer apply."""

        self._recovery_revision += 1
        self._plans.clear()
        if group := self._workspace.selected_group_id():
            self._group_selected(group)

    def _read_selected_details(self) -> None:
        group = self._workspace.selected_group_id()
        if group is None:
            return
        item = self.item(group)
        if item is None:
            return
        plan = self._plan_for(group) if item.get("removable") or self._own.get(group) else None
        if plan is None:
            return

        def work() -> object:
            preview: Mapping[str, Any] = {}
            error = None
            try:
                preview = self._hooks.service_factory().preview_duplicate_copies_removal(
                    paths=[Path(path) for path in plan.paths],
                    group_ids=None if plan.group_ids is None else list(plan.group_ids),
                    keep=plan.keep,
                    recovery_capacity=False,
                    **_own_options([plan]),
                )
            except Exception as exc:  # shown in the banner
                error = str(exc) or type(exc).__name__
            return preview, error

        def done(result: object) -> None:
            if plan != self._plan_for(group):
                return
            preview, error = result if isinstance(result, tuple) else ({}, None)
            if not error:
                plan.preview = preview
                self._plans[group] = plan
            if self._workspace.selected_group_id() == group:
                self._show(group)
                if error:
                    self._workspace.set_status(
                        self._workspace.status_label.text(),
                        error=msg.DUP_ACTIONS_PLAN_ERROR(detail=str(error)),
                    )

        self._run("detail", work, done, self._detail_failed)

    def _detail_failed(self, message: str) -> None:
        self._workspace.set_status(self._workspace.status_label.text(), error=message)

    # -- the user's choices --------------------------------------------------------------------

    def choose_keep(self, path: str) -> None:
        """Keep ``path`` instead of the ranked copy ("" goes back to the ranking's choice)."""

        group = self._workspace.selected_group_id()
        if group is None:
            return
        item = self.item(group)
        if item is None or (
            path and not any(member.get("path") == path for member in _entries(item.get("members")))
        ):
            return
        if not self._hooks.keepers.replace(self._choices.get(group, ""), path):
            self._workspace.set_status(msg.DUP_ACTIONS_NOTHING(), error=msg.DUP_KEEP_BLOCKED())
            return
        if self._choices.get(group, "") != path:
            self._edited(group)
        if path:
            self._choices[group] = path
            self._unchecked.setdefault(group, set()).discard(path)
        else:
            self._choices.pop(group, None)
        self._plans.pop(group, None)
        self._show(group)
        self._detail_timer.start()

    def _edited(self, group: str) -> None:
        self._choice_revision += 1
        self._revisions[group] = self._choice_revision
        if group in self._asked:
            self._changed_since_preview.add(group)
        self._plans.pop(group, None)

    def _remember_changed(self, checked: bool) -> None:
        if group := self._workspace.selected_group_id():
            self._remember[group] = checked
            self._edited(group)
            self._show(group)
            self._detail_timer.start()

    def set_remove(self, path: str, remove: bool) -> None:
        group = self._workspace.selected_group_id()
        if group is None:
            return
        related = self._related(group)
        if not related:
            return
        item = related[0]
        members = _entries(item.get("members"))
        own = any(m.get("path") == path and m.get("own_copy_of") for m in members)
        if own:
            marked = self._own.setdefault(group, set())
            if (path in marked) == remove:
                return
            (marked.add if remove else marked.discard)(path)
            self._edited(group)
        else:
            if not item.get("removable") or not any(
                path in self._candidates(row) for row in related
            ):
                return
            for row in related:
                key = str(row["group_id"])
                paths = (
                    self._candidates(row)
                    if len(related) > 1
                    or row.get("album_rule") in {"whole_album", "album_vs_album"}
                    else (path,)
                )
                marked = self._unchecked.setdefault(key, set())
                (marked.difference_update if remove else marked.update)(paths)
                self._remember.setdefault(key, self._hooks.remember_exclusions())
                self._edited(key)
        self._show(group)
        self._detail_timer.start()

    # -- check the bytes -----------------------------------------------------------------------

    def show_waveforms(self) -> None:
        view = self._workspace.comparison.view
        if view is None or self._slots["waveform"].thread is not None:
            return
        group = view.group_id
        if self._waveform_group != group:
            self._clear_waveforms(group)
        paths = [Path(copy.path) for copy in view.copies if copy.waveform is None]
        paths = paths[:MAX_WAVEFORM_FILES]
        if not paths:
            return
        cancel = self._waveform_cancel = threading.Event()

        def work() -> object:
            return self._hooks.service_factory().duplicate_waveforms(
                paths=paths, is_cancelled=cancel.is_set
            )

        def done(result: object) -> None:
            if cancel.is_set():
                return
            self._waveforms.update(
                (
                    normalize_path(Path(str(entry["path"]))),
                    tuple(float(value) for value in entry["peaks"]),
                )
                for entry in _entries(_mapping(result).get("copies"))
            )
            self._show(group)
            self._workspace.comparison.cards_scroll.verticalScrollBar().setValue(0)
            self._workspace.set_status(msg.DUP_ACTIONS_WAVE())

        def failed(message: str) -> None:
            if not cancel.is_set():
                self._workspace.set_status(msg.DUP_ACTIONS_WAVE_FAILED(), error=message)

        if self._run("waveform", work, done, failed):
            self._workspace.set_status(msg.DUP_ACTIONS_MEASURING())

    def analyse_current_group(self) -> None:
        view = self._workspace.comparison.view
        if view is None:
            return
        paths = [Path(path) for path in view.paths]

        def work() -> object:
            return self._hooks.service_factory().analyze_audio_quality(paths, decode=True)

        def done(result: object) -> None:
            self._workspace.comparison.analyse_button.setEnabled(True)
            self._workspace.set_status(msg.DUP_ACTIONS_ANALYSED())
            self.refresh_after_scan()

        def failed(message: str) -> None:
            self._workspace.comparison.analyse_button.setEnabled(True)
            self._workspace.set_status(msg.DUP_ACTIONS_FAILED(), error=message)

        if self._run("analysis", work, done, failed):
            self._workspace.comparison.analyse_button.setEnabled(False)
            self._workspace.set_status(msg.DUP_ACTIONS_ANALYSING())

    def check_bytes(self) -> None:
        if self._slots["bytes"].thread is not None:
            self._workspace.set_status(msg.DUP_CARD_WAIT_BYTES())
            return
        if self._slots["write"].thread is not None or self.pattern_job.active:
            self._workspace.set_status(msg.DUP_CARD_WAIT_WRITE())
            return
        group = self._workspace.selected_group_id()
        item = self.item(group) if group else None
        if group is None or item is None:
            self._workspace.set_status(msg.DUP_CARD_PICK())
            return
        paths = tuple(Path(str(member.get("path"))) for member in _entries(item.get("members")))
        if len(paths) < 2:
            self._workspace.set_status(msg.DUP_CARD_PICK())
            return
        comparison = self._workspace.comparison
        epoch = self._byte_compare_epoch

        def work() -> tuple[Mapping[str, Any], _FileRevisions | None, bool]:
            before = _file_revisions(paths)
            result = self._hooks.service_factory().verify_duplicates(paths=list(paths))
            changed = before is not None and _file_revisions(paths) != before
            return _mapping(result), before, changed

        def show(words: str, checked: _ByteCheck | None) -> None:
            if epoch != self._byte_compare_epoch:
                return
            self._byte_check_group = None
            if checked is not None:
                self._byte_results[group] = checked
                if checked.revisions is not None:
                    self._byte_recheck_timer.start(_BYTE_RECHECK_MS)
            comparison.set_byte_result(group, words)

        def done(result: object) -> None:
            document, before, changed = cast(
                tuple[Mapping[str, Any], _FileRevisions | None, bool], result
            )
            if changed:
                words = msg.DUP_ACTIONS_RETRY()
                show(words, _ByteCheck((), None, words))
                return
            words = byte_check_text(document, len(paths))
            show(words, _ByteCheck(paths, before, words) if before is not None else None)

        def failed(message: str) -> None:
            words = msg.DUP_ACTIONS_BYTES_FAILED(detail=message)
            show(words, _ByteCheck((), None, words))

        if self._run("bytes", work, done, failed):
            self._byte_check_group = group
            self._byte_results.pop(group, None)
            comparison.set_byte_result(group, msg.DUP_ACTIONS_BYTES())

    def _recheck_displayed_bytes(self) -> None:
        comparison = self._workspace.comparison
        group = self._workspace.selected_group_id()
        checked = self._byte_results.get(group) if group is not None else None
        if group is None or checked is None or checked.revisions is None:
            return
        if not self._workspace.isVisible() or self._slots["byte_recheck"].thread is not None:
            if not self._workspace.isVisible():
                comparison.set_byte_result(group, "")
            self._byte_recheck_timer.start(_BYTE_RECHECK_MS)
            return

        def refreshed(result: object) -> None:
            # The comparison could have restarted or a new byte check superseded this read.
            if self._byte_results.get(group) is not checked:
                return
            if result != checked.revisions:
                self._byte_results.pop(group)
                comparison.set_byte_result(group, "")
            elif self._workspace.selected_group_id() == group:
                comparison.set_byte_result(group, checked.text)
                self._byte_recheck_timer.start(_BYTE_RECHECK_MS)

        self._run(
            "byte_recheck",
            lambda: _file_revisions(checked.paths),
            refreshed,
            lambda _: refreshed(None),
        )

    # -- review a page ---------------------------------------------------------------------------

    def play_samples(self) -> None:
        paths = [Path(path) for item in self._items if (path := item.get("kept_path"))]
        if paths:
            self._hooks.play_samples(paths[:5])

    def start_step(self) -> None:
        if not self._items or self._slots["write"].thread is not None:
            return
        self._step_active = True
        self._step_done = False
        self._step_listen = 0
        self._workspace.show_step(True)
        self._update_step()

    def _leave_step(self) -> None:
        if self._step_active:
            self._step_active = False
            self._workspace.show_step(False)
            if self._step_exclusions_dirty:
                self._step_exclusions_dirty = False
                self.refresh()

    def _update_step(self) -> None:
        self._workspace.set_step_status(
            max(0, self._workspace.group_list.currentIndex().row()),
            len(self._items),
            len(self._step_choices),
            done=self._step_done,
        )

    def step_action(self, action: str) -> None:
        if not self._step_active or self._slots["write"].thread is not None:
            return
        if action == "k_key":
            # 0.8.59: K does what it does in Review: the previous group with the K key setting
            # on Previous proposal; with Keep as is nothing (Step through has no keep as is).
            if self._hooks.review_k_key() != "previous":
                return
            action = "previous"
        if action == "back":
            self._leave_step()
            if self._workspace.patterns.has_filters() or self._pattern is not None:
                self._read_saved_filters()
            return
        if action in {"previous", "next"}:
            row = self._workspace.group_list.currentIndex().row()
            self._show_step_row(row + (1 if action == "next" else -1))
            return
        if action == "undo":
            self._undo_step()
            return
        if action == "apply":
            self._apply_step()
            return
        view = self._workspace.comparison.view
        if view is None or not view.copies:
            return
        if action == "tick":
            self._workspace.comparison.toggle_current()
            return
        if action in {"play", "switch"}:
            if action == "switch":
                self._step_listen = (self._step_listen + 1) % len(view.copies)
                self._hooks.switch_copy(
                    Path(view.copies[self._step_listen].path), [Path(path) for path in view.paths]
                )
            else:
                self._hooks.play(Path(view.copies[self._step_listen].path))
            return
        if not self._step_done:
            if action == "exclude":
                self._remember_step_exclusion(view.group_id, view.paths)
            else:
                self._review_step(view.group_id, action)

    def _remember_step_exclusion(self, group: str, paths: Sequence[str]) -> None:
        if not self._hooks.remember_exclusions():
            self._review_step(group, "skip")
            self._workspace.set_status(msg.DUP_ACTIONS_SKIPPED())
            return
        if len(paths) < 2:
            return
        if refusal := self._write_refusal("remember this pair", ask=True):
            self._workspace.set_status(msg.DUP_ACTIONS_NOT_SAVED(), error=refusal)
            return
        current = paths[self._step_listen]
        choices = [path for path in paths if path != current]
        other = choices[0]
        if len(choices) > 1:
            other, accepted = QInputDialog.getItem(
                self._workspace,
                msg.DUP_PAGE_EXCLUDE(),
                msg.DUP_ACTIONS_WHICH(current=current),
                choices,
                editable=False,
            )
            if not accepted:
                return
        pair = [Path(current), Path(other)]

        def work() -> object:
            return self._hooks.service_factory().remember_duplicate_exclusion(paths=pair)

        def done(result: object) -> None:
            recorded = _mapping(result)
            mark = recorded.get("id") if recorded.get("created") else None
            self._step_exclusions_dirty |= isinstance(mark, str)
            if self._step_active and self._workspace.selected_group_id() == group:
                self._review_step(
                    group, "skip", exclusion_id=mark if isinstance(mark, str) else None
                )
            self._workspace.set_status(msg.DUP_ACTIONS_SAVED())

        def failed(message: str) -> None:
            self._workspace.set_status(msg.DUP_ACTIONS_NOT_SAVED(), error=message)

        if self._run("write", work, done, failed):
            self._workspace.set_status(msg.DUP_ACTIONS_SAVING())

    def _review_step(self, group: str, action: str, *, exclusion_id: str | None = None) -> None:
        position = self._workspace.group_list.currentIndex().row()
        item = self.item(group)
        view = self._workspace.comparison.view
        if view is None or item is None:
            return
        if action.isdigit():
            index = int(action) - 1
            if not 0 <= index < len(view.copies) or view.album_decided:
                return
        elif action not in {"keep", "skip"}:
            return
        collect = self._hooks.collect_steps()
        if not collect:
            self._step_choices.clear()
            self._step_history.clear()
        self._step_history.append(
            (
                group,
                self._step_choices.get(group),
                self._choices.get(group),
                group in self._skipped_groups,
                exclusion_id,
            )
        )
        if action == "skip" and exclusion_id is None:
            self._skipped_groups.add(group)
        else:
            self._skipped_groups.discard(group)
        self._workspace.patterns.set_skipped_count(len(self._skipped_groups))
        if action.isdigit():
            self.choose_keep(view.copies[int(action) - 1].path)
        elif action == "keep":
            self.choose_keep("")
        if action != "skip" and item.get("removable") and (plan := self._plan_for(group)):
            self._step_choices[group] = plan
        else:
            self._step_choices.pop(group, None)
        if not self._show_step_row(position + 1):
            self._step_done = True
            self._step_listen = 0
            self._update_step()
        if not collect and self._step_choices:
            self._apply_step()

    def _show_step_row(self, row: int) -> bool:
        index = self._workspace.group_sort.index(row, 0)
        if not index.isValid():
            return False
        self._workspace.group_list.setCurrentIndex(index)
        self._step_done = False
        self._step_listen = 0
        self._update_step()
        return True

    def _undo_step(self) -> None:
        if not self._step_history:
            return
        exclusion_id = self._step_history[-1][-1]
        if exclusion_id is None:
            self._restore_step()
            return
        if refusal := self._write_refusal("forget the remembered pair", ask=True):
            self._workspace.set_status(msg.DUP_ACTIONS_NOT_FORGOTTEN(), error=refusal)
            return

        def work() -> object:
            return self._hooks.service_factory().forget_duplicate_exclusion(
                exclusion_id=exclusion_id
            )

        def done(_result: object) -> None:
            self._restore_step()
            self._workspace.set_status(msg.DUP_ACTIONS_FORGOTTEN())

        self._run(
            "write",
            work,
            done,
            lambda message: self._workspace.set_status(
                msg.DUP_ACTIONS_NOT_FORGOTTEN(), error=message
            ),
        )

    def _restore_step(self) -> None:
        group, old_plan, old_choice, was_skipped, _exclusion = self._step_history.pop()
        if was_skipped:
            self._skipped_groups.add(group)
        else:
            self._skipped_groups.discard(group)
        self._workspace.patterns.set_skipped_count(len(self._skipped_groups))
        if old_plan is None:
            self._step_choices.pop(group, None)
        else:
            self._step_choices[group] = old_plan
        if not self._hooks.keepers.replace(self._choices.get(group, ""), old_choice or ""):
            self._workspace.set_status(msg.DUP_ACTIONS_NOTHING(), error=msg.DUP_KEEP_BLOCKED())
            return
        if self._choices.get(group) != old_choice:
            self._edited(group)
        if old_choice is None:
            self._choices.pop(group, None)
        else:
            self._choices[group] = old_choice
        self._plans.pop(group, None)
        for row, item in enumerate(self._items):
            if item.get("group_id") == group:
                source = self._workspace.group_model.index(row, 0)
                self._workspace.group_list.setCurrentIndex(
                    self._workspace.group_sort.mapFromSource(source)
                )
                self._show(group)
                break
        self._step_listen = 0
        self._step_done = False
        self._update_step()

    def _steps_current(self, decisions: tuple[tuple[str, _Plan], ...]) -> bool:
        if (
            self._step_active
            and tuple(self._step_choices.items()) == decisions
            and all(self._plan_for(group) == plan for group, plan in decisions)
        ):
            return True
        self._workspace.set_status(msg.DUP_ACTIONS_PLAN_AGAIN())
        return False

    def _apply_step(self) -> None:
        if not self._step_choices:
            return
        if refusal := self._write_refusal(ask=True):
            self._workspace.set_status(msg.DUP_ACTIONS_NOTHING(), error=refusal)
            return
        decisions = tuple(self._step_choices.items())
        if not self._steps_current(decisions):
            return
        paths = list(dict.fromkeys(path for _group, plan in decisions for path in plan.paths))
        named = list(
            dict.fromkeys(key for _group, plan in decisions for key in plan.group_ids or ())
        )
        keep = {
            key: value for _group, plan in decisions for key, value in (plan.keep or {}).items()
        }
        if not self._hooks.ensure_removal_location([Path(path) for path in paths]):
            return

        self._preview_steps(decisions, paths, named, keep)

    def _preview_steps(
        self,
        decisions: tuple[tuple[str, _Plan], ...],
        paths: list[str],
        named: list[str],
        keep: Mapping[str, Path],
        choice: PlaylistRemovalChoice | None = None,
    ) -> None:
        options: dict[str, Any] = {"playlist_removal_choice": choice} if choice is not None else {}
        options |= _own_options(plan for _group, plan in decisions)

        def work() -> object:
            return self._hooks.service_factory().preview_duplicate_copies_removal(
                paths=[Path(path) for path in paths], group_ids=named, keep=keep or None, **options
            )

        def done(result: object) -> None:
            self._slots["write"].queued = lambda: self._confirm_steps(
                _mapping(result), decisions, paths, named, keep
            )

        self._run("write", work, done, self._write_failed)

    def _confirm_steps(
        self,
        preview: Mapping[str, Any],
        decisions: tuple[tuple[str, _Plan], ...],
        paths: list[str],
        named: list[str],
        keep: Mapping[str, Path],
    ) -> None:
        if not self._steps_current(decisions):
            return
        if preview.get("playlist_choice_required"):
            choice = choose_playlist_removal(
                self._workspace, preview.get("affected_playlist_paths", ())
            )
            if choice is not None:
                self._preview_steps(decisions, paths, named, keep, choice)
            return
        if refusal := preview.get("removal_refusal"):
            self._workspace.set_status(msg.DUP_ACTIONS_NOTHING(), error=str(refusal))
            return
        confirmation = preview.get("confirmation_id")
        if not confirmation or not preview.get("groups"):
            self._workspace.set_status(msg.DUP_ACTIONS_NOTHING(), error=msg.DUP_ACTIONS_GROUPS())
            return
        if refusal := removal_preview_refusal(preview):
            self._workspace.set_status(msg.DUP_ACTIONS_NOTHING(), error=refusal)
            return
        if self.protected_removal(preview):
            return
        if not _matches_ticks(preview, [plan for _, plan in decisions]):
            self._workspace.set_status(msg.DUP_ACTIONS_PLAN_AGAIN())
            return
        left = _files_left(paths, preview)
        if left is None:
            self._workspace.set_status(msg.DUP_ACTIONS_PLAN_AGAIN())
            return
        scope = msg.DUP_ACTIONS_DECISIONS(n=len(decisions))
        if not self._hooks.confirm(
            removal_confirmation(preview, scope=scope, show_kept=True, left=left)
        ):
            return
        # Checked again after the confirmation (a click too: it asks if writing moved away).
        if refusal := self._write_refusal(ask=True):
            self._workspace.set_status(msg.DUP_ACTIONS_NOTHING(), error=refusal)
            return
        if self.protected_removal(preview):
            return
        if not self._steps_current(decisions) or not _matches_ticks(
            preview, [plan for _, plan in decisions]
        ):
            return

        options = {
            **playlist_removal_arguments(preview),
            **_own_options(plan for _group, plan in decisions),
        }

        def work() -> object:
            service = self._hooks.service_factory()
            chosen = [plan for _, plan in decisions]
            going = _read_going(service, chosen)
            result = service.execute_duplicate_copies_removal(
                paths=[Path(path) for path in paths],
                group_ids=named,
                keep=keep or None,
                confirmation_id=str(confirmation),
                **options,
            )

            return self._with_survivors(service, result, chosen, going)

        self._run("write", work, self._pattern_removed, self._write_failed)

    # -- remove ----------------------------------------------------------------------------------

    def _copy_choices(self) -> _CopyChoices | None:
        try:
            saved = self._hooks.keepers.keys()
        except OSError:
            self._workspace.set_status(msg.DUP_ACTIONS_NOTHING(), error=msg.DUP_KEEP_BLOCKED())
            return None
        return _CopyChoices(
            self._choices.copy(),
            {g: frozenset(paths) for g, paths in self._unchecked.items() if paths},
            {g: frozenset(paths) for g, paths in self._own.items() if paths},
            frozenset(saved),
            self._choice_revision,
        )

    def _allow_pattern_resume(self, run: Mapping[str, Any]) -> bool:
        # Continue reuses the bound batches, including after reopening the window. Never
        # edit that authority to accommodate a choice made since confirmation.
        choices = self._copy_choices()
        if choices is None:
            return False
        if not choices.any():
            return True
        batches = _entries(_mapping(run.get("arguments")).get("batches"))
        protected = {copy_key(path) for path in choices.keep.values()}
        for paths in (*choices.unchecked.values(), *choices.own.values()):
            protected.update(copy_key(path) for path in paths)
        if not batches or any(
            not batch.get("paths")
            or any(
                copy_key(path) in protected or keeper_key(path) in choices.saved
                for path in batch["paths"]
            )
            for batch in batches
        ):
            self._workspace.set_status(DUP_CHOICES_RESUME())
            return False
        return True

    def remove_pattern(self, pilot: bool) -> None:
        pattern = self._pattern
        snapshot = self._comparison_id
        if (
            pattern is None
            or snapshot is None
            or self._workspace.patterns.has_filters()
            or self._slots["write"].thread is not None
            or self.pattern_job.active
            or self.pattern_job.can_continue
        ):
            return
        if refusal := self._write_refusal(ask=True):
            self._workspace.set_status(msg.DUP_ACTIONS_NOTHING(), error=refusal)
            return

        choices = self._copy_choices()
        if choices is None:
            return

        def work() -> object:
            edited_groups: list[tuple[str, tuple[str, ...]]] = []
            albums: set[str] = set()
            siblings: dict[str, list[tuple[str, tuple[str, ...]]]] = {}

            def exclude(row: Mapping[str, Any]) -> bool:
                edited = choices.excludes(row)
                cluster = row.get("album_cluster_id")
                if edited and cluster:
                    albums.add(cluster)
                if (edited or cluster) and row.get("removable") and row.get("pattern") == pattern:
                    title, _ = list_entry(row, artist_only=True)
                    entry = (title, tuple(str(m["path"]) for m in _entries(row["members"])))
                    if cluster:
                        siblings.setdefault(cluster, []).append(entry)
                    else:
                        edited_groups.append(entry)
                return edited

            result = self._hooks.service_factory().preview_duplicate_copies_batches(
                pattern=pattern,
                pilot=pilot,
                comparison_id=snapshot,
                progress=self._pattern_progress,
                is_cancelled=self._pattern_stop.is_set,
                exclude_group=exclude if choices.any() else None,
            )
            for cluster in albums:
                edited_groups.extend(siblings.get(cluster, []))
            return {
                **result,
                "_edited": tuple(title + "\n" + "\n".join(paths) for title, paths in edited_groups),
                "_held": {copy_key(p) for _, paths in edited_groups for p in paths},
                "_titles": [name for name, _ in edited_groups[:4]],
            }

        def done(result: object) -> None:
            self._slots["write"].queued = lambda: self._confirm_pattern(
                result, pattern, snapshot, choices
            )

        self._pattern_stop.clear()
        self.write_job.controls = JobControls(stop=True, stop_note=msg.DUP_ACTIONS_END())
        self.write_job.on_stop = self._pattern_stop.set
        self.write_job.begin(None)
        self._run("write", work, done, self._pattern_failed)
        self._workspace.set_status(msg.DUP_ACTIONS_PLANNING())

    def _pattern_progress(self, done: int, total: int, _message: str) -> None:
        with suppress(RuntimeError):
            self.pattern_progressed.emit(done, total)

    @Slot(int, int)
    def _show_pattern_progress(self, done: int, total: int) -> None:
        if not self._closed and self._slots["write"].thread is not None:
            track_progress(self.write_job, done, total)

    def _confirm_pattern(
        self, result: object, pattern: str, snapshot: str, choices: _CopyChoices
    ) -> None:
        def changed() -> bool:
            return (
                self._pattern != pattern
                or self._comparison_id != snapshot
                or self._workspace.patterns.has_filters()
                or self._copy_choices() != choices
            )

        self.write_job.controls = JobControls()
        self.write_job.on_stop = None
        if self._pattern_stop.is_set():
            self._workspace.set_status(msg.DUP_ACTIONS_PREVIEW_STOPPED())
            return
        if changed():
            self._workspace.set_status(msg.DUP_ACTIONS_CHANGED())
            return
        preview = _mapping(result)
        confirmation = preview.get("confirmation_id")
        skipped = int(preview.get("groups_set_aside") or 0)
        stay = DUP_CHOICES_STAY(n=skipped) if skipped else ""
        names = preview.get("_titles") or []
        if names:
            stay += " " + ", ".join(names) + ("…" if skipped > len(names) else "")
        held = set(preview.get("_held") or ())
        held.update(copy_key(p) for paths in choices.unchecked.values() for p in paths)
        show = self._file_list(preview.get("_edited") or (), edited=True)
        if not isinstance(confirmation, str) or not confirmation:
            if skipped and preview.get("pattern_groups") == 0:
                self._workspace.set_status(f"{msg.DUP_ACTIONS_NOTHING()} {stay}")
                if show:
                    self._hooks.announce(stay, "", view=show, view_label=ticks.DUP_TICK_SHOW())
                return
            message = str(preview.get("headline") or msg.DUP_ACTIONS_NO_GROUPS())
            self._workspace.set_status(msg.DUP_ACTIONS_NOTHING(), error=message)
            return
        details = pattern_confirmation_details(preview)
        listed = _entries(details.get("groups"))
        groups = int(preview.get("group_count") or 0)
        removed = sum(len(group.get("remove_paths") or ()) for group in listed)
        left = _pattern_files_left(preview)
        if (
            not removed
            or len(listed) != groups
            or removed != preview.get("files_removed")
            or any(copy_key(p) in held for row in listed for p in row.get("remove_paths", ()))
            or left is None
        ):
            self._workspace.set_status(msg.DUP_ACTIONS_NOTHING(), error=msg.DUP_ACTIONS_AGAIN())
            return
        if refusal := removal_preview_refusal(details):
            self._workspace.set_status(msg.DUP_ACTIONS_NOTHING(), error=refusal)
            return
        scope = (msg.DUP_ACTIONS_PILOT if preview.get("pattern_pilot") else msg.DUP_ACTIONS_SCOPE)(
            n=groups
        )
        if skipped:
            scope = f"{scope}. {stay}"
        if self.protected_removal(details):
            return
        spec = removal_confirmation(details, scope=scope, show_kept=True, left=left)
        if show:
            spec = replace(spec, revise_label=ticks.DUP_TICK_SHOW(), revise=show)
        batches = deepcopy(preview["batches"])
        if not self._hooks.confirm(spec):
            self._workspace.set_status(msg.DUP_ACTIONS_CANCELLED())
            return
        if changed():
            self._workspace.set_status(msg.DUP_ACTIONS_CHANGED())
            return
        if refusal := self._write_refusal(ask=True):
            self._workspace.set_status(msg.DUP_ACTIONS_NOTHING(), error=refusal)
            return

        if self.protected_removal(details):
            return
        if changed() or batches != preview["batches"]:
            self._workspace.set_status(msg.DUP_ACTIONS_CHANGED())
            return
        if self.pattern_job.start(batches, confirmation):
            self._show_busy()
            self._workspace.set_status(msg.DUP_ACTIONS_REMOVING())

    @Slot()
    def _pattern_run_changed(self) -> None:
        self._show_busy()
        run = self.pattern_job.run
        if self.pattern_job.can_continue:
            result = _mapping(run.get("result"))
            count = int(result.get("files_removed") or 0)
            headline = str(result.get("headline") or msg.DUP_ACTIONS_PAUSED(n=count))
            self._workspace.set_status(
                msg.DUP_ACTIONS_CONTINUE(headline=headline) + " " + file_counts_words(result)
            )
        elif self.pattern_job.active:
            progress = _mapping(run.get("progress"))
            self._workspace.set_status(str(progress.get("message") or msg.DUP_ACTIONS_REMOVING()))

    def _pattern_failed(self, message: str) -> None:
        self.write_job.controls = JobControls()
        self.write_job.on_stop = None
        self._write_failed(message)

    def _file_list(
        self, paths: Sequence[str], *, edited: bool = False
    ) -> Callable[[], None] | None:
        """Keep a long receipt on the notification even after the comparison changes."""
        if not paths or (not edited and len(paths) <= 5):
            return None

        def show() -> None:
            dialog = QDialog(self._workspace)
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.setWindowTitle(ticks.DUP_TICK_LIST() if edited else msg.CHANGE_FILE_LIST())
            column = QVBoxLayout(dialog)
            files = QPlainTextEdit(dialog)
            files.setObjectName("duplicateResultFiles")
            files.setAccessibleName(dialog.windowTitle())
            files.setReadOnly(True)
            files.setPlainText("\n".join(paths))
            column.addWidget(files)
            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
            buttons.rejected.connect(dialog.reject)
            column.addWidget(buttons)
            dialog.open()

        return show

    def _pattern_removed(self, result: object) -> None:
        self.write_job.controls = JobControls()
        self.write_job.on_stop = None
        outcome = _mapping(result)
        if outcome.get("remember_failed"):
            self._hooks.announce(ticks.DUP_TICK_FAILED(), msg.DUP_ACTIONS_HISTORY())
        count = int(outcome.get("files_removed") or 0)
        if not count:
            self._workspace.set_status(
                msg.DUP_ACTIONS_NOTHING(),
                error=str(
                    outcome.get("headline")
                    or file_counts_words(outcome)
                    or msg.DUP_ACTIONS_REVIEW()
                ),
            )
            return
        self._hooks.after_write()
        self.read_removals()
        run_id = str(outcome.get("batch_run_id") or outcome.get("run_id") or "")
        errors = int(outcome.get("files_failed") or 0)
        detail = msg.DUP_ACTIONS_FREED(size=megabytes(outcome.get("bytes_freed")))
        if proposals := int(outcome.get("proposals_removed") or 0):
            detail += " " + DUP_REVIEW_AFTER(n=proposals)
        if errors:
            detail += " " + msg.DUP_ACTIONS_STAYED(n=errors)
        detail += " " + msg.DUP_ACTIONS_HISTORY() + " " + file_counts_words(outcome)
        receipts = [
            item
            for batch in (_entries(outcome.get("batches")) or [outcome])
            for group in _entries(batch.get("groups"))
            for item in _entries(group.get("removed"))
            if item.get("path")
        ]
        paths = [str(item["path"]) for item in receipts]
        if not self._hooks.persistent_compare or errors:
            self._hooks.announce(
                msg.DUP_ACTIONS_REMOVED(n=count),
                file_result(detail, paths),
                view=self._file_list(paths),
                view_label=msg.CHANGE_FILE_LIST(),
                undo=None
                if self._hooks.persistent_compare
                else self._restore_action(run_id, receipts, count),
            )
        self.refresh_after_scan()

    def _keep_all(self, group: str) -> None:
        related = self._related(group)
        if not related or self._slots["write"].thread is not None:
            return
        revision = self._choice_revision
        choices = []
        for item in related:
            key = item["group_id"]
            paths = [Path(m["path"]) for m in _entries(item.get("members"))]
            unchecked = self._unchecked.get(key, set())
            if not unchecked or set(self._candidates(item)) != unchecked or self._own.get(key):
                return
            choices.append(paths)

        def advance(_result: object) -> None:
            if self._workspace.selected_group_id() != group or revision != self._choice_revision:
                return
            names = {row["group_id"] for row in related}
            view = self._workspace.group_list
            for offset in range(1, view.model().rowCount()):
                index = view.model().index(
                    (view.currentIndex().row() + offset) % view.model().rowCount(), 0
                )
                if index.data(GROUP_ID_ROLE) not in names:
                    view.setCurrentIndex(index)
                    break
            self._workspace.set_status(
                msg.DUP_ACTIONS_SAVED() if remember else ticks.DUP_KEPT_ALL()
            )

        remember = self._remember.get(group, False)
        if not remember:
            advance(None)
            return
        if refusal := self._write_refusal(ask=True):
            self._workspace.set_status(msg.DUP_ACTIONS_NOT_SAVED(), error=refusal)
            return
        if revision != self._choice_revision or group != self._workspace.selected_group_id():
            return

        def work() -> None:
            service = self._hooks.service_factory()
            for paths in choices:
                service.remember_duplicate_exclusion(paths=paths)

        def failed(message: str) -> None:
            self._workspace.set_status(msg.DUP_ACTIONS_NOT_SAVED(), error=message)

        self.write_job.label = msg.DUP_ACTIONS_SAVING()
        if self._run("write", work, advance, failed):
            self._workspace.set_status(msg.DUP_ACTIONS_SAVING())

    def remove(self, *, allow_other_albums: bool = False) -> None:
        """Plan and check recovery space immediately before asking for removal."""

        group = self._workspace.selected_group_id()
        if group is None:
            return
        view = self._workspace.comparison.view
        if view and view.group_id == group and view.keep_all:
            self._keep_all(group)
            return
        refusal = self._write_refusal(ask=True)
        if refusal:
            self._workspace.set_status(msg.DUP_ACTIONS_NOTHING(), error=refusal)
            return
        plan = self._plan_for(group)
        if plan is None:
            return
        if allow_other_albums:
            item = self.item(group)
            if (
                item is None
                or item.get("pattern") != "different_albums"
                or not self._hooks.offer_album_override()
            ):
                return
            plan.allow_other_albums = True

        if not self._hooks.ensure_removal_location([Path(path) for path in plan.paths]):
            return

        # Choosing a recovery folder here may itself have saved new settings.
        plan.recovery_revision = self._recovery_revision
        self._preview_remove(group, plan)

    def _preview_remove(
        self, group: str, plan: _Plan, choice: PlaylistRemovalChoice | None = None
    ) -> None:
        options = {"playlist_removal_choice": choice} if choice is not None else {}

        def work() -> object:
            return self._hooks.service_factory().preview_duplicate_copies_removal(
                paths=[Path(path) for path in plan.paths],
                group_ids=None if plan.group_ids is None else list(plan.group_ids),
                keep=plan.keep,
                **({"allow_other_albums": True} if plan.allow_other_albums else {}),
                **_own_options([plan]),
                **options,
            )

        def done(result: object) -> None:
            if plan.recovery_revision != self._recovery_revision:
                self._workspace.set_status(msg.DUP_ACTIONS_RECOVERY())
                return
            if self._plan_for(group) != replace(plan, allow_other_albums=False):
                self._workspace.set_status(ticks.DUP_TICK_CHANGED())
                return
            plan.preview = _mapping(result)
            self._plans[group] = plan
            if self._workspace.selected_group_id() == group:
                self._show(group)
            # The confirmation follows once the planning job's slot is free for the removal.
            self._slots["write"].queued = lambda: self._confirm_and_execute(group, plan)

        def failed(message: str) -> None:
            self._workspace.set_status(msg.DUP_ACTIONS_NOTHING(), error=message)

        if self._run("write", work, done, failed):
            self.write_job.label = msg.DUP_ACTIONS_PLAN()
            self._workspace.set_status(msg.DUP_ACTIONS_PLAN())

    @Slot(int, int, str)
    def _show_removal_progress(self, done: int, total: int, stage: str) -> None:
        if self._closed:
            return
        track_progress(self.write_job, done, total)
        self._workspace.set_progress(done, total)
        label = (
            msg.DUP_PREP_PLEX()
            if stage == "Updating Plex."
            else msg.DUP_PREP_DONE()
            if done and done == total
            else msg.DUP_JOBS_REMOVE()
        )
        self._workspace.set_status(msg.DUP_PREP_PROGRESS(stage=label, line=self.write_job.line()))

    def protected_removal(self, preview: Mapping[str, Any]) -> bool:
        if not self._hooks.keepers.conflicts(preview):
            return False
        self._workspace.set_status(msg.DUP_ACTIONS_NOTHING(), error=msg.DUP_KEEP_BLOCKED())
        return True

    def _confirm_and_execute(self, group: str, plan: _Plan) -> None:
        current = self._plan_for(group)
        if (
            self._workspace.selected_group_id() != group
            or current is None
            or replace(current, allow_other_albums=plan.allow_other_albums) != plan
        ):
            self._workspace.set_status(msg.DUP_ACTIONS_PLAN_AGAIN())
            return
        preview = plan.preview
        if preview.get("playlist_choice_required"):
            choice = choose_playlist_removal(
                self._workspace, preview.get("affected_playlist_paths", ())
            )
            if choice is not None:
                self._preview_remove(group, plan, choice)
            return
        if refusal := preview.get("removal_refusal"):
            self._workspace.set_status(msg.DUP_ACTIONS_NOTHING(), error=str(refusal))
            return
        if not preview.get("confirmation_id") or not preview.get("groups"):
            refused = _entries(preview.get("refused"))
            reasons = "; ".join(
                display_reasons.get(str(entry.get("code")), str(entry.get("code")))
                for item in refused
                for entry in _entries(item.get("refused"))
            )
            self._workspace.set_status(
                msg.DUP_ACTIONS_NOTHING(),
                error=msg.DUP_ACTIONS_REASONS(reasons=reasons)
                if reasons
                else msg.DUP_ACTIONS_REFUSED(),
            )
            return
        if reason := removal_preview_refusal(preview):
            self._workspace.set_status(msg.DUP_ACTIONS_NOTHING(), error=reason)
            return
        if self.protected_removal(preview):
            return
        if not _matches_ticks(preview, [plan]):
            self._workspace.set_status(msg.DUP_ACTIONS_PLAN_AGAIN())
            return
        self._asked.add(group)
        self._changed_since_preview.discard(group)
        confirmation_spec = removal_confirmation(
            preview,
            scope=msg.DUP_ACTIONS_ALBUMS() if plan.allow_other_albums else "",
            show_kept=True,
        )
        confirmation_spec = replace(
            confirmation_spec,
            revise_label=ticks.DUP_TICK_CHANGE(),
            revise=self._workspace.comparison.copy_table.setFocus,
        )
        if not self._hooks.confirm(confirmation_spec):
            self._workspace.set_status(msg.DUP_ACTIONS_NO_CHANGES())
            return
        current = self._plan_for(group)
        if (
            self._workspace.selected_group_id() != group
            or current is None
            or replace(current, allow_other_albums=plan.allow_other_albums) != plan
        ):
            self._workspace.set_status(msg.DUP_ACTIONS_PLAN_AGAIN())
            return
        refusal = self._write_refusal(ask=True)
        if refusal:
            self._workspace.set_status(msg.DUP_ACTIONS_NOTHING(), error=refusal)
            return
        if self.protected_removal(preview):
            return
        current = self._plan_for(group)
        if (
            self._workspace.selected_group_id() != group
            or current is None
            or replace(current, allow_other_albums=plan.allow_other_albums) != plan
            or not _matches_ticks(preview, [plan])
        ):
            self._workspace.set_status(ticks.DUP_TICK_CHANGED())
            return
        confirmation = str(preview["confirmation_id"])
        options = playlist_removal_arguments(preview)
        total = int(preview.get("files_removed") or 0)
        self.write_job.begin(total or None)
        self._show_removal_progress(0, total, "")

        def work() -> object:
            service = self._hooks.service_factory()
            going = _read_going(service, [plan])
            result = service.execute_duplicate_copies_removal(
                progress=self.removal_progressed.emit,
                paths=[Path(path) for path in plan.paths],
                confirmation_id=confirmation,
                group_ids=None if plan.group_ids is None else list(plan.group_ids),
                keep=plan.keep,
                **({"allow_other_albums": True} if plan.allow_other_albums else {}),
                **_own_options([plan]),
                **options,
            )

            return self._with_survivors(service, result, [plan], going)

        if not self._run(
            "write", work, lambda result: self._removed(group, result), self._write_failed
        ):
            self._workspace.set_status(msg.DUP_ACTIONS_WAIT())

    @staticmethod
    def _with_survivors(
        service: Any, result: Mapping[str, Any], plans: Sequence[_Plan], going: Sequence[Any]
    ) -> Mapping[str, Any]:
        try:
            _save_survivors(service, result, plans, going)
        except Exception:
            # Saving is separate from the already journalled removal. Keep its Undo.
            return {**result, "remember_failed": True}
        return result

    def _removed(self, group: str, result: object) -> None:
        document = _mapping(result)
        removed = int(document.get("files_removed") or 0)
        failed = int(document.get("files_failed") or 0)
        companion_completed = _entries(document.get("companion_completed"))
        companion_failed = _entries(document.get("companion_failed"))
        companion_summary = (
            " · " + msg.DUP_ACTIONS_COMPANIONS(n=len(companion_completed))
            if companion_completed
            else ""
        )
        run_id = str(_mapping(document.get("undo")).get("run_id") or document.get("run_id") or "")
        if proposals := int(document.get("proposals_removed") or 0):
            companion_summary += " " + DUP_REVIEW_AFTER(n=proposals)
        gone = {
            str(outcome.get("group_id"))
            for outcome in _entries(document.get("groups"))
            if outcome.get("status") == "removed"
        }
        receipts = [
            entry
            for outcome in _entries(document.get("groups"))
            for entry in _entries(outcome.get("removed"))
        ]
        removed_paths = [str(entry.get("path")) for entry in receipts]
        if gone or removed_paths:
            item = self.item(group)
            names = {group}
            if item is not None and item.get("album_cluster_id"):
                names |= {
                    str(other.get("group_id"))
                    for other in self._items
                    if other.get("album_cluster_id") == item.get("album_cluster_id")
                }
            self._items = [entry for entry in self._items if entry.get("group_id") not in names]
            for name in names:
                self._choices.pop(name, None)
                self._unchecked.pop(name, None)
                self._remember.pop(name, None)
                self._asked.discard(name)
                self._changed_since_preview.discard(name)
                self._revisions.pop(name, None)
                self._own.pop(name, None)
                self._plans.pop(name, None)
            self._workspace.set_groups(
                self._items, more=self._page_offset is None and self._next_offset is not None
            )
            if not self._hooks.persistent_compare:
                self.groups_counted.emit(len(self._items))
        self._hooks.after_write()
        if removed and self._hooks.persistent_compare:
            # The visible rows may be only one page, or filtered. The new comparison publishes
            # the full pattern counts to All waiting, the tab and the navigation badge together.
            self.refresh_after_copies_changed()
        if document.get("remember_failed"):
            self._workspace.set_status(ticks.DUP_TICK_FAILED())
            self._hooks.announce(ticks.DUP_TICK_FAILED(), msg.DUP_ACTIONS_HISTORY())
        elif companion_failed:
            self._workspace.set_status(
                msg.DUP_ACTIONS_COPIES(n=removed, companions=companion_summary),
                error=msg.DUP_ACTIONS_COMPANIONS_FAILED(),
            )
        elif failed or document.get("status") not in {"completed", None}:
            self._workspace.set_status(
                msg.DUP_ACTIONS_COPIES(n=removed, companions=companion_summary),
                error=msg.DUP_ACTIONS_ERROR(n=failed, status=str(document.get("status"))),
            )
        else:
            self._workspace.set_status(
                msg.DUP_ACTIONS_SUMMARY(
                    n=removed,
                    size=megabytes(document.get("bytes_freed")),
                    companions=companion_summary,
                )
            )
        self._workspace.status_label.setToolTip(
            "\n".join(str(item.get("path")) for item in (*companion_completed, *companion_failed))
        )
        if removed and not self._hooks.persistent_compare:
            self.read_removals()
            self._hooks.announce(
                msg.DUP_ACTIONS_REMOVED(n=removed),
                file_result(_removal_detail(document), removed_paths),
                view=self._file_list(removed_paths),
                view_label=msg.CHANGE_FILE_LIST(),
                undo=self._restore_action(run_id, receipts, removed),
            )

    def _write_failed(self, message: str) -> None:
        self.read_removals()
        self._workspace.set_status(
            msg.DUP_ACTIONS_STOPPED(), error=msg.DUP_ACTIONS_STOP_REASON(detail=message)
        )
        self._hooks.after_write()

    # -- undo ------------------------------------------------------------------------------------

    def _restore_action(
        self, run_id: str, receipts: Sequence[Mapping[str, Any]], count: int
    ) -> Callable[[], None] | None:
        """Only a complete list of managed receipts can take the same route as Activity."""
        if not run_id:
            return None
        restore = self._hooks.restore_copies
        operations = {
            str(item["operation_id"]): str(item["path"])
            for item in receipts
            if item.get("operation_id")
            and item.get("path")
            and item.get("destination") == "managed_recovery"
        }
        if restore and operations and len(operations) == len(receipts) == count:
            return lambda: restore(operations)
        paths = [str(item["path"]) for item in receipts if item.get("path")]
        return lambda: self.restore(run_id, paths)

    def restore(self, run_id: str, paths: Sequence[str] = ()) -> None:
        """The removal's Undo: restore the run's copies after one confirmation."""

        refusal = self._write_refusal("restore the copies", ask=True)
        if refusal:
            self._workspace.set_status(msg.DUP_RESTORE_NONE(), error=refusal)
            return
        count = len(paths)
        title = msg.DUP_RESTORE_TITLE(n=count) if count else msg.DUP_RESTORE_ALL()
        spec = WriteConfirmationSpec(
            title=title,
            summary=msg.DUP_RESTORE_SUMMARY(trash=trash_label()),
            rows=tuple(
                ChangeRow(
                    PureWindowsPath(path).name,
                    msg.DUP_RESTORE_LOCATION(),
                    msg.DUP_RESTORE_FROM(trash=trash_label()),
                    path_end(PureWindowsPath(path).parent),
                    tooltip=path,
                )
                for path in paths
            ),
            steps=(
                msg.DUP_RESTORE_CHECK(),
                msg.DUP_RESTORE_COPY(),
                msg.DUP_RESTORE_UNDO(),
                *((msg.DUP_RESTORE_PLEX_STEP(),) if self._hooks.plex_in_use() else ()),
                msg.DUP_RESTORE_RECORD(),
            ),
            unchanged=(msg.DUP_RESTORE_OTHER(),),
            confirm_label=title,
        ).for_files(paths, undo=True)
        if not self._hooks.confirm(spec):
            return

        def done(result: object) -> None:
            document = _mapping(result)
            restored = int(document.get("restored_count") or 0)
            recycle = len(document.get("recycle_bin") or [])
            self._hooks.after_write()
            if restored:
                self.refresh_after_copies_changed()
            notes = []
            back = [
                str(item["path"]) for item in _entries(document.get("restored")) if item.get("path")
            ]
            if restored:
                notes.append(file_result(msg.DUP_RESTORE_DONE(), back))
            if recycle:
                notes.append(msg.DUP_RESTORE_RECYCLE(n=recycle, trash=trash_label()))
            if document.get("failed"):
                notes.append(msg.DUP_RESTORE_FAILED())
            notes.append(playlists_left_words(_entries(document.get("restored"))))
            if kept_copies_keep_values(document):
                notes.append(msg.LOOK_ALIKES_CARRY_STAYS())
            notes.append(file_counts_words(document))
            notes.append(restored_songs_words(document))
            self._hooks.announce(
                msg.DUP_RESTORE_RESTORED(n=restored),
                " ".join(filter(None, notes)),
                view=self._file_list(back),
                view_label=msg.CHANGE_FILE_LIST(),
            )

        self._run(
            "write",
            lambda: self._hooks.service_factory().restore_duplicate_copies(run_id),
            done,
            self._write_failed,
        )


def _kept_paths(group: Mapping[str, Any]) -> Sequence[str]:
    paths = group.get("kept_paths")
    if isinstance(paths, list):
        return paths
    kept = group.get("kept_path")
    return (kept,) if isinstance(kept, str) else ()


def _listed_paths(preview: Mapping[str, Any]) -> set[str]:
    return {
        path
        for group in _entries(preview.get("groups"))
        for path in (*_kept_paths(group), *group.get("remove_paths", ()))
    }


def _files_left(paths: Iterable[str], preview: Mapping[str, Any]) -> int | None:
    """How many named files the question must say stay as they are: they changed since the
    comparison, so their group is not in it. A group that BeatNeat refuses has its reason there
    already. ``None`` when the question lists a file that nobody named."""
    named, shown = set(paths), _listed_paths(preview)
    if not shown or not shown <= named:
        return None
    refused: set[str] = set()
    for group in _entries(preview.get("refused")):
        refused.update(group.get("paths") or ())
        refused.update(str(member.get("path")) for member in _entries(group.get("members")))
    return len(named - shown - refused)


def _pattern_files_left(preview: Mapping[str, Any]) -> int | None:
    """``_files_left`` of every confirmed batch together (a held file goes with another batch)."""
    batches = _entries(preview.get("batches"))
    parts = _entries(preview.get("pattern_details"))
    if not batches or len(batches) != len(parts):
        return None
    left = 0
    for batch, part in zip(batches, parts, strict=True):
        held = set(batch.get("held_paths") or ())
        count = _files_left([path for path in batch.get("paths", ()) if path not in held], part)
        if count is None:
            return None
        left += count
    return left


def pattern_confirmation_details(preview: Mapping[str, Any]) -> dict[str, Any]:
    parts = _entries(preview.get("pattern_details"))
    lists = (
        "groups",
        "companions",
        "carries",
        "user_data_carries",
        "carries_held_compilation",
        "refused",
    )
    result: dict[str, Any] = {
        name: [entry for part in parts for entry in _entries(part.get(name))] for name in lists
    }
    result.update(
        files_removed=preview.get("files_removed"),
        bytes_freed=preview.get("bytes_freed"),
        playlist_batch_problems=tuple(
            dict.fromkeys(
                str(item["message"])
                for item in _entries(preview.get("oversized"))
                if item.get("code") == "local_playlist_preview_required"
            )
        ),
        removal_destinations={
            path: destination
            for part in parts
            for path, destination in _mapping(part.get("removal_destinations")).items()
        },
        companion_refusal=next(
            (part["companion_refusal"] for part in parts if part.get("companion_refusal")),
            None,
        ),
    )
    forecast = _mapping(preview.get("recovery_forecast"))
    if forecast:
        result["recovery_capacity"] = {
            "allowed": forecast.get("status") in {"fits", "not_limited"},
            "message": forecast.get("headline"),
            "low_disk_warning": forecast.get("low_disk_warning"),
        }
    return result


def rating_tag_words(frames: Sequence[Mapping[str, Any]]) -> str:
    """0.9.10: what the kept file's rating and play-count tags will say, in words: before, the
    question showed the tag's technical name."""

    said: dict[str, None] = {}
    for frame in frames:
        rating = normalized_rating(str(frame.get("identity") or ""), frame.get("rating"))
        if rating is not None:
            said[stars(rating * 10)] = None
        if frame.get("play_count"):
            said[plays(frame["play_count"])] = None
    return ", ".join(said)


def _carry_rows(preview: Mapping[str, Any]) -> tuple[list[ChangeRow], bool]:
    """The confirmation's rows for what the kept copies receive."""

    rows: list[ChangeRow] = []
    has_plex = False
    for carry in _entries(preview.get("user_data_carries")):
        target = str(carry.get("target_path") or "")
        name = PureWindowsPath(target).name
        plex = _mapping(carry.get("plex"))
        before = _mapping(carry.get("plex_target"))
        rating = _mapping(plex.get("rating"))
        if rating:
            has_plex = True
            rows.append(
                ChangeRow(
                    name,
                    msg.DUP_CONFIRM_RATING(),
                    stars(rating.get("before")),
                    stars(rating.get("after")),
                    tooltip=msg.DUP_CONFIRM_RATING_TIP(
                        target=target,
                        before=stars(rating.get("before")),
                        after=stars(rating.get("after")),
                    ),
                )
            )
        added = int(plex.get("plays_to_add") or 0)
        if added:
            has_plex = True
            now = int(before.get("view_count") or 0)
            rows.append(
                ChangeRow(
                    name,
                    msg.DUP_CONFIRM_PLAYS(),
                    plays(now),
                    plays(now + added),
                    tooltip=msg.DUP_CONFIRM_PLAYS_TIP(
                        target=target,
                        before=display_number(now) if viewing_draft() else str(now),
                        after=display_number(now + added) if viewing_draft() else str(now + added),
                    ),
                )
            )
        for kind, values in _mapping(plex.get("tags_to_add")).items():
            if values:
                has_plex = True
                label = {
                    "collection": msg.DUP_CONFIRM_COLLECTION,
                    "label": msg.DUP_CONFIRM_LABEL,
                    "mood": msg.DUP_CONFIRM_MOOD,
                    "genre": msg.DUP_CONFIRM_GENRE,
                }.get(kind)
                field = label() if label else f"Plex {kind}s"
                added_tags = ", ".join(str(value) for value in values)
                rows.append(
                    ChangeRow(
                        name,
                        field,
                        None,
                        added_tags,
                        tooltip=msg.DUP_CONFIRM_ADDS(target=target, field=field, values=added_tags),
                    )
                )
        frames = _mapping(_mapping(carry.get("file_frames")).get("plan"))
        if words := rating_tag_words(_entries(frames.get("frames"))):
            rows.append(ChangeRow(name, msg.LOOK_ALIKES_RATING_TAG(), None, words, tooltip=target))
    for carry in _entries(preview.get("carries")):
        target = str(carry.get("kept_path") or carry.get("path") or "")
        for change in _entries(carry.get("changes")):
            rows.append(
                ChangeRow(
                    PureWindowsPath(target).name,
                    str(change.get("field") or msg.DUP_CONFIRM_TAG()),
                    str(change.get("from") or "") or None,
                    str(change.get("to") or "") or None,
                    tooltip=target,
                )
            )
    return rows, has_plex


def follow_rows(preview: Mapping[str, Any]) -> tuple[list[ChangeRow], bool, bool]:
    """The question's rows for what goes along with the removed copies (Plex playlist places,
    files beside them, ratings, plays and tags), for Duplicates and Fingerprint look-alikes.
    Whether Plex gets a change, and whether a playlist is among them."""

    rows: list[ChangeRow] = []
    has_playlist = False
    for group in _entries(preview.get("groups")):
        replacements = _mapping(group.get("playlist_targets"))
        for path, playlists in _mapping(group.get("playlists")).items():
            if target := replacements.get(path):
                for name in playlists:
                    has_playlist = True
                    rows.append(
                        ChangeRow(
                            str(name),
                            msg.DUP_CONFIRM_PLAYLIST(),
                            PureWindowsPath(path).name,
                            PureWindowsPath(target).name,
                            tooltip=f"{path} \u2192 {target}",
                        )
                    )
    for companion in _entries(preview.get("companions")):
        path = str(companion["path"])
        goes_to = (
            msg.DUP_CONFIRM_BACKUP(trash=trash_label())
            if companion.get("destination") == "windows_recycle_bin"
            else msg.DUP_INFO_RECOVERY()
        )
        rows.append(
            ChangeRow(
                PureWindowsPath(path).name,
                msg.DUP_CONFIRM_COMPANION(),
                path_end(path),
                goes_to,
                tooltip=f"{path} \u2192 {goes_to}",
            )
        )
    carry_rows, has_plex = _carry_rows(preview)
    rows.extend(carry_rows)
    return rows, has_plex, has_playlist


def _short_location(path: str) -> str:
    file = PureWindowsPath(path)
    parts = file.parts[1:] if file.anchor else file.parts
    return " / ".join(parts[-3:])


def removal_confirmation(
    preview: Mapping[str, Any], *, scope: str = "", show_kept: bool = False, left: int = 0
) -> WriteConfirmationSpec:
    """The one confirmation of a duplicate removal (kind ``remove``), from its preview."""

    groups = _entries(preview.get("groups"))
    sample: list[tuple[str, str, str, str]] = []
    stays: list[str] = []
    removed = int(preview.get("files_removed") or 0)
    title = removal_title(removed)
    destinations = _mapping(preview.get("removal_destinations"))
    companions = _entries(preview.get("companions"))
    rows: list[ChangeRow] = []
    for group in groups:
        members = (
            {str(m.get("path")): m for m in _entries(group.get("members"))}
            if len(sample) < 6
            else {}
        )
        if len(groups) == 1:
            stays.extend(str(p) for p in _kept_paths(group))
        if show_kept:
            for path in _kept_paths(group):
                rows.append(
                    ChangeRow(
                        PureWindowsPath(str(path)).name,
                        msg.DUP_RESTORE_LOCATION(),
                        path_end(PureWindowsPath(str(path)).parent),
                        msg.DUP_PAST_KEEP(),
                        tooltip=str(path),
                    )
                )
        for path in group.get("remove_paths") or []:
            if len(sample) < 6:
                member = members.get(str(path), {})
                size = member.get("size_bytes")
                sample.append(
                    (
                        str(path),
                        _short_location(str(path)),
                        " ".join(quality_text(member).split(" · ")[:2])
                        if member
                        else msg.DUP_PROOF_UNMEASURED(),
                        removal_size(size)
                        if type(size) is int and size >= 0
                        else msg.DUP_PROOF_UNMEASURED(),
                    )
                )
            rows.append(
                ChangeRow(
                    PureWindowsPath(str(path)).name,
                    msg.DUP_RESTORE_LOCATION(),
                    path_end(PureWindowsPath(str(path)).parent),
                    removal_destination(str(destinations[path]))
                    if destinations.get(path) in REMOVAL_DESTINATION_LABELS
                    else msg.DUP_CONFIRM_UNAVAILABLE(),
                    tooltip=str(path),
                )
            )
    along, has_plex, has_playlist = follow_rows(preview)
    rows.extend(along)
    problems: list[str] = list(preview.get("playlist_batch_problems") or ())
    if left:
        problems.append(DUP_CHOICES_LEFT(n=left))
    for item in _entries(preview.get("refused")):
        codes = [str(entry.get("code")) for entry in _entries(item.get("refused"))]
        words = "; ".join(display_reasons.get(code, code) for code in dict.fromkeys(codes))
        problems.append(msg.DUP_CONFIRM_ALL(words=words))
    for held in _entries(preview.get("carries_held_compilation")):
        name = PureWindowsPath(str(held.get("source_path") or "")).name
        problems.append(msg.DUP_CONFIRM_HELD(name=name))
    capacity = _mapping(preview.get("recovery_capacity"))
    capacity_message = str(capacity.get("message") or "")
    if notice := preview.get("recovery_notice"):
        problems.append(str(notice))
    if capacity.get("low_disk_warning") and capacity_message:
        problems.append(capacity_message)

    total = combined_size([preview.get("bytes_freed")])
    amount = (
        removal_size(total, include_rounded=True)
        if total is not None
        else msg.DUP_PROOF_UNMEASURED()
    )
    summary = msg.DUP_CONFIRM_SUMMARY(
        size=amount,
        destinations=removal_destination_summary(preview)
        or msg.ANALYTICS_CHART_COUNTS_COPIES(n=removed),
    )
    if proposals := int(preview.get("proposals_removed") or 0):
        summary += " " + DUP_REVIEW_BEFORE(n=proposals)
    if any(group.get("kept_by") == "you" for group in groups):
        summary += " " + msg.DUP_CONFIRM_CHOSEN()
    if capacity.get("allowed") is True:
        summary += " " + msg.DUP_CONFIRM_CHECKED()
        if capacity_message and not capacity.get("low_disk_warning"):
            summary += f" {capacity_message}"
    audio_destinations = set(destinations.values())
    all_destinations = audio_destinations | {
        companion.get("destination") for companion in companions
    }
    locations = [
        trash_label() if code == "windows_recycle_bin" else inline_field(removal_destination(code))
        for code in REMOVAL_DESTINATION_LABELS
        if code in all_destinations
    ]
    steps = [
        msg.DUP_CONFIRM_CHECK(),
        msg.DUP_CONFIRM_WRITE(),
        *([msg.DUP_CONFIRM_PLEX()] if has_playlist or has_plex else []),
        # 0.8.64: "JRiver history will be carried to the kept copy." (it goes from JRiver's
        # waiting changes after the removal).
        *(str(note) for note in preview.get("media_server_notes") or ()),
    ]
    if "managed_recovery" in audio_destinations:
        steps.append(msg.DUP_CONFIRM_RECOVERY())
    if "windows_recycle_bin" in audio_destinations:
        steps.append(msg.DUP_CONFIRM_MOVE(trash=trash_label()))
    if companions:
        steps.append(msg.DUP_CONFIRM_COMPANIONS())
    steps.append(msg.DUP_CONFIRM_RECORD())
    undo = [msg.DUP_CONFIRM_UNDO()]
    if "managed_recovery" in audio_destinations or companions:
        undo[0] = msg.DUP_CONFIRM_UNDO_RECOVER()
    if "windows_recycle_bin" in audio_destinations:
        undo.append(msg.DUP_CONFIRM_UNDO_TRASH(trash=trash_label()))
    return WriteConfirmationSpec(
        title=title,
        removal_cards=RemovalCards(
            removed,
            len(groups),
            amount,
            tuple(sample),
            "\n".join(_short_location(p) for p in stays),
            "\n".join(
                f"{r.track} · {r.field} · {r.before or '—'} → {r.after or '—'}" for r in along[:6]
            )
            or " ".join(undo),
        ),
        eyebrow=(
            msg.DUP_CONFIRM_LOCATIONS(first=locations[0], second=locations[1])
            if len(locations) == 2
            else msg.DUP_CONFIRM_LOCATION(location=locations[0])
            if locations
            else msg.DUP_CONFIRM_FALLBACK()
        ),
        kind="remove",
        summary=summary,
        rows=(*rows, *playlist_removal_rows(preview)),
        scope=scope,
        can_undo=all_destinations == {"managed_recovery"} and not has_playlist,
        no_undo="windows_recycle_bin" in all_destinations or has_playlist,
        **playlist_removal_dialog_fields(preview, tuple(problems)),
        unchanged=(msg.DUP_CONFIRM_AUDIO(), msg.DUP_RESTORE_OTHER()),
        steps=tuple(steps),
        reversibility=" ".join(undo),
        confirm_label=title,
    ).for_files(path for group in groups for path in group.get("remove_paths") or ())


__all__ = [
    "AUDIT_PAGE",
    "DuplicatesController",
    "DuplicatesHooks",
    "removal_confirmation",
]
