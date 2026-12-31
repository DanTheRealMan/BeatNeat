"""Tools > Tags and names > Folder artwork: the adapter of its page.

An album folder often holds a larger cover than its tracks do, or an image that several albums
share. This tool shows every folder with its cover now and the best one found.

* **Check** lists the folders of the scope that hold an image file (one exact folder also without
  one) and reads the covers of their tracks, a few folders at a time. It only reads, and it can be
  paused; Continue goes on with the next folder.
* The person decides on each folder in the contact sheet (``ui/folder_art_sheet.py``) and its
  drawer (``ui/folder_art_panel.py``). A decision writes nothing.
* **Apply** plans the chosen folders with ``artwork.cover_only.preview``, asks once and writes
  them in runs, at most ``MAX_APPLY_TRACKS`` tracks at a time. **Undo** restores them.
* Two more changes ask by themselves: moving a shared image to recovery, and repairing the Plex
  posters of the albums that shared it.

After a write only the folders it changed are read again.
"""

from __future__ import annotations

import time
from collections import Counter, deque
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from hashlib import sha256
from pathlib import Path
from queue import SimpleQueue
from typing import TYPE_CHECKING, Any, ClassVar, Final
from uuid import uuid4

from mutagen import MutagenError

from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.application.cover_fact_reader import read_front_picture
from beatneat.application.folder_art import (
    UNREAD_FINDINGS,
    FolderArtAuditService,
    FolderArtJournal,
    FolderFinding,
    NoLibraryRootError,
    unread_folder,
)
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.library_boundaries import available_mutation_roots, away_library_roots
from beatneat.config import UserSettings
from beatneat.db.repositories import RootRepository
from beatneat.domain.representative_cover import KIND_LABELS, representative_kind_of
from beatneat.messages import Message
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.providers.local_artwork import embedded_artwork_url
from beatneat.ui import review_messages as words
from beatneat.ui.change_undo import image_move_question, images_back, images_question
from beatneat.ui.cover_only_dialog import cover_backup_note
from beatneat.ui.cover_only_run import (
    ONE_REQUEST_TRACKS,
    PlanEnded,
    album_refused,
    as_run,
    ended_early,
    finished_plan,
    no_answer,
    not_reached,
    plans_let_go,
    plex_changed,
    plex_words,
    refusal_words,
    wait_for_cover_run,
)
from beatneat.ui.folder_art_review import (
    FolderPicture,
    FolderReview,
    ReviewState,
    build_folder_review,
    changed_tracks,
)
from beatneat.ui.named_files import NAMED, all_listed, folder_is_gone, with_all
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import entries, mapping, plural
from beatneat.ui.tool_left_open import RULE, UNREACHABLE, UNREADABLE
from beatneat.ui.tool_run import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolAction,
    ToolFilter,
    ToolOption,
    ToolRow,
    ToolRunPage,
)
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.ui.folder_art_panel import FolderArtworkPanel
    from beatneat.ui.tool_header import Touch

QUARANTINE: Final = "quarantine"
REPAIR: Final = "plex_posters"
# One run writes at most this many tracks (``automation/cover_only_runs.py``).
MAX_APPLY_TRACKS: Final = 500
# Folders read at the same time. Most of it waits for the disk or the network share.
_READERS: Final = 4
_PROGRESS_SECONDS: Final = 0.1
# The chips above the cards, in their order: value, words, tip. Each folder stands in one.
LANES: Final[tuple[tuple[str, Message, Message], ...]] = (
    ("waiting", words.FOLDER_ART_WAITING, words.FOLDER_ART_CHIP_WAITING_TIP),
    ("clear", words.FOLDER_ART_CHIP_CLEAR, words.FOLDER_ART_CHIP_CLEAR_TIP),
    ("approved", words.FOLDER_ART_CHIP_CHOSEN, words.FOLDER_ART_CHIP_CHOSEN_TIP),
    ("kept", words.FOLDER_ART_CHIP_KEPT, words.FOLDER_ART_CHIP_KEPT_TIP),
    ("skipped", words.FOLDER_ART_CHIP_SKIPPED, words.FOLDER_ART_CHIP_SKIPPED_TIP),
    ("shared", words.FOLDER_ART_CHIP_SHARED, words.FOLDER_ART_CHIP_SHARED_TIP),
    ("current", words.TOOLS_BADGE_UP_TO_DATE, words.FOLDER_ART_CHIP_CURRENT_TIP),
    ("left_out", words.FOLDER_ART_CHIP_OUT, words.FOLDER_ART_CHIP_OUT_TIP),
)
# What a check found for the person to look at, with the shared images that can be moved. The other
# chips need nothing from them.
_TO_LOOK_AT: Final = frozenset({"waiting", "clear", "approved", "kept", "skipped"})
# Why a folder was not checked, in the page's words. A folder with too many tracks has no own ones.
_NO_ALBUM: Final = "no_single_album"
_UNREAD: Final[Mapping[FolderFinding, str]] = {
    "by_hand": RULE,
    "no_single_album": _NO_ALBUM,
    "unreadable": UNREADABLE,
    "unreachable": UNREACHABLE,
}
_PLEX_STATUS: Final = {
    "upload_embedded_cover": words.FOLDER_ART_UPLOAD,
    "refresh_album": words.FOLDER_ART_REFRESH,
    "uploaded_verified": words.FOLDER_ART_UPLOADED,
    "uploaded_unverified": words.FOLDER_ART_UNCONFIRMED,
    "refreshed_no_poster": words.FOLDER_ART_NO_POSTER,
    "refreshed_other_poster": words.FOLDER_ART_OTHER_POSTER,
    "refreshed_unverified": words.FOLDER_ART_PENDING,
    "still_folder_art": words.FOLDER_ART_STILL_SHARED,
    "already_correct": words.FOLDER_ART_CORRECT,
    "needs_cover": words.FOLDER_ART_NEEDED,
    "folder_art_still_in_folder": words.FOLDER_ART_RECOVER_FIRST,
    "inconsistent_embedded_covers": words.FOLDER_ART_INCONSISTENT,
    "poster_unreadable": words.FOLDER_ART_UNREADABLE,
    "failed": words.FOLDER_ART_FAILED,
}
# Why a folder's shared image can't be moved now ("unreadable" brings its own words).
_STAYS: Final = {
    "manual_lane": words.FOLDER_ART_BY_HAND,
    "single_album_folder": words.FOLDER_ART_STAYS_ONE_ALBUM,
    "no_album_tags": words.FOLDER_ART_STAYS_NO_ALBUM,
    "no_audio_tracks": words.FOLDER_ART_STAYS_NO_TRACKS,
    "no_folder_art": words.FOLDER_ART_STAYS_NO_IMAGE,
}


@dataclass(frozen=True, slots=True)
class FolderRow(ToolRow):
    """One folder, with the chip it stands in (read for every chip count)."""

    lane: str = ""


def review_row(review: FolderReview) -> FolderRow:
    """The folder's review as a result of the page. A cover that waits for a decision is never
    ticked by itself; a chosen one is what Apply writes."""

    lane, finding = review.lane, review.finding
    return FolderRow(
        key=str(review.folder),
        cells=(review.title,),
        why=review.reason,
        needs_choice=lane in {"waiting", "clear"},
        selectable=lane in {"waiting", "clear", "approved"} and review.can_approve,
        tooltip=str(review.folder),
        payload=review,
        unread=finding in UNREAD_FINDINGS,
        unsolved=finding == "not_repairable",
        lane=lane,
    )


def _review(row: ToolRow) -> FolderReview:
    if not isinstance(row.payload, FolderReview):
        raise ValueError(words.FOLDER_ART_CHECK_FIRST())
    return row.payload


def lane_of(row: ToolRow) -> str:
    if row.left_out:
        return "left_out"  # A write may have changed it: it waits for the next check.
    if isinstance(row, FolderRow):
        return row.lane
    return row.payload.lane if isinstance(row.payload, FolderReview) else ""


def _to_look_at(row: ToolRow) -> bool:
    if row.left_out or row.unread or row.unsolved:
        return False
    lane = lane_of(row)
    return lane in _TO_LOOK_AT or (lane == "shared" and _review(row).finding == "shared")


def _left_open(rows: Sequence[ToolRow], not_listed: int = 0) -> dict[str, Any]:
    """The folders without an answer and those that are not right and can't be put right here, for
    ``AuditOutcome``. ``not_listed``: folders the check did not get to."""

    unread = [_review(row).finding for row in rows if row.unread]
    return {
        "unread": len(unread) + not_listed,
        "unread_reasons": Counter(_UNREAD[finding] for finding in unread if finding in _UNREAD),
        "unsolved": sum(row.unsolved for row in rows),
    }


def _match(row: ToolRow, value: str) -> bool:
    # 0.9.8: Chosen lists the chosen folders only, not the ones kept as they are.
    return lane_of(row) == value


def _can_quarantine(row: ToolRow) -> bool:
    return not row.left_out and bool(_review(row).facts["eligible_for_quarantine"])


def _can_repair(row: ToolRow) -> bool:
    review = _review(row)
    return (
        not row.left_out
        and review.plex_enabled
        and review.mixed_albums
        and not review.facts["manual_lane"]
    )


@dataclass(frozen=True, slots=True)
class _FolderAction:
    folders: tuple[Path, ...]
    confirmation: str
    family: str
    paths: tuple[Path, ...] = ()


@dataclass(frozen=True, slots=True)
class _CoverPlan:
    source: Path
    confirmation: str
    track_count: int
    synchronize_plex: bool
    paths: tuple[Path, ...]
    backup_retained: bool
    # The folder's key (its staged decision is dropped once its cover is written).
    folder: str = ""
    review: FolderReview | None = None


@dataclass(frozen=True, slots=True)
class _CoverBatch:
    service: AutomationService
    plans: tuple[_CoverPlan, ...]
    synchronize_plex: bool
    left_out: Mapping[str, str] = field(default_factory=dict)
    ends: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class _Decision:
    """What the person decided on a folder, and what they saw then."""

    decision: ReviewState
    picture: str | None
    seen: tuple[str, ...]
    keeps_backup: bool


class _StoppedCheck(Exception):
    """The person paused or cancelled while the folders were listed."""


class FolderArtworkTool:
    """Scope the read, then hand all writes to the existing cover and quarantine operations."""

    key = "folder_art"
    name = "Folder artwork"
    description = words.FOLDER_ART_DESCRIPTION.text
    help_topic = "plex"
    page_style = "scope"
    subtitle = words.FOLDER_ART_SUBTITLE.text
    start_text = words.FOLDER_ART_START.text
    columns: tuple[str, ...] = (words.FOLDER_ART_FOLDER.text,)
    why_column = ""
    noun = "folder"
    takes_query = True
    resumable = True
    # A Continue lists every folder again (what was read is kept): the list may have changed.
    continue_replaces = True
    cancellable = True
    preview_cancellable = True
    preview_progress = True
    has_full_tool = False
    reason_words: ClassVar[Mapping[str, Message]] = {_NO_ALBUM: words.FOLDER_ART_OPEN_ALBUM}
    # The drawer shows them beside the covers they are written with (``folder_art_panel.py``).
    options = (
        ToolOption(
            "folder_original",
            words.FOLDER_ART_BOX_IMAGE.text,
            words.FOLDER_ART_BOX_IMAGE_TIP.text,
        ),
        ToolOption("plex", words.FOLDER_ART_BOX_PLEX.text, words.FOLDER_ART_BOX_PLEX_TIP.text),
    )
    filters = (
        ToolFilter(
            "folder",
            words.FOLDER_ART_LOOK_IN.text,
            placeholder=words.FOLDER_ART_LOOK_IN_HINT.text,
            tooltip=words.FOLDER_ART_LOOK_IN_TIP.text,
            browse="folder",
        ),
        ToolFilter(
            "recursive",
            words.FOLDER_ART_SCOPE.text,
            kind="choice",
            choices=((words.FOLDER_ART_RECURSIVE.text, True), (words.FOLDER_ART_ONE.text, False)),
        ),
        ToolFilter(
            "state",
            words.FOLDER_ART_SHOW.text,
            kind="chips",
            choices=with_all([(name.text, value) for value, name, _tip in LANES]),
            notes=("", *(tip.text for _value, _name, tip in LANES)),
            match=_match,
            named=NAMED,
        ),
    )
    actions = (
        ToolAction(
            QUARANTINE,
            words.FOLDER_ART_RECOVER_ONE.text,
            words.FOLDER_ART_RECOVER_ONE_TIP.text,
            needs_row=True,
            applies=_can_quarantine,
            progress_text=words.FOLDER_ART_PLANNING.text,
            writes="remove",
        ),
        ToolAction(
            "quarantine_listed",
            words.FOLDER_ART_RECOVER_MANY.text,
            words.FOLDER_ART_RECOVER_MANY_TIP.text,
            applies=_can_quarantine,
            progress_text=words.FOLDER_ART_PLANNING.text,
            writes="remove",
            on_listed=True,
        ),
        ToolAction(
            REPAIR,
            words.FOLDER_ART_REPAIR.text,
            words.FOLDER_ART_REPAIR_TIP.text,
            needs_row=True,
            applies=_can_repair,
            progress_text=words.FOLDER_ART_PLANNING.text,
            writes="change",
        ),
        ToolAction(
            "plex_posters_listed",
            words.FOLDER_ART_REPAIR_MANY.text,
            words.FOLDER_ART_REPAIR_MANY_TIP.text,
            applies=_can_repair,
            progress_text=words.FOLDER_ART_PLANNING.text,
            writes="change",
            on_listed=True,
        ),
    )

    def __init__(
        self,
        write_blocker: Callable[[Sequence[Path]], str | None] | None = None,
        *,
        ensure_removal_location: Callable[[Sequence[Path]], bool] | None = None,
    ) -> None:
        self.write_blocker = write_blocker
        self._ensure_removal_location = ensure_removal_location
        self._undo_targets: tuple[Path, ...] = ()
        self._cover_undo: dict[str, tuple[Path, ...]] = {}
        self._cover_count = 0
        # The song each receipt can put back, for a refused Undo.
        self._undo_songs: dict[str, Path] = {}
        # The page's own Cancel names itself in the result; one from Activity does not.
        self._cancel_asked = False
        self._plex_written = False
        self._pending_run: tuple[_CoverBatch, str] | None = None
        self._run_plans: tuple[_CoverPlan, ...] = ()
        self._completed_parts: list[Mapping[str, Any]] = []
        self._part_start = self._part_end = 0
        self._selection_id = ""
        self._apply_requests: SimpleQueue[str] = SimpleQueue()
        self._last_scope: tuple[str, bool, tuple[str, ...]] | None = None
        self._audit_document: dict[str, Any] | None = None
        # The folders whose covers the last check compared.
        self._compared = 0
        # 0.9.9: what the last check read, so that a write or an Undo reads only the folders it
        # changed (``_stale``) and keeps every other one with its decision.
        self._reviews: dict[str, FolderReview] = {}
        self._stale: set[str] = set()
        # 0.9.8: the decisions made on each folder (and the picture chosen), so that opening the
        # tool again, or a new check, keeps them (they lived only in the listed rows).
        self._staged: dict[str, _Decision] = {}
        # The covers under the preferred size that the person accepted, by folder.
        self._small: dict[str, str] = {}
        self._undo_folders: dict[str, str] = {}
        # The full-size image follows Settings. Only the person can opt into a Plex poster.
        self._extras: dict[str, bool] = {}
        # Whether Settings keep the old covers for Undo, as the last check found it.
        self._keeps_backups = True
        # Whether Plex is set up, and whether a write updates the posters there (its box).
        self._plex_enabled = False
        self._plex = False
        self._changes = 0
        self._next = (-1, 0)

    @property
    def touches(self) -> tuple[Touch, ...]:
        # The covers of a folder are one row in Activity, with the Undo of them all.
        undo: Touch = "can_undo" if self._keeps_backups else "no_undo"
        return ("files", "plex", undo) if self._plex else ("files", undo)

    def _note_settings(self, settings: UserSettings) -> None:
        self._keeps_backups = settings.backup_strategy == "full_file"
        self._plex_enabled = settings.plex_enabled
        self._plex = self._plex_enabled and self._extras.get("plex", False)

    def remember(self, changed: Mapping[str, FolderReview]) -> None:
        """Keep the decisions the picture panel staged (on the GUI thread)."""

        self._changes += 1
        for key, review in changed.items():
            # Also of a folder that a write changed: the next check drops this and reads it.
            self._reviews[key] = review
            picture = review.proposed
            if review.decision == "waiting":
                self._staged.pop(key, None)
            else:
                self._staged[key] = _Decision(
                    review.decision,
                    picture.digest if picture else None,
                    review.seen,
                    review.keeps_backup,
                )
            if review.allow_small and picture is not None:
                self._small[key] = picture.digest
            else:
                self._small.pop(key, None)

    def decided(self, folder: str) -> bool:
        """Whether the person's decision on this folder still stands."""

        return folder in self._staged

    def _restore(self, review: FolderReview) -> FolderReview:
        """A folder read again gets back its staged decision, when its pictures still allow it."""

        key = str(review.folder)
        staged = self._staged.get(key)
        if staged is None:
            return review
        decision, digest = staged.decision, staged.picture
        picked = next(
            (index for index, picture in enumerate(review.candidates) if picture.digest == digest),
            None,
        )
        restored = replace(
            review,
            decision=decision,
            picked=picked or 0,
            allow_small=digest is not None and self._small.get(key) == digest,
        )
        if (
            # The person compared other covers than the tracks have now, or the picture is gone.
            staged.seen != review.seen
            or (digest is not None and picked is None)
            or (
                decision == "approved"
                # They chose with an Undo that Settings no longer give, or it can't be used now.
                and ((staged.keeps_backup and not review.keeps_backup) or not restored.can_approve)
            )
        ):
            self._forget(key)  # they decide again
            return review
        return restored

    def _with_extras(self, review: FolderReview) -> FolderReview:
        if not self._extras and not review.sync_plex:
            return review
        return replace(
            review,
            preserve_original=self._extras.get("folder_original", review.preserve_original),
            sync_plex=self._extras.get("plex", False) and review.plex_enabled,
        )

    def adjust_rows(self, rows: Sequence[ToolRow], query: Mapping[str, Any]) -> list[ToolRow]:
        """The person ticked or cleared what else is written: it holds for every folder."""

        self._extras = {key: bool(query.get(key)) for key in ("folder_original", "plex")}
        self._plex = self._plex_enabled and self._extras["plex"]
        self._reviews = {key: self._with_extras(kept) for key, kept in self._reviews.items()}
        return [replace(row, payload=self._with_extras(_review(row))) for row in rows]

    def apply_label(self, _count: int) -> str:
        """The button names the tracks that one Apply writes, not the folders."""

        changes = self._changes
        if self._next[0] != changes:
            kept = tuple(self._reviews.values())
            self._next = (
                changes,
                sum(
                    review.tracks_to_write
                    for review in kept
                    if review.decision == "approved" and review.can_approve
                ),
            )
        tracks = self._next[1]
        return words.FOLDER_ART_APPLY(n=tracks) if tracks else words.FOLDER_ART_WRITE()

    def found_text(self, found: int) -> str:
        if found:
            return words.FOLDER_ART_FOUND(n=found)
        # Where no folder was checked, nothing is right.
        return (words.FOLDER_ART_FOUND_NONE if self._compared else words.FOLDER_ART_NO_IMAGES)()

    @staticmethod
    def scope_text(query: Mapping[str, Any]) -> str:
        folder = str(query.get("folder") or "")
        if not folder.strip() and not query.get("recursive", True):
            return words.FOLDER_ART_NO_FOLDER()
        if not folder:
            return words.FOLDER_ART_LOOK_IN_HINT()
        deep = query.get("recursive", True)
        return (words.FOLDER_ART_DEEP if deep else words.FOLDER_ART_FLAT)(folder=folder)

    @staticmethod
    def coverage(service: Any, query: Mapping[str, Any]) -> str:
        """What a check of this scope reads. The folders are only listed by the check itself."""

        if str(query.get("folder") or "").strip():
            deep = query.get("recursive", True)
            return (words.FOLDER_ART_COVERS_BELOW if deep else words.FOLDER_ART_COVERS_ONE)()
        if not query.get("recursive", True):
            return words.FOLDER_ART_NO_FOLDER()
        with service.session_factory() as session:
            saved = RootRepository(session).list_roots()
        roots = available_mutation_roots(saved, service._settings())
        away = away_library_roots(saved, roots)
        parts = [
            message(folders=", ".join(map(str, folders[:3])) + (", …" if len(folders) > 3 else ""))
            for message, folders in (
                (words.FOLDER_ART_COVERS_ALL, roots),
                (words.FOLDER_ART_COVERS_AWAY, away),
            )
            if folders
        ]
        return " ".join(parts) or words.FOLDER_ART_COVERS_NONE()

    @property
    def apply_cancel_note(self) -> str:
        return words.COVERS_WRITE_CANCEL_NOTE()

    def build_picture_panel(self, page: ToolRunPage) -> FolderArtworkPanel:
        from beatneat.ui.folder_art_panel import FolderArtworkPanel

        return FolderArtworkPanel(
            page,
            recent_quarantine=self._recent_quarantine,
            remember=self.remember,
            decided=self.decided,
        )

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        query: Mapping[str, Any] | None = None,
        offset: int = 0,
    ) -> AuditOutcome:
        options = query or {}
        folder = str(options.get("folder") or "")
        recursive = bool(options.get("recursive", True))
        if not recursive and not folder.strip():
            raise ValueError(words.FOLDER_ART_NO_FOLDER())
        if folder.strip() and folder_is_gone(folder):
            raise ValueError(words.TOOL_ANSWERS_NO_FOLDER_AT(folder=folder.strip()))
        settings = service._settings()
        self._note_settings(settings)
        scope = (folder, recursive, tuple(settings.intake_folders))
        document = self._audit_document
        recent = self._recent_quarantine(service) if offset == 0 else None
        again = offset == 0 and bool(options.get("refresh"))
        if document is None or self._last_scope != scope or again:
            self._reviews, self._stale = {}, set()
            self._changes += 1
            try:
                document = self._list_folders(service, folder, recursive, progress, is_cancelled)
            except _StoppedCheck:
                return _stopped((), 0, 0, recent)
            items = entries(document.get("items"))
            items.extend(
                self._folders_without_art(service, document, items, recent, settings.intake_folders)
            )
            items.extend(_unread_folders(document))
            document = {**document, "items": items}
            self._last_scope, self._audit_document = scope, document
        elif self._stale:
            document = {**document, "items": self._read_again(service, document, settings)}
            self._audit_document = document
        items = entries(document.get("items"))
        rows: list[ToolRow] = []
        shown = time.monotonic()
        # From the first folder, also after a pause: a write, or other Settings, may have changed
        # the list since. Every folder that was read comes from memory.
        for review in self._read_folders(service, items, settings, is_cancelled):
            rows.append(review_row(review))
            if len(rows) == len(items) or time.monotonic() - shown >= _PROGRESS_SECONDS:
                shown = time.monotonic()
                progress(len(rows), len(items), review.folder.name)
        compared = self._compared = sum(not row.unread for row in rows)
        if len(rows) < len(items):
            return _stopped(tuple(rows), len(rows), len(items), recent)
        found = self.found_in(rows)
        # A walk that ended at its limit counts the folders it did not get to: no whole check.
        not_listed = int(document.get("folders_not_scanned", 0))
        outcome = AuditOutcome(
            tuple(rows),
            f"{plural(found, 'folder')} to look at"
            if found or compared
            else words.FOLDER_ART_NO_IMAGES.text,
            f"{plural(compared, 'folder')} checked",
            found,
            more_available=not_listed > 0,
            read=len(items),
            total=len(items) + not_listed,
            recent_undo=recent,
            display_summary=lambda: (
                self.found_text(found),
                words.FOLDER_ART_CHECKED(n=compared),
            ),
            **_left_open(rows, not_listed),
        )
        # 0.9.10: of a chosen folder the list shows every one, also those that are up to date.
        return all_listed(outcome) if folder.strip() and not not_listed else outcome

    def recheck(
        self,
        service: Any,
        keys: Sequence[str],
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        query: Mapping[str, Any] | None = None,
    ) -> list[ToolRow]:
        """The folders of a write as they are now, with the listed folders that got a copy of the
        cover. A folder the write did not touch comes from memory."""

        del query
        if (document := self._audit_document) is None:
            return []
        settings = service._settings()
        self._note_settings(settings)
        wanted = {*keys, *self._stale}
        try:
            listed = self._read_again(service, document, settings, is_cancelled)
        except _StoppedCheck:
            return []
        self._audit_document = document = {**document, "items": listed}
        items = [item for item in entries(document["items"]) if str(item["folder"]) in wanted]
        rows: list[ToolRow] = []
        for review in self._read_folders(service, items, settings, is_cancelled):
            rows.append(review_row(review))
            progress(len(rows), len(items), review.folder.name)
        return rows

    @staticmethod
    def _list_folders(
        service: Any,
        folder: str,
        recursive: bool,
        progress: Progress,
        is_cancelled: Callable[[], bool],
    ) -> dict[str, Any]:
        """The folders of the scope that hold an image file, with their albums."""

        def listed(done: int, total: int | None, text: str) -> None:
            if is_cancelled():
                raise _StoppedCheck
            progress(done, total or 0, text)

        try:
            return dict(
                service.audit_folder_art(
                    paths=[Path(folder)] if folder and not recursive else None,
                    roots=[Path(folder)] if folder and recursive else None,
                    limit=None,  # 0.9.9: all of them; a list cut at 5,000 passed for all
                    progress=listed,
                )
            )
        except NoLibraryRootError as error:
            if folder:
                raise
            if not error.away:
                # Nothing was checked: that is no result to keep.
                raise ValueError(words.FOLDER_ART_COVERS_NONE()) from error
            away = [{"folder": str(root), "reason": "unreachable"} for root in error.away]
            return {"items": [], "errors": away}

    def _read_folders(
        self,
        service: Any,
        items: Sequence[Mapping[str, Any]],
        settings: UserSettings,
        is_cancelled: Callable[[], bool],
    ) -> Iterator[FolderReview]:
        """Each folder's pictures, in order and a few folders at a time. A stop ends it after the
        folders that are ready, so Continue goes on with the next one. The folders read before
        come first, also when a stop comes at once: they never leave the list."""

        def read(item: Mapping[str, Any]) -> FolderReview:
            pause_for_gui()
            review = build_folder_review(service.session_factory, item, settings)
            # Kept here too: a folder read ahead of a stop is not read again by Continue.
            review = self._reviews[str(review.folder)] = self._with_extras(self._restore(review))
            self._changes += 1
            return review

        known = 0
        for item in items:
            if (kept := self._reviews.get(str(item["folder"]))) is None:
                break
            known += 1
            yield kept
        waiting: deque[FolderReview | Future[FolderReview]] = deque()
        left = iter(items[known:])
        pool = ThreadPoolExecutor(max_workers=_READERS, thread_name_prefix="folder-art-read")
        try:
            while True:
                while len(waiting) < 2 * _READERS and not is_cancelled():
                    if (after := next(left, None)) is None:
                        break
                    waiting.append(
                        self._reviews.get(str(after["folder"])) or pool.submit(read, after)
                    )
                if not waiting:
                    return
                first = waiting[0]
                if isinstance(first, Future):
                    if is_cancelled() and not first.done():
                        return
                    first = first.result()
                waiting.popleft()
                yield first
        finally:
            pool.shutdown(wait=True, cancel_futures=True)

    def _read_again(
        self,
        service: Any,
        document: Mapping[str, Any],
        settings: UserSettings,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> list[Mapping[str, Any]]:
        """The folders a write or an Undo changed, listed anew; one without tracks goes. The
        check right after the write (``is_cancelled``) can stop, and ends at a folder that can't
        be read: that one is not done."""

        changed, self._stale = self._stale, set()
        self._changes += 1
        auditor = FolderArtAuditService(
            service.session_factory, intake_folders=settings.intake_folders
        )
        items: list[Mapping[str, Any]] = []
        for item in entries(document.get("items")):
            folder = str(item["folder"])
            if folder not in changed:
                items.append(item)
                continue
            self._reviews.pop(folder, None)
            listing = auditor.list_folder(Path(folder))
            if is_cancelled is not None and (is_cancelled() or listing.error is not None):
                self._stale = changed
                if listing.error is None:
                    raise _StoppedCheck
                raise OSError(listing.error)
            if listing.error is not None:
                self._stale.add(folder)  # the next check looks again
                items.append(unread_folder(Path(folder), listing.error))
            elif listing.audio_files:
                items.append(auditor.analyze(listing).document())
        return items

    @staticmethod
    def _folders_without_art(
        service: Any,
        result: Mapping[str, Any],
        items: Sequence[Mapping[str, Any]],
        recent: ApplyOutcome | None,
        intake_folders: Sequence[str],
    ) -> list[Mapping[str, Any]]:
        """Still show an explicitly opened folder or the folders just quarantined."""
        in_list = {item["folder"] for item in items}
        scope = tuple(Path(path) for path in result.get("scope", ()))
        exact = result.get("mode") == "paths"
        extra = set(scope) if exact else set()
        if recent is not None:
            extra.update(
                folder
                for folder in recent.context
                if any(
                    folder == root or (not exact and folder.is_relative_to(root)) for root in scope
                )
            )
        auditor = FolderArtAuditService(service.session_factory, intake_folders=intake_folders)
        added: list[Mapping[str, Any]] = []
        for folder in sorted(extra):
            if str(folder) not in in_list:
                listing = auditor.list_folder(folder)
                if listing.error is None and listing.audio_files:
                    added.append(auditor.analyze(listing).document())
        return added

    def _recent_quarantine(self, service: Any) -> ApplyOutcome | None:
        journal = FolderArtJournal(service.session_factory)
        batch = journal.latest_restorable_batch()
        if batch is None:
            return None
        operations = journal.operations(batch)
        folders = tuple(dict.fromkeys(item.folder for item in operations))
        locations = {
            str(receipt["path"]): str(receipt["recovery_path"])
            for item in operations
            for receipt in item.remaining()
            if receipt.get("recovery_path")
        }
        if not self._undo_targets:
            self._undo_targets = tuple(map(Path, locations))
        return ApplyOutcome(
            words.FOLDER_ART_RECOVER_UNDO(),
            f"{QUARANTINE}:{batch}",
            context=folders,
            destinations=locations,
        )

    def prepare_action(self, key: str, rows: Sequence[ToolRow]) -> bool:
        if not key.startswith(QUARANTINE) or self._ensure_removal_location is None:
            return True
        folders = tuple(_review(row).folder for row in rows)
        return self._ensure_removal_location(folders)

    def run_action(
        self, service: Any, key: str, rows: Sequence[ToolRow], _query: Mapping[str, Any]
    ) -> PreviewOutcome:
        quarantine = key.startswith(QUARANTINE)
        folders = tuple(_review(row).folder for row in rows)
        plan = (
            service.preview_folder_art_quarantine
            if quarantine
            else service.preview_plex_folder_art_repair
        )
        try:
            planned = finished_plan(plan(list(folders), **as_run(service)))
        except PlanEnded as ended:
            return PreviewOutcome(None, 0, str(ended))
        return (_quarantine_preview if quarantine else _plex_preview)(planned, folders, ())

    def apply_action(
        self,
        service: Any,
        _key: str,
        preview: PreviewOutcome,
        progress: Progress,
    ) -> ApplyOutcome:
        action = preview.context
        if not isinstance(action, _FolderAction):
            raise ValueError(words.FOLDER_ART_NEED_PREVIEW())
        try:
            return self._apply_folder_action(service, action, progress)
        finally:
            self._folders_changed(action.folders)

    def _apply_folder_action(
        self, service: Any, action: _FolderAction, progress: Progress
    ) -> ApplyOutcome:
        if action.family == QUARANTINE:
            result = service.execute_folder_art_quarantine(
                list(action.folders), confirmation_id=action.confirmation, progress=progress
            )
            if ended := ended_early(result):
                return ApplyOutcome(ended, None, written=())
            count = int(result["moved_count"])
            receipts = [
                receipt
                for operation in entries(result.get("operations"))
                for receipt in entries(operation.get("receipts"))
            ]
            locations = {
                str(receipt["path"]): str(receipt.get("recovery_path") or words.FOLDER_ART_BIN())
                for receipt in receipts
            }
            managed = tuple(Path(r["path"]) for r in receipts if r.get("recovery_path"))
            if count:
                self._undo_targets = managed
            failures = tuple(
                f"{Path(item['path']).name}: {item['message']}"
                for operation in entries(result.get("operations"))
                for item in entries(operation.get("failed"))
            )
            return ApplyOutcome(
                words.FOLDER_ART_RECOVERED(n=count),
                f"{QUARANTINE}:{result['batch_operation_id']}" if managed else None,
                count=count,
                problems=failures,
                lines=tuple(f"{source} → {target}" for source, target in locations.items()),
                result_files=tuple(locations),
                destinations=locations,
                context=action.folders,
                written=tuple(
                    str(operation["folder"])
                    for operation in entries(result.get("operations"))
                    if not operation.get("failed")
                ),
            )
        result = service.execute_plex_folder_art_repair(
            list(action.folders), confirmation_id=action.confirmation, progress=progress
        )
        if ended := ended_early(result):
            return ApplyOutcome(ended, None, written=())
        verified = int(mapping(result["outcome_counts"]).get("uploaded_verified", 0))
        needs = int(result["needs_cover_count"])
        return ApplyOutcome(
            words.FOLDER_ART_VERIFIED(n=verified) + " " + words.FOLDER_ART_NEED(n=needs),
            None,
            lines=_album_lines(result, "outcome"),
            written=(),  # a poster is not on the cards: the folders stay as they are listed
        )

    def found_in(self, rows: Sequence[ToolRow]) -> int:
        """The folders whose cover the person decides on among the listed rows (0.9.8: a paused
        check counted the chosen ones, so it said "0 found so far")."""

        return sum(map(_to_look_at, rows))

    def preview(
        self,
        service: Any,
        rows: Sequence[ToolRow],
        *,
        query: Mapping[str, Any] | None = None,
        is_cancelled: Callable[[], bool] = lambda: False,
        progress: Progress | None = None,
    ) -> PreviewOutcome:
        del query  # each review carries what is written beside its cover
        plans: list[_CoverPlan] = []
        documents: list[Mapping[str, Any]] = []
        ends: list[int] = []
        part_tracks = 0
        changes: dict[str, tuple[ChangeRow, ...]] = {}
        problems: list[str] = []
        left_out: dict[str, str] = {}
        reviewed = [_review(row) for row in rows]
        if getattr(service, "writes_via_server", False) and any(
            picture.kind != "file"
            for review in reviewed
            if review.decision == "approved"
            and review.can_approve
            and (picture := review.proposed) is not None
        ):
            return PreviewOutcome(
                None,
                0,
                words.FOLDER_ART_SERVER(),
            )
        folders = [
            folder
            for review in reviewed
            for folder in {review.folder, *(path.parent for path in review.sibling_paths)}
        ]
        if len(folders) != len(set(folders)):
            return PreviewOutcome(
                None,
                0,
                words.FOLDER_ART_OVERLAP(),
            )
        chosen = [
            review for review in reviewed if review.decision == "approved" and review.can_approve
        ]
        for index, review in enumerate(chosen):
            if progress:
                progress(index, len(chosen), words.TOOL_RUN_PLAN(n=len(chosen)))
            if is_cancelled():
                return PreviewOutcome(None, 0, words.FOLDER_ART_NOT_APPROVED())
            pause_for_gui()
            picture = review.proposed
            if picture is None:
                continue
            source, key = review.paths[0], str(review.folder)
            try:
                if changed := changed_tracks(review):
                    left_out[key] = words.FOLDER_ART_LEFT_CHANGED(
                        folder=review.title, n=len(changed)
                    )
                    continue
            except OSError:
                left_out[key] = words.FOLDER_ART_LEFT_UNREAD(folder=review.title)
                continue
            try:
                result = _preview_cover(service, review, picture)
            except PlanEnded as ended:
                return PreviewOutcome(None, 0, str(ended))
            except (OSError, RuntimeError, ValueError) as error:
                if not album_refused(error):
                    raise  # Said once, for the whole plan: no folder changed.
                left_out[key] = words.COVER_CARDS_LEFT_ALBUM(
                    album=review.title, reason=refusal_words(error)
                )
                continue
            if review.keeps_backup and not result.get("backup_retained", True):
                left_out[key] = words.FOLDER_ART_LEFT_NO_UNDO(folder=review.title)
                continue
            skipped = [
                f"{Path(item['path']).name}: {item.get('message', words.FOLDER_ART_CURRENT())}"
                for item in entries(result.get("skipped_covers"))
            ]
            confirmation = result.get("confirmation_id")
            if not confirmation:
                reason = " ".join(skipped[:3])
                left_out[key] = (
                    words.COVER_CARDS_LEFT_ALBUM(album=review.title, reason=reason)
                    if reason
                    else words.FOLDER_ART_NONE(folder=review.title)
                )
                continue
            problems.extend(skipped)
            paths = result["cohort_paths"]
            plans.append(
                _CoverPlan(
                    source,
                    confirmation,
                    len(paths),
                    review.sync_plex,
                    tuple(Path(path) for path in paths)
                    + tuple(Path(item["path"]) for item in entries(result.get("companion_images"))),
                    backup_retained=result.get("backup_retained", True),
                    folder=key,
                    review=review,
                )
            )
            documents.append(result)
            changes[confirmation] = _cover_changes(result, review, picture)
            part_tracks += len(paths)
            if part_tracks > MAX_APPLY_TRACKS or plans_let_go(service, documents):
                if len(documents) == 1 or plans_let_go(service, [result]):
                    raise ValueError(words.COVERS_WRITE_CACHE())
                ends.append(len(plans) - 1)
                documents = [result]
                part_tracks = len(paths)
        if progress:
            progress(len(chosen), len(chosen), words.TOOL_RUN_PLAN(n=len(chosen)))
        ends.append(len(plans))
        self._stale.update(left_out)
        if left_out:
            problems[:0] = (words.FOLDER_ART_LEFT_OUT(n=len(left_out)), *left_out.values())
        count = sum(plan.track_count for plan in plans)
        if not count:
            again = (*problems[:4], words.COVER_LEFT_CHECK_AGAIN())
            message = " ".join(again) if left_out else words.FOLDER_ART_NOT_APPROVED()
            return PreviewOutcome(None, 0, message, lines=tuple(problems))
        written = tuple(row for plan in plans for row in changes[plan.confirmation])
        title = words.FOLDER_ART_TITLE(n=count)
        retained = sum(plan.track_count for plan in plans if plan.backup_retained)
        plex = all(plan.synchronize_plex for plan in plans)
        if plex:
            also = words.COVER_PLEX_ALSO if retained else words.COVER_PLEX_ALSO_ONLY
            problems.insert(0, also(n=len(plans)))
        spec = WriteConfirmationSpec(
            title,
            # 0.9.8: it promised a backup of every track while some had none (no Undo).
            words.FOLDER_ART_SUMMARY() if retained == count else words.FOLDER_ART_SUMMARY_SOME(),
            written,
            (
                words.FOLDER_ART_CHECK_SOURCE(),
                words.FOLDER_ART_WRITE_VERIFIED(),
            ),
            problems=tuple(problems),
            unchanged=(
                words.TOOL_ADAPTER_TAGS(),
                words.COVERS_PICKER_COMPLETE(),
                words.COVERS_PICKER_NAMES(),
            ),
            reversibility=(
                words.FOLDER_ART_UNDO() if retained == count else cover_backup_note(count, retained)
            ),
            # Said in view: each of these rows is marked, too.
            no_undo=retained < count,
        )
        lines = (
            *problems,
            *(f"{row.tooltip or row.track} · {row.field}: {row.after}" for row in written),
        )
        batch = _CoverBatch(service, tuple(plans), plex, left_out, tuple(ends))
        return PreviewOutcome(spec, count, title, context=batch, lines=lines)

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        del service
        batch = preview.context
        if not isinstance(batch, _CoverBatch):
            raise ValueError(words.FOLDER_ART_PREVIEW_FIRST())
        if not getattr(batch.service, "writes_via_server", False):
            if not batch.service.derived_writes_allowed():
                raise ValueError(words.FOLDER_ART_WRITER())
            batch.service.operation_runs.background = True
        # A folder that is left out waits for a new decision, on its covers as they are now.
        self._decide_again(batch.left_out)
        self._part_start = 0
        self._part_end = batch.ends[0] if batch.ends else len(batch.plans)
        self._completed_parts = []
        self._selection_id = uuid4().hex
        try:
            run = self._submit_part(batch)
        except Exception:
            self._decide_again(plan.folder for plan in batch.plans)
            raise
        self._run_plans = batch.plans
        self._tracks_changed(self.continue_paths())
        self._cover_undo = {}
        self._undo_folders = {}
        self._undo_songs = {}
        self._plex_written = self._cancel_asked = False
        self._cover_count = 0
        self._undo_targets = ()
        return self._wait_for_apply(batch, run, progress)

    def _decide_again(self, folders: Iterable[str]) -> None:
        """These folders lose their decision and are read again: the write left them out, or
        nobody knows what it did to them."""

        for folder in folders:
            self._forget(folder)
            self._reviews.pop(folder, None)
            self._stale.add(folder)
        self._changes += 1

    def apply_control(self, action: str) -> None:
        self._cancel_asked = self._cancel_asked or action == "cancel"
        self._apply_requests.put(action)

    def cancel_apply(self) -> str:
        """Discard the saved position and leave completed covers in place."""

        if self._pending_run is None:
            return words.COVERS_WRITE_NO_PAUSE()
        batch, run_id = self._pending_run
        batch.service.cancel_operation_run(run_id)
        self._run_plans = ()
        self._pending_run = None
        self._completed_parts = []
        return self._cancelled_words()

    def _cancelled_words(self) -> str:
        """A write that was cancelled: what is written stays, or nothing was."""

        if not (count := self._cover_count):
            return words.COVER_RUN_CANCELLED()
        kept = words.FOLDER_ART_SO_FAR(n=count) + cover_backup_note(count, len(self._cover_undo))
        return words.COVERS_WRITE_CANCELLED(kept=kept)

    def continue_paths(self) -> tuple[Path, ...]:
        return tuple(path for plan in self._run_plans for path in plan.paths)

    def continue_apply(self, service: Any, progress: Progress) -> ApplyOutcome:
        del service
        if self._pending_run is None:
            raise ValueError(words.FOLDER_ART_REMAINING())
        batch, run_id = self._pending_run
        owner = batch.service
        if not getattr(owner, "writes_via_server", False) and not owner.derived_writes_allowed():
            raise ValueError(words.COVERS_WRITE_CONTINUE())
        return self._wait_for_apply(batch, owner.resume_operation_run(run_id), progress)

    def _submit_part(self, batch: _CoverBatch) -> dict[str, Any]:
        part = batch.plans[self._part_start : self._part_end]
        # Rebuild evicted pictures only from the reviewed choices. The content-bound id
        # includes the source identities, cover bytes, companions and backup promise.
        if len(batch.ends) > 1:
            for plan in part:
                review = plan.review
                if review is None or review.proposed is None:
                    raise ValueError(words.FOLDER_ART_PREVIEW_FIRST())
                refreshed = _preview_cover(batch.service, review, review.proposed)
                if refreshed.get("confirmation_id") != plan.confirmation:
                    raise ValueError(words.FOLDER_ART_PLAN_CHANGED(folder=review.title))
        run = batch.service.execute_cover_only_batch(
            [{"path": str(plan.source), "confirmation_id": plan.confirmation} for plan in part],
            synchronize_plex=batch.synchronize_plex,
            selection_id=self._selection_id,
            transport="desktop",
        )
        self._pending_run = (batch, str(run["run_id"]))
        return run

    def _wait_for_apply(
        self, batch: _CoverBatch, run: dict[str, Any], progress: Progress
    ) -> ApplyOutcome:
        total = sum(plan.track_count for plan in batch.plans)
        before = sum(plan.track_count for plan in batch.plans[: self._part_start])

        def report(done: int, _total: int, text: str) -> None:
            progress(before + done, total, text)

        try:
            while True:
                try:
                    run = wait_for_cover_run(batch.service, run, self._apply_requests, report)
                except Exception as error:
                    if not self._completed_parts:
                        raise
                    run = {"status": "failed", "error": {"message": str(error)}}
                part = batch.plans[self._part_start : self._part_end]
                reached = self._part_start + not_reached(run, [plan.track_count for plan in part])
                current = mapping(run.get("result"))
                done = int(current.get("completed_count") or 0)
                before += done
                progress(before, total, words.COVERS_WRITE_WRITING())
                if (
                    run["status"] != "completed"
                    or current.get("problems")
                    or run.get("error")
                    or done != sum(plan.track_count for plan in part)
                    or self._part_end == len(batch.plans)
                    or self._cancel_asked
                ):
                    break
                self._completed_parts.append(current)
                self._part_start = self._part_end
                self._part_end = batch.ends[len(self._completed_parts)]
                try:
                    run = self._submit_part(batch)
                except Exception as error:
                    current = {}
                    run = {"status": "failed", "error": {"message": str(error)}}
                    # A changed preview needs a new decision.
                    reached = self._part_end
                    break
        except Exception:
            self._decide_again(plan.folder for plan in self._run_plans)
            raise
        finally:
            self._tracks_changed(self.continue_paths())
        # A folder that the write came to is decided anew, also one that it could not change.
        self._decide_again(plan.folder for plan in self._run_plans[:reached])
        ahead = tuple(plan.folder for plan in self._run_plans[reached:])
        result = _combined_covers([*self._completed_parts, current])
        failures = [str(problem) for problem in result.get("problems", [])]
        if reason := mapping(run.get("error")).get("message"):
            failures.append(str(reason))
        plan_paths = {
            path: plan.paths for plan in self._run_plans for path in plan.paths[: plan.track_count]
        }
        plan_folders = {path: plan.folder for plan in self._run_plans for path in plan.paths}
        receipts = entries(result.get("receipts"))
        self._cover_count = len(receipts)
        self._forget_written(receipts)
        for receipt in receipts:
            source = Path(receipt["source_path"])
            if not receipt.get("backup_retained", True):
                continue
            self._cover_undo[receipt["operation_id"]] = plan_paths.get(source, (source,))
            self._undo_songs[receipt["operation_id"]] = source
        if self._cover_undo:
            self._undo_targets = self._cover_undo_paths()
        count = self._cover_count
        paused = run["status"] == "paused"
        received = {Path(receipt["source_path"]) for receipt in receipts}
        written = tuple(
            plan.folder
            for plan in self._run_plans
            if received.issuperset(plan.paths[: plan.track_count])
        )
        folders = len({plan_folders.get(Path(receipt["source_path"]), "") for receipt in receipts})
        if run["status"] == "cancelled" and not self._cancel_asked:
            message = self._cancelled_words()  # cancelled in Activity
        elif run["status"] == "cancelled" and not count:
            message = words.COVER_RUN_NOTHING()  # the page puts "Cancelled" before it
        else:
            message = (
                words.FOLDER_ART_PAUSED(n=count)
                if paused
                else words.FOLDER_ART_WROTE_IN(n=count, folders=words.FOLDER_ART_FOLDERS(n=folders))
                if count
                else words.FOLDER_ART_WROTE(n=count)
            )
            if len(self._cover_undo) < count:
                message += " " + cover_backup_note(count, len(self._cover_undo))
        if batch.synchronize_plex and count:
            self._plex_written = plex_changed(result)
            message += " " + plex_words(result)
        if not paused:
            self._run_plans = ()
            self._pending_run = None
            self._completed_parts = []
        return ApplyOutcome(
            message,
            "covers:batch" if self._cover_undo else None,
            count=count,
            problems=tuple(failures),
            paused=paused,
            written=written,
            left_out=batch.left_out,
            not_reached=ahead,
        )

    def _tracks_changed(self, paths: Iterable[Path]) -> None:
        self._folders_changed({path.parent for path in paths})

    def _folders_changed(self, folders: Iterable[Path]) -> None:
        """Drop what this window knows of the folders. A server that writes can't do it here."""

        from beatneat.automation.folder_art_operations import invalidate_folder_art_cache

        changed = tuple(folders)
        for folder in map(str, changed):
            self._stale.add(folder)
            self._reviews.pop(folder, None)
        self._changes += 1
        invalidate_folder_art_cache(changed)

    def undo(self, service: Any, operation_id: str) -> ActionOutcome:
        return self.undo_with_progress(service, operation_id, lambda *_: None)

    def undo_with_progress(
        self, service: Any, operation_id: str, progress: Progress
    ) -> ActionOutcome:
        targets = self._undo_targets
        try:
            return self._undo(service, operation_id, progress)
        finally:
            self._tracks_changed(targets)

    def _undo(self, service: Any, operation_id: str, progress: Progress) -> ActionOutcome:
        family, ids = operation_id.split(":", 1)
        if family == QUARANTINE:
            result = service.restore_folder_art(ids, **as_run(service))
            if ended := ended_early(result):
                return ActionOutcome(ended, keep_undo=True)
            restored = tuple(
                str(path)
                for item in entries(result.get("restores"))
                for path in item.get("restored_paths", ())
            )
            back = set(restored)
            self._undo_targets = tuple(
                path
                for path in self._undo_targets
                if result["blocked_count"] and str(path) not in back
            )
            return ActionOutcome(
                images_back(result), keep_undo=bool(result["blocked_count"]), result_files=restored
            )
        count = 0
        failures = []
        total = len(self._cover_undo)
        progress(0, total, words.COVER_PUT_BACK(done=0, total=total))
        for done, received_id in enumerate(reversed(tuple(self._cover_undo)), start=1):
            try:
                service.undo_artwork(received_id)
            except (OSError, RuntimeError, ValueError) as error:
                song = self._undo_songs.get(received_id)
                failures.append(f"{song.name}: {error}" if song is not None else str(error))
                if no_answer(error):
                    break  # Undo stays for the tracks that are not back yet.
            else:
                del self._cover_undo[received_id]
                if folder := self._undo_folders.pop(received_id, None):
                    self._forget(folder)
                count += 1
            progress(done, total, words.COVER_PUT_BACK(done=done, total=total))
        self._undo_targets = self._cover_undo_paths()
        reasons = tuple(dict.fromkeys(failures))
        plex = (words.COVER_PLEX_AFTER_UNDO(),) if count and self._plex_written else ()
        return ActionOutcome(
            " ".join((words.FOLDER_ART_RESTORED_TRACKS(n=count), *plex, *reasons[:3])),
            lines=reasons,
            keep_undo=bool(failures),
        )

    def undone_elsewhere(self, undo: str, operations: Collection[str]) -> bool:
        """Activity put these covers or folder images back. True: this page's Undo (``undo``) has
        some left."""

        for operation in operations:
            if self._cover_undo.pop(operation, None) is not None and (
                folder := self._undo_folders.pop(operation, None)
            ):
                self._forget(folder)
        family, _, batch = undo.partition(":")
        if family == QUARANTINE:
            return batch not in operations
        self._undo_targets = self._cover_undo_paths()
        return bool(self._cover_undo)

    def _forget_written(self, receipts: Sequence[Mapping[str, Any]]) -> None:
        """0.9.8: a written folder forgets its staged decision (after an Undo it came back
        approved and ticked for the next write); its Undo is remembered by folder."""

        folders = {
            path: plan.folder for plan in self._run_plans for path in plan.paths[: plan.track_count]
        }
        for receipt in receipts:
            if folder := folders.get(Path(receipt["source_path"])):
                self._forget(folder)
                self._undo_folders[str(receipt["operation_id"])] = folder

    def _forget(self, folder: str) -> None:
        self._staged.pop(folder, None)
        self._small.pop(folder, None)

    def _cover_undo_paths(self) -> tuple[Path, ...]:
        plans = dict.fromkeys(self._cover_undo.values())
        return tuple(dict.fromkeys(path for paths in plans for path in paths))

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        if str(outcome.undo_operation_id).startswith(f"{QUARANTINE}:"):
            return image_move_question(
                images_question(),
                tuple(
                    (outcome.destinations[str(path)], str(path))
                    for path in self._undo_targets
                    if str(path) in outcome.destinations
                ),
            )
        return replace(
            images_question(),
            title=words.FOLDER_ART_RESTORE_COVERS(),
            summary=words.COVERS_PICKER_RESTORE(n=len(self._cover_undo)),
            reversibility=words.FOLDER_ART_COMPANIONS(),
        )

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        del service, row, value
        return words.FOLDER_ART_CHOOSE()

    def row_paths(self, row: ToolRow) -> tuple[Path, ...]:
        return _review(row).targets

    def undo_paths(self) -> tuple[Path, ...]:
        return self._undo_targets

    @staticmethod
    def action_write_paths(preview: PreviewOutcome) -> tuple[Path, ...]:
        action = preview.context
        return action.paths if isinstance(action, _FolderAction) else ()


def _preview_cover(service: Any, review: FolderReview, picture: FolderPicture) -> Mapping[str, Any]:
    source = review.paths[0]
    selection = _cover_choice(service, source, picture)
    selection["preserve_capped_original"] = review.preserve_original
    if review.below_size:
        selection["allow_small"] = True
    if len(review.paths) > 1:
        selection.update(scope="cohort", paths=review.paths)
    if review.sibling_paths:
        selection["companion_copy_paths"] = review.sibling_paths
    if len(review.paths) > ONE_REQUEST_TRACKS:
        selection.update(as_run(service))
    return finished_plan(service.preview_cover_only(source, **selection))


def _combined_covers(results: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    posters = [mapping(result.get("plex_posters")) for result in results]
    return {
        "receipts": [item for result in results for item in entries(result.get("receipts"))],
        "problems": [problem for result in results for problem in result.get("problems", ())],
        "plex_posters": {
            **{
                key: sum(int(item.get(key) or 0) for item in posters)
                for key in ("updated", "not_in_plex", "open")
            },
            "reason": " ".join(
                dict.fromkeys(str(item["reason"]) for item in posters if item.get("reason"))
            ),
        },
    }


def _unread_folders(document: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The folders that could not be listed: each has its card and its reason."""

    return [
        unread_folder(
            Path(str(error["folder"])),
            str(error.get("message") or ""),
            away=error.get("reason") == "unreachable",
        )
        for error in entries(document.get("errors"))
    ]


def _stopped(
    rows: tuple[ToolRow, ...], read: int, total: int, recent: ApplyOutcome | None
) -> AuditOutcome:
    """A check that ended early: what it read stays listed, and Continue starts at ``read``."""

    compared = sum(not row.unread for row in rows)
    return AuditOutcome(
        rows,
        "The check stopped early",
        f"{plural(compared, 'folder')} checked",
        sum(map(_to_look_at, rows)),
        cancelled=True,
        next_offset=read,
        read=read,
        total=total,
        recent_undo=recent,
        display_summary=lambda: (
            words.FOLDER_ART_CHECK_PAUSED(),
            words.FOLDER_ART_CHECKED(n=compared),
        ),
        **_left_open(rows),
    )


def _quarantine_preview(
    result: Mapping[str, Any], folders: tuple[Path, ...], limits: tuple[str, ...]
) -> PreviewOutcome:
    members = entries(result.get("members"))
    destinations = result.get("removal_destinations") or {}
    count = len(members)
    title = words.FOLDER_ART_RECOVER_TITLE(n=count)
    locations = result.get("recovery_paths") or {}
    moves = []
    for member in members:
        source = str(member["path"])
        if destinations.get(source) == "windows_recycle_bin":
            target = words.FOLDER_ART_BIN()
        elif locations.get(source):
            target = str(locations[source])
        else:
            return PreviewOutcome(None, 0, words.FOLDER_ART_PLAN_CHANGED(folder=member["folder"]))
        moves.append((source, target))
    spec = WriteConfirmationSpec(
        title,
        words.FOLDER_ART_DESTINATIONS(n=int(result["folder_count"])),
        (),
        (words.FOLDER_ART_VERIFY_EACH(), words.FOLDER_ART_MOVE_ONE(), words.FOLDER_ART_RECORD()),
        kind="remove",
        problems=(
            *limits,
            *map(_stays, entries(result.get("skipped"))),
        ),
        reversibility=words.FOLDER_ART_RESTORE_HISTORY(),
        item_heading=words.FOLDER_ART_IMAGE(),
    )
    return PreviewOutcome(
        image_move_question(spec, tuple(moves)),
        count,
        title,
        context=_FolderAction(
            folders,
            str(result["confirmation_id"]),
            QUARANTINE,
            tuple(Path(member["path"]) for member in members),
        ),
    )


def _stays(skipped: Mapping[str, Any]) -> str:
    """A folder whose image is not moved, with the reason."""

    folder = str(skipped["folder"])
    why = _STAYS.get(str(skipped.get("reason")))
    reason = str(skipped.get("message") or "") or (why() if why is not None else "")
    return words.COVER_CARDS_LEFT_ALBUM(album=folder, reason=reason) if reason else folder


def _album_lines(result: Mapping[str, Any], field: str) -> tuple[str, ...]:
    return tuple(
        f"{item.get('album_artist') or words.LIBRARY_UNKNOWN_ARTIST()} · "
        f"{item.get('album') or words.FOLDER_ART_UNKNOWN()}"
        f" · {_PLEX_STATUS.get(str(item.get(field)), words.FOLDER_ART_STATUS)()}"
        for item in entries(result.get("albums"))
    )


def _plex_preview(
    result: Mapping[str, Any], folders: tuple[Path, ...], limits: tuple[str, ...]
) -> PreviewOutcome:
    uploads, refreshes = int(result["upload_count"]), int(result["refresh_count"])
    count = uploads + refreshes
    lines = _album_lines(result, "status")
    if not count:
        # The page shows the refusal, not its per-album details. Keep it bounded even when
        # hundreds of albums share the same reason.
        reasons = dict.fromkeys(
            _PLEX_STATUS.get(str(item.get("status")), words.FOLDER_ART_STATUS)()
            for item in entries(result.get("albums"))
        )
        message = " · ".join((words.FOLDER_ART_NO_REPAIR(), *reasons))
        return PreviewOutcome(None, 0, message, lines=lines)
    title = words.FOLDER_ART_REPAIR_TITLE(n=count)
    rows = tuple(
        ChangeRow(
            str(item.get("album") or words.FOLDER_ART_UNKNOWN()),
            words.FOLDER_ART_POSTER(),
            words.FOLDER_ART_IMAGE(),
            _PLEX_STATUS[str(item["action"])](),
        )
        for item in entries(result.get("albums"))
        if item.get("action") in {"upload_embedded_cover", "refresh_album"}
    )
    return PreviewOutcome(
        WriteConfirmationSpec(
            title,
            words.FOLDER_ART_PLANS(
                covers=words.FOLDER_ART_UPLOADS(n=uploads),
                albums=words.FOLDER_ART_REFRESHES(n=refreshes),
            ),
            rows,
            (words.FOLDER_ART_READ(), words.FOLDER_ART_UPDATE(), words.FOLDER_ART_VERIFY()),
            problems=limits + lines,
            kind="change",
            eyebrow=words.FOLDER_ART_CHANGES(),
            unchanged=(words.FOLDER_ART_MEDIA(),),
            reversibility=words.FOLDER_ART_POSTER_NO_UNDO(),
            no_undo=True,
            item_heading=words.FIELD_ALBUM(),
        ),
        count,
        title,
        context=_FolderAction(folders, str(result["confirmation_id"]), REPAIR),
        lines=lines,
    )


def _check_embedded_source(picture: FolderPicture) -> None:
    if picture.kind != "embedded":
        return
    try:
        source = read_front_picture(picture.path)
    except (OSError, MutagenError, ValueError, TypeError, IndexError, KeyError, EOFError) as error:
        raise ValueError(words.FOLDER_ART_UNREAD_FILE()) from error
    if source is None or sha256(bytes(source.data)).hexdigest() != picture.digest:
        raise ValueError(words.FOLDER_ART_SOURCE_CHANGED())


def _cover_choice(service: Any, source: Path, picture: FolderPicture) -> dict[str, Any]:
    if picture.kind == "file":
        return {"image_path": picture.path, "sha256": picture.digest}
    if picture.kind in {"discovered", "stand_in"}:
        offer = picture.offer
        if offer is None:
            raise ValueError(words.FOLDER_ART_FIND_AGAIN())
        image = offer.image
        context = f"folder-discovery:{picture.digest}"
        service._remember_artwork_discovery(
            source,
            context,
            ArtworkDiscovery(release=None, candidates=(offer,), context_id=context),
        )
        kind = representative_kind_of(image.types, image.provider_key, image.image_url)
        return {
            "image_id": image.image_id,
            "provider_key": image.provider_key,
            "representative_kind": kind if kind in KIND_LABELS and kind != "unspecified" else None,
            "image_url": image.image_url,
            "sha256": picture.digest,
            "perceptual_hash": picture.fact[1],
        }
    _check_embedded_source(picture)
    url = embedded_artwork_url(picture.path)
    image_id = int(picture.digest[:14], 16) + 1
    context = f"folder-cover:{picture.digest}"
    image = CoverArtImage(
        image_id=image_id,
        image_url=url,
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=f"Embedded in {picture.path.name}",
        provider_key="local",
        provider_name="Folder artwork",
    )
    discovery = ArtworkDiscovery(
        release=None,
        candidates=(ArtworkCandidate(image=image, thumbnail=None),),
        context_id=context,
    )
    service._remember_artwork_discovery(source, context, discovery)
    return {
        "image_id": image_id,
        "provider_key": "local",
        "_audited_embedded_sha256": picture.digest,
    }


def _cover_changes(
    result: Mapping[str, Any], review: FolderReview, picture: FolderPicture
) -> tuple[ChangeRow, ...]:
    """The question's rows of one folder: each song with the cover it has now, then the images
    that are saved beside them."""

    sizes = {known.digest: known.size for known, _count in review.counts}
    sizes[""] = words.LIBRARY_NO_COVER()
    now = dict(zip(map(str, review.paths), review.seen, strict=False))
    width, height = result.get("embedded_width"), result.get("embedded_height")
    target_size = (
        words.FOLDER_ART_SIZE(width=width, height=height) if width and height else picture.size
    )
    field = (
        words.FOLDER_ART_FRONT()
        if result.get("backup_retained", True)
        else words.FOLDER_ART_NO_UNDO()
    )
    rows = [
        ChangeRow(
            f"{review.title} · {Path(path).name}",
            field,
            sizes.get(now.get(str(path), "?"), words.COVERS_PICKER_CURRENT()),
            target_size,
            str(path),
        )
        for path in result["cohort_paths"]
    ]
    for companion in entries(result.get("companion_images")):
        path = str(companion.get("path") or companion.get("target") or "")
        width, height = companion.get("width"), companion.get("height")
        if path:
            rows.append(
                ChangeRow(
                    f"{review.title} · {Path(path).name}",
                    words.COVERS_PICKER_ALBUM_IMAGE(),
                    words.COVERS_PICKER_NO_FILE(),
                    words.FOLDER_ART_SIZE(width=width, height=height)
                    if width and height
                    else words.FOLDER_ART_CREATE(),
                    path,
                )
            )
    return tuple(rows)
