"""A read-only review of current covers, followed by exact artwork transactions."""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from queue import SimpleQueue
from threading import Lock
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4

from PIL import Image, UnidentifiedImageError
from sqlalchemy.orm import Session

from beatneat.application.cover_fact_reader import facts_from_picture
from beatneat.application.cover_fact_reader import (
    read_front_picture as read_media_embedded_front_cover,
)
from beatneat.application.field_policies import cover_policy_lock
from beatneat.application.mixed_covers import cover_decisions
from beatneat.application.release_policy import (
    looks_like_compilation_title,
    title_is_catalog_identifier,
)
from beatneat.application.truncated_frame_repair import TRUNCATED_FINAL_FRAME
from beatneat.application.write_readiness import outdated_cover_refusal, repair_needed
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.config import UserSettings
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.repositories import InventoryRepository
from beatneat.messages import Message
from beatneat.ui import messages_pages as pages
from beatneat.ui import review_messages as words
from beatneat.ui import run_capacity
from beatneat.ui.cover_only_dialog import (
    CoverOnlyTrack,
    CoverPrefill,
    cover_backup_note,
    cover_undo_spec,
    cover_write_spec,
    unreadable_cover_notices,
)
from beatneat.ui.cover_only_run import (
    ONE_REQUEST_TRACKS,
    PlanEnded,
    album_refused,
    as_run,
    finished_plan,
    no_answer,
    not_reached,
    plans_let_go,
    plex_changed,
    plex_words,
    refusal_words,
    start_cover_batch,
    wait_for_cover_run,
)
from beatneat.ui.cover_views import cover_size, dimensions
from beatneat.ui.image_decode import decode_to_fit, encode_image
from beatneat.ui.lastfm_cover_credit import preview_source
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import entries, plural
from beatneat.ui.tool_left_open import MISSING, SETTING, UNREACHABLE, UNREADABLE
from beatneat.ui.tool_run import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolFilter,
    ToolOption,
    ToolPicturePanel,
    ToolRow,
    ToolRunPage,
)
from beatneat.ui.tool_server_service import ToolServerService, ToolService, continue_run
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.ui.tool_header import Touch

_SCOPE_LIMIT = 500
_THUMBNAIL_SIDE = 448


@dataclass(frozen=True, slots=True)
class AuditedCover:
    """The relevant facts about one selected track, read on the audit worker."""

    path: Path
    title: str
    album: str
    group: str
    cover_size: tuple[int, int] | None = None
    cover_digest: str | None = None
    thumbnail: bytes | None = None
    track: CoverOnlyTrack | None = None
    trim: bool = False
    scope_note: str = ""
    problem: str = ""
    # 0.8.64: the Result of a track with a problem.
    problem_result: str = words.COVERS_WRITE_CANNOT_READ.text
    # 0.9.9: how the page counts that problem (``tool_left_open``; "": only as not checked).
    unread_as: str = ""
    has_cover: bool = False
    record_id: int | None = None
    cover_bytes: int = 0
    fingerprint: str | None = None
    kept: bool = False


@dataclass(frozen=True, slots=True)
class ReviewedCover:
    """A chosen image and the exact embedded rendition seen in a preview."""

    arguments: Mapping[str, Any]
    size: tuple[int, int]
    digest: str
    thumbnail: bytes
    label: str
    anchor: Path | None = None
    selected_size: tuple[int, int] | None = None
    release_url: str | None = None
    lastfm_source: str | None = None
    # Explicit exceptions belong to this choice, never to an album or to a later picture.
    change_kept: frozenset[str] = frozenset()
    same_picture: frozenset[str] = frozenset()
    byte_count: int = 0


_AUDIT_TEXT = {
    label.text: label
    for label in (
        words.COVERS_WRITE_CANNOT_READ,
        words.COVERS_WRITE_SCAN,
        words.COVERS_WRITE_EXACT,
        words.COVERS_WRITE_NEED_ALBUM,
        words.COVERS_WRITE_AMBIGUOUS,
        words.COVERS_WRITE_UNAVAILABLE,
        words.COVERS_WRITE_EMPTY,
        words.COVERS_WRITE_TRACK_ERROR,
        words.COVERS_WRITE_READ_ERROR,
        words.COVERS_WRITE_RECHECK,
        words.COVERS_WRITE_NEVER,
        words.COVERS_WRITE_FILL,
    )
}


def audit_text(source: str) -> str:
    label = _AUDIT_TEXT.get(source)
    return label() if label else source


@dataclass(frozen=True, slots=True)
class _CoverRow(ToolRow):
    """The result column can be translated or edited independently of this finding."""

    up_to_date: bool = False
    # The new cover that this row would get: a tick means this one.
    new_digest: str | None = None
    change_kept: bool = False


def same_picture(row: ToolRow) -> bool:
    return isinstance(row, _CoverRow) and row.up_to_date


def reason_of(row: ToolRow) -> str:
    """Why a track is or is not ticked, or that it waits for the next check."""

    return words.COVER_CARDS_UNSURE() if _unsure(row) else row.why


def _unsure(row: ToolRow) -> bool:
    """A write may have changed the track, and it was not checked since. A track that the check
    itself left out says its own reason instead."""

    return bool(row.left_out) and row.left_out != row.why


def size_words(size: tuple[int, int] | None) -> str:
    return words.LIBRARY_NO_COVER() if size is None else dimensions(*size)


def current_words(track: AuditedCover) -> str:
    if track.problem and not track.has_cover and track.cover_size is None:
        return words.COVER_CARDS_NOT_CHECKED()
    if track.cover_size is None and track.has_cover:
        return words.COVERS_WRITE_UNREADABLE()
    return size_words(track.cover_size)


def _policy_lock(track: AuditedCover, policy: str) -> str | None:
    return cover_policy_lock(
        policy, has_cover=track.has_cover or track.cover_digest is not None, strong=True
    )


def cover_review_row(
    current: AuditedCover,
    new: ReviewedCover | None,
    *,
    keep_larger: bool,
    skip_identical: bool,
    policy: str = "propose",
    keeps_backup: bool = True,
    suggested: bool = False,
) -> ToolRow:
    lock = _policy_lock(current, policy)
    key = normalize_path(current.path)
    protected = current.kept and (new is None or key not in new.change_kept)
    blocked = protected or lock is not None
    larger = bool(
        new
        and current.cover_size
        and keep_larger
        and current.cover_size[0] * current.cover_size[1] > new.size[0] * new.size[1]
    )
    identical = new is not None and current.cover_digest == new.digest
    same = identical and skip_identical
    selectable = bool(new and not current.problem and not blocked and not same)
    if current.problem:
        result, why = audit_text(current.problem_result), audit_text(current.problem)
    elif lock:
        result, why = words.COVERS_WRITE_POLICY(), audit_text(lock)
    elif protected:
        result = why = words.CHOOSER_KEPT()
    elif same:
        result, why = words.TOOLS_BADGE_UP_TO_DATE(), words.COVERS_WRITE_IDENTICAL()
    elif new is None:
        result, why = words.COVERS_WRITE_CHOICE(), words.COVERS_WRITE_CHOOSE()
    elif larger:
        result, why = (
            words.COVERS_WRITE_CHOICE(),
            words.COVER_CARDS_KEEPS(size=size_words(new.size)),
        )
    elif identical:
        # Settings write it all the same. After its write this is another result than the one the
        # person ticked, so it is not ticked again for them.
        result = why = words.COVERS_WRITE_IDENTICAL()
    else:
        result, why = (
            words.COVERS_WRITE_GETS(),
            (
                words.COVERS_WRITE_REPLACES()
                if current.cover_digest
                else words.COVERS_WRITE_MISSING()
            ),
        )
    if selectable and current.trim:
        result += words.COVERS_WRITE_TRIMMED()
        why += words.COVERS_WRITE_TRIM()
    if suggested and selectable:
        why += " " + pages.COVER_SCOPE_ADDED()
    if current.scope_note:
        why += f" {audit_text(current.scope_note)}"
    stopped = blocked and not current.problem
    return _CoverRow(
        normalize_path(current.path),
        (current.album, current.title, current_words(current), result),
        why,
        needs_choice=not blocked and not current.problem and (new is None or larger),
        selectable=selectable,
        starts_unchecked=identical or suggested or bool(new and key in new.same_picture),
        tooltip=why,
        payload=current,
        left_out=why if stopped or current.problem else "",
        unread=bool(current.problem),
        unsolved=stopped,
        up_to_date=same and not current.problem and not blocked,
        new_digest=None if new is None else new.digest,
        change_kept=bool(current.kept and new and key in new.change_kept),
    )


def _picture(data: bytes) -> tuple[tuple[int, int], bytes]:
    decoded = decode_to_fit(data, _THUMBNAIL_SIDE)
    if decoded is None:
        raise ValueError(words.LIBRARY_NO_COVER())
    image, width, height = decoded
    return (width, height), encode_image(image, b"jpeg", 85)


def _absence(path: Path, reached: dict[Path, bool]) -> str:
    """Why a track is not there: it is gone from its folder, or the folder can't be reached.
    ``reached`` keeps the answer for the folder's other tracks. "": the file is there."""

    folder = path.parent
    if folder not in reached:
        reached[folder] = folder.is_dir()
    if not reached[folder]:
        return UNREACHABLE
    return "" if path.is_file() else MISSING


def _audited_track(
    path: Path,
    record: Any,
    track_hint: CoverOnlyTrack | None,
    settings: UserSettings,
    *,
    exact: bool,
    reached: dict[Path, bool] | None = None,
) -> AuditedCover:
    if record is None:
        return AuditedCover(
            path,
            path.stem,
            words.COVERS_WRITE_NO_ALBUM(),
            normalize_path(path),
            problem=words.COVERS_WRITE_SCAN.text,
        )
    track = track_hint or CoverOnlyTrack(
        path, record.title, record.artist, record.album, record.album_artist, record.date
    )
    album = record.album or words.COVERS_WRITE_NO_ALBUM()
    owner = record.album_artist or record.artist
    note = ""
    if exact:
        note = words.COVERS_WRITE_EXACT.text
    elif not record.album or not owner:
        note = words.COVERS_WRITE_NEED_ALBUM.text
    elif looks_like_compilation_title(record.album) or title_is_catalog_identifier(record.album):
        note = words.COVERS_WRITE_AMBIGUOUS.text
    group = (
        normalize_path(path)
        if note
        else f"{album.strip().casefold()}\x1f{str(owner).strip().casefold()}"
    )
    # 0.8.64: today's verdict decides the trim, as the write does. A saved finding from an older
    # audit version is checked again first; a track that cannot be checked is left out below.
    trim = (
        repair_needed(record, TRUNCATED_FINAL_FRAME)
        if settings.truncated_frame_handling == "repair"
        else False
    )
    audited = AuditedCover(
        path,
        track.title or path.stem,
        album,
        group,
        track=track,
        trim=trim is True,
        scope_note=note,
        record_id=record.id,
    )
    unread = partial(replace, audited, unread_as=UNREADABLE)
    try:
        if record.status == "unavailable" or not path.is_file():
            return replace(
                audited,
                problem=words.COVERS_WRITE_UNAVAILABLE.text,
                unread_as=_absence(path, {} if reached is None else reached),
            )
        if not path.stat().st_size:
            return unread(problem=words.COVERS_WRITE_EMPTY.text)
        front = read_media_embedded_front_cover(path)
    except OSError:
        return unread(problem=words.COVERS_WRITE_TRACK_ERROR.text)
    except (ID3WriteError, ValueError):
        return unread(problem=words.COVERS_WRITE_READ_ERROR.text)
    if trim is None:
        audited = replace(
            audited,
            problem=outdated_cover_refusal(path),
            problem_result=words.COVERS_WRITE_RECHECK.text,
        )
    if front is None:
        return audited
    try:
        size, thumbnail = _picture(front.data)
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
        size, thumbnail = None, None
    return replace(
        audited,
        cover_size=size,
        cover_digest=hashlib.sha256(front.data).hexdigest(),
        cover_bytes=len(front.data),
        fingerprint=facts_from_picture(front.data, "").fingerprint if thumbnail else None,
        thumbnail=thumbnail,
        has_cover=True,
    )


@dataclass(frozen=True, slots=True)
class _HeldWrite:
    service: ToolService
    albums: tuple[dict[str, Any], ...]
    synchronize_plex: bool
    # Why each ticked track that is not written was left out, and the tracks of the albums that
    # did not fit into this write: both by row key.
    left_out: Mapping[str, str] = field(default_factory=dict)
    later: tuple[str, ...] = ()
    folder: bool = False
    raise_limits: bool = False
    change_kept: frozenset[str] = frozenset()


def cover_batches(documents: Sequence[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Partition reviewed plans without splitting or rebuilding any confirmation."""
    batches: list[list[dict[str, Any]]] = []
    used = 0
    for doc in documents:
        size = int(doc["cohort_count"])
        if not 0 < size <= _SCOPE_LIMIT:
            raise ValueError(words.COVERS_WRITE_CHANGED())
        if not batches or used + size > _SCOPE_LIMIT:
            batches.append([])
            used = 0
        batches[-1].append(doc)
        used += size
    return batches


def picture_bytes(label: str, count: int) -> str:
    return f"{label} · {cover_size(count, storage=True)}" if count else label


def folder_note(documents: Sequence[Mapping[str, Any]], *, done: bool) -> str:
    notes: list[str] = []
    for doc in documents:
        names = [
            Path(image["path"]).name
            for image in doc.get("companion_images", ())
            if image.get("kind") == "cover_front" and Path(image["path"]).stem.lower() == "folder"
        ]
        if names:
            label = words.COVER_FOLDER_DONE if done else words.COVER_FOLDER_PLAN
            notes.extend(label(name=name) for name in dict.fromkeys(names))
        if doc.get("preserved_original"):
            notes.append(words.COVER_FOLDER_KEEP())
        if not names and not doc.get("preserved_original"):
            notes.append(words.COVER_FOLDER_NONE())
    return " ".join(dict.fromkeys(notes))


class WriteCoverTool:
    """Review each album's own cover and submit only the checked tracks.

    0.9.9: on the redesigned page, with one card for each album (``ui/write_cover_cards.py``)."""

    key = "cover_only"
    page_style = "scope"
    subtitle = words.COVER_CARDS_SUBTITLE.text
    apply_cancel_note = words.COVERS_WRITE_CANCEL_NOTE.text
    name = words.TOOLS_CATALOG_COVER_ONLY_NAME.text
    description = words.COVERS_WRITE_INFO.text
    help_topic = "cover-only"
    columns: tuple[str, ...] = (
        words.FIELD_ALBUM.text,
        words.TRACK.text,
        words.COVERS_WRITE_CURRENT.text,
        words.COVERS_WRITE_RESULT.text,
    )
    column_widths = (178, 188, 160, 172)
    why_column = ""
    noun = "track"
    cancellable = True
    preview_cancellable = True
    preview_progress = True
    resumable = True
    takes_query = True
    has_full_tool = False
    filters: tuple[ToolFilter, ...] = ()

    def __init__(
        self,
        settings: UserSettings,
        service_factory: Callable[[], AutomationService],
        *,
        paths: Sequence[Path] = (),
        anchor: CoverOnlyTrack | None = None,
        prefill: CoverPrefill | None = None,
        cohort: bool = False,
        stand_in: bool = False,
        blocked: Callable[[Sequence[Path]], str | None] | None = None,
        server_file_only: Callable[[], bool] | None = None,
        record_ids: Sequence[int] = (),
        prepared: tuple[AutomationService, dict[str, Any], bytes] | None = None,
        prepared_check: Callable[[], str | None] | None = None,
        written: Callable[[frozenset[int]], None] | None = None,
    ) -> None:
        self.settings = settings
        self.choose_library: Callable[[], None] | None = None
        self.save_cover_settings: Callable[[Mapping[str, object]], str | None] | None = None
        self.open_cover_settings: Callable[[], None] | None = None
        self.cover_activity: Callable[[str], None] | None = None
        self.apply_cancel_note = words.COVERS_WRITE_CANCEL_NOTE()
        self._factory = service_factory
        self._paths = tuple(dict.fromkeys(Path(path) for path in paths))
        self._record_ids = tuple(dict.fromkeys(record_ids))
        self.anchor = anchor
        self.prefill = prefill
        # Review supplies both the anchor and its selected paths. Library supplies only
        # paths, so it always starts with the exact selection, even for one song.
        self._suggest_album = (
            settings.artwork_scope == "album"
            and not (self._record_ids or prepared or cohort)
            and (not self._paths or (anchor is not None and self._paths == (anchor.path,)))
        )
        self.cohort = cohort or self._suggest_album
        self._suggested: set[str] = set()
        self.stand_in = stand_in
        self._blocked = blocked
        self._server_file_only = server_file_only
        self._prepared = prepared
        self._prepared_check = prepared_check
        self._written = written
        self._service: AutomationService | None = None
        self._service_lock = Lock()
        self._active_write_service: ToolService | None = None
        self._scanned: tuple[Path, ...] = ()
        self._facts: dict[str, AuditedCover] = {}
        # Whether each folder of a missing track can be reached, and the chosen songs that the
        # Library no longer has.
        self._reached: dict[Path, bool] = {}
        self._lost = 0
        # The tracks of a write or an Undo that were not read again yet.
        self._stale: set[str] = set()
        self._choices: dict[str, ReviewedCover] = {}
        self._prefills: dict[str, CoverPrefill] = {}
        self._pending_undo: dict[str, tuple[str, Path]] = {}
        self._written_paths: set[Path] = set()
        self._held: _HeldWrite | None = None
        self._parts: list[list[dict[str, Any]]] = []
        self._part = 0
        self._poster_notes: list[str] = []
        # The page's own Cancel names itself in the result; one from Activity does not.
        self._cancel_asked = False
        self._plex_written = False
        # The albums whose choice an Undo took back: their rows change without a read.
        self._forgotten: set[str] = set()
        self._run_id: str | None = None
        self._run_remaining: tuple[Path, ...] = ()
        self._apply_requests: SimpleQueue[str] = SimpleQueue()
        self._initial_groups: set[str] = set()
        self._shared_cover: ReviewedCover | None = None
        self.plex_configured = bool(
            settings.plex_enabled
            and settings.plex_library_key
            and settings.plex_windows_root
            and settings.plex_server_root
            and settings.plex_credential_ref
        )
        # Undo restores files, but it cannot restore a Plex poster.
        self._plex = False
        # A promised full copy must be retained even when history could also restore it.
        self.keeps_backup = settings.backup_strategy == "full_file"
        self.options: tuple[ToolOption, ...] = (
            ToolOption(
                "folder_original",
                words.COVERS_WRITE_ORIGINAL.text,
                words.COVERS_WRITE_ORIGINAL_TIP.text,
                settings.artwork_preserve_capped_originals,
            ),
            ToolOption(
                "all_albums",
                words.COVERS_WRITE_ALL.text,
                words.COVERS_WRITE_ALL_TIP.text,
            ),
        )
        if self.plex_configured:
            self.options += (
                ToolOption(
                    "plex",
                    words.COVERS_WRITE_POSTER.text,
                    words.COVERS_WRITE_POSTER_TIP.text,
                    self._plex,
                ),
            )
        self.start_text = words.COVER_CARDS_START.text
        if not self._selected_count() and self._prepared is None:
            self.start_text = words.COVER_CARDS_START_EMPTY.text
            self.filters = (
                ToolFilter(
                    "path",
                    words.COVERS_WRITE_PATH.text,
                    placeholder=words.COVERS_WRITE_PATH_HINT.text,
                ),
            )
        if not self._record_ids and len(self._paths) <= 1 and self._prepared is None:
            choices = (
                (words.COVER_CARDS_ONLY.text, False),
                (words.COVER_CARDS_INCLUDE.text, True),
            )
            self.filters += (
                ToolFilter(
                    "whole_album",
                    words.COVER_CARDS_READS.text,
                    kind="choice",
                    choices=choices[::-1] if self.cohort else choices,
                    tooltip=words.COVER_CARDS_INCLUDE_TIP.text,
                ),
            )

    def whole_scope(self, _query: Mapping[str, Any]) -> bool:
        return False  # it reads the tracks that were chosen for it

    def build_picture_panel(self, page: ToolRunPage) -> ToolPicturePanel:
        from PySide6.QtWidgets import QLineEdit

        from beatneat.ui.local_choices import Choice, replace_text
        from beatneat.ui.local_suggestions import inventory_picker
        from beatneat.ui.write_cover_cards import CoverCards

        track = page._filter_widgets.get("path")
        if isinstance(track, QLineEdit):

            def select_file(option: Choice) -> None:
                page.set_filter_values({"whole_album": False})
                replace_text(track, option.value)

            inventory_picker(
                track, "path", choose=select_file, sessions=lambda: self.service().session_factory
            )
        return CoverCards(page, self)

    # What the page says -------------------------------------------------------------------------

    def scope_reason(self, query: Mapping[str, Any]) -> str:
        if not self._selected_count() and not self.selected_songs(query) and self._prepared is None:
            return words.COVER_CARDS_START_EMPTY()
        return ""

    def selected_songs(self, query: Mapping[str, Any]) -> tuple[Path, ...]:
        if self._paths:
            return self._paths
        if self.anchor:
            return (self.anchor.path,)
        # Search terms do not identify a file. Browse can still supply several explicit
        # absolute paths. Refuse the whole list if any entry is incomplete.
        paths = tuple(
            dict.fromkeys(
                Path(line) for line in str(query.get("path") or "").splitlines() if line.strip()
            )
        )
        return paths if all(path.is_absolute() and path.name for path in paths) else ()

    def _selected_count(self) -> int:
        return len(self._record_ids) or len(self._paths) or int(self.anchor is not None)

    def scope_text(self, query: Mapping[str, Any]) -> str:
        if selected := self._selected_count():
            return words.COVER_CARDS_SCOPE(n=selected)
        songs = self.selected_songs(query)
        if len(songs) > 1:
            return words.COVER_CARDS_SCOPE(n=len(songs))
        return songs[0].name if songs else words.COVERS_WRITE_NO_SELECTION()

    def found_in(self, rows: Sequence[ToolRow]) -> int:
        """Albums with a track that can get a cover: each has one card and gets one cover."""

        return len({row.payload.group for row in rows if not (row.unread or row.unsolved)})

    def found_text(self, found: int) -> str:
        read = words.COVER_CARDS_TRACKS(n=sum(not fact.problem for fact in self._facts.values()))
        return f"{words.COVER_CARDS_ALBUMS(n=found)} · {read}"

    def _left_open(self) -> dict[str, Any]:
        """The chosen tracks without an answer and those whose cover Settings keep, of the whole
        check so far, for ``AuditOutcome``."""

        facts = self._facts.values()
        why = Counter(fact.unread_as for fact in facts if fact.problem)
        why[MISSING] += self._lost
        kept = sum(not (fact.problem or self.takes_cover(fact)) for fact in facts)
        return {
            "unread": why.total(),
            "unread_reasons": {reason: count for reason, count in why.items() if reason},
            "unsolved": kept,
            "unsolved_reasons": {SETTING: kept},
        }

    def apply_label(self, count: int) -> str:
        return words.COVER_CARDS_APPLY(n=count)

    # What the cards ask -------------------------------------------------------------------------

    def cover_for(self, group: str, *, shared: bool) -> ReviewedCover | None:
        """The new cover of an album, or the one that every album gets."""

        return self._choice(group, shared=shared)

    def prefill_for(self, group: str) -> CoverPrefill | None:
        """The cover a Review decision names for the album, which its sources start with."""

        return self._prefills.get(group)

    def prepared_reason(self) -> str | None:
        """Why no other cover can be chosen: the Assistant prepared this one."""

        return None if self._prepared is None else words.COVERS_WRITE_APPLY_FIRST()

    def takes_cover(self, track: AuditedCover) -> bool:
        """Whether a cover could be written to the track: it can be read, and the Cover field's
        policy lets it change."""

        return not track.problem and _policy_lock(track, self.settings.field_policy_cover) is None

    def full_picture(self, cover: ReviewedCover) -> bytes:
        """The new cover in full size, read again; refused when it is no longer the one shown."""

        if self._prepared is not None:
            return self._prepared[2]
        if cover.anchor is None:
            raise ValueError(words.COVERS_WRITE_CHOOSE_AGAIN())
        preview = self.service().preview_cover_only(
            cover.anchor,
            preserve_capped_original=False,
            _include_review_image=True,
            **cover.arguments,
        )
        if cover.digest != preview.get("payload_sha256"):
            raise ValueError(words.COVERS_WRITE_CHANGED())
        return cast(bytes, preview["_review_image"])

    def service(self) -> AutomationService:
        if self._prepared is not None:
            return self._prepared[0]
        # 0.9.9: the search of one album goes on while another one starts.
        with self._service_lock:
            if self._service is None:
                self._service = self._factory()
            return self._service

    def server_file_only(self) -> bool:
        return self._server_file_only is not None and self._server_file_only()

    def _scope(self, service: AutomationService, query: Mapping[str, Any]) -> tuple[Path, ...]:
        self._suggested.clear()
        if self._record_ids:
            from beatneat.application.album_index import album_tracks

            return tuple(
                Path(track.path)
                for track in album_tracks(service.session_factory, self._record_ids)
            )
        paths = self.selected_songs(query)
        if len(paths) == 1 and query.get("whole_album", self.cohort):
            context = service._cover_only_context(paths[0], None)
            album = service._cover_only_cohort(paths[0], context, "").paths
            if self._suggest_album:
                self._suggested.update(map(normalize_path, album))
                self._suggested.discard(normalize_path(paths[0]))
            return album
        return paths

    @property
    def touches(self) -> tuple[Touch, ...]:
        undo: Touch = "can_undo"
        return ("files", "plex", undo) if self._plex else ("files", undo)

    def _note_plex(self, query: Mapping[str, Any]) -> bool:
        """Whether the poster in Plex is updated too: the box, for the header and the write."""

        self._plex = self.plex_configured and bool(query.get("plex", self._plex))
        return self._plex

    def audit(
        self,
        service: AutomationService,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        offset: int = 0,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        self._note_plex(query or {})
        if offset == 0:
            self._scanned = self._scope(service, query or {})
            self._lost = max(0, len(self._record_ids) - len(self._scanned))
            self._facts.clear()
            self._reached.clear()
            self._stale.clear()
            self.keeps_backup = service._settings().backup_strategy == "full_file"
        paths = self._scanned
        total = len(paths)
        if not paths and not self._lost:
            # Nothing was checked: that is no result to keep.
            raise ValueError(words.COVERS_WRITE_SELECT())
        rows: list[AuditedCover] = []
        with service.session_factory() as session:
            repository = InventoryRepository(session)
            for path in paths[offset:]:
                if is_cancelled():
                    break
                rows.append(self._read_track(repository, path, query or {}))
                progress(offset + len(rows), total, words.COVERS_WRITE_READING())
            rows = self._with_kept(session, rows)
        if rows:
            self._read_initial_choices(rows)
        visible = self._review_rows(
            sorted(rows, key=lambda row: (row.group, row.path.name)),
            shared=bool((query or {}).get("all_albums")),
        )
        read = offset + len(rows)
        facts = self._facts.values()
        albums = len({fact.group for fact in facts if self.takes_cover(fact)})
        tracks = sum(not fact.problem for fact in facts)
        lost = self._lost if read == total else 0
        requested = total + self._lost

        def read_note() -> str:
            if tracks < requested:
                return words.COVER_CARDS_PARTIAL(done=tracks, n=requested)
            return words.COVERS_WRITE_READ()

        return AuditOutcome(
            visible,
            f"{plural(tracks, 'track')} in {plural(albums, 'cover group')}",
            read_note(),
            albums,
            cancelled=read < total,
            next_offset=read,
            read=read + lost,
            total=total + lost,
            display_summary=lambda: (
                words.COVERS_WRITE_AUDIT(tracks=tracks, n=albums),
                read_note(),
            ),
            # Each number is of the whole check so far, also after a pause.
            counts_whole=True,
            **self._left_open(),
        )

    def _with_kept(self, session: Session, tracks: Sequence[AuditedCover]) -> list[AuditedCover]:
        ids = [track.record_id for track in tracks if track.record_id is not None]
        _, kept = cover_decisions(session, ids)
        checked = [replace(track, kept=track.record_id in kept) for track in tracks]
        self._facts.update((normalize_path(track.path), track) for track in checked)
        return checked

    def _read_track(
        self, repository: InventoryRepository, path: Path, query: Mapping[str, Any]
    ) -> AuditedCover:
        """What the check knows of one track, kept for the plan and the cards."""

        key = normalize_path(path)
        item = self._facts[key] = _audited_track(
            path,
            repository.get_by_path(path),
            self.anchor if self.anchor and path == self.anchor.path else None,
            self.settings,
            exact=(
                self.anchor is not None
                and not self._paths
                and not query.get("whole_album", self.cohort)
            ),
            reached=self._reached,
        )
        self._stale.discard(key)
        return item

    def recheck(
        self,
        service: AutomationService,
        keys: Sequence[str],
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        query: Mapping[str, Any] | None = None,
    ) -> Sequence[ToolRow]:
        """The tracks of a write or an Undo, read again. The other tracks of an album whose
        cover was put back are listed from what the check read: it is no longer chosen."""

        options = query or {}
        self.keeps_backup = service._settings().backup_strategy == "full_file"
        self._reached.clear()
        changed = {*keys, *self._stale}
        wanted = [key for key in self._facts if key in changed]
        with service.session_factory() as session:
            repository = InventoryRepository(session)
            for done, key in enumerate(wanted, start=1):
                if is_cancelled():
                    return ()
                self._read_track(repository, self._facts[key].path, options)
                progress(done, len(wanted), words.COVERS_WRITE_READING())
            self._with_kept(session, [self._facts[key] for key in wanted])
        forgotten, self._forgotten = self._forgotten, set()
        listed = [
            fact for key, fact in self._facts.items() if key in changed or fact.group in forgotten
        ]
        return self._review_rows(listed, shared=bool(options.get("all_albums")))

    def _read_initial_choices(self, rows: Sequence[AuditedCover]) -> None:
        from beatneat.ui.reviewer_decisions import cover_decision_prefill

        service = self.service()
        heads = {row.group: row for row in reversed(rows) if not row.problem}
        if (
            self.anchor is not None
            and (
                selected := next(
                    (row for row in rows if row.path == self.anchor.path and not row.problem), None
                )
            )
            is not None
        ):
            heads[selected.group] = selected
        for group, row in heads.items():
            if group in self._initial_groups:
                continue
            self._initial_groups.add(group)
            if self._prepared is not None:
                _, document, image = self._prepared
                self._choices[group] = _reviewed(
                    {}, document, image, row.path, words.COVERS_WRITE_REVIEWED()
                )
                continue
            prefill = self.prefill if self.anchor and row.path == self.anchor.path else None
            if prefill is None:
                try:
                    prefill = cover_decision_prefill(service.session_factory, row.path)
                except OSError:
                    continue
            if prefill is None or prefill.source == "keep_current":
                continue
            if self.server_file_only() and prefill.source != "file":
                continue
            self._prefills[group] = prefill
            arguments = {
                "image_path": prefill.image_path,
                "image_url": prefill.image_url,
                "sha256": prefill.sha256,
                "representative_kind": prefill.representative_kind,
                "allow_small": prefill.allow_small,
            }
            if prefill.source == "url":
                store = service._reviewed_cover_store()
                if store is None or not prefill.sha256 or not store.has_pin(prefill.sha256):
                    continue
                arguments["image_url"] = None
            try:
                self._choices[group] = self.review_choice(
                    row.path, arguments, words.COVERS_WRITE_REVIEWED()
                )
            except (OSError, ValueError):
                continue

    def review_choice(self, path: Path, arguments: Mapping[str, Any], label: str) -> ReviewedCover:
        if self.server_file_only() and not _is_file_choice(arguments):
            raise ValueError(words.COVERS_WRITE_SERVER())
        # Discovery values select an image. They do not widen the album scope at execution.
        document = self.service().preview_cover_only(
            path, preserve_capped_original=False, _include_review_image=True, **arguments
        )
        binding = document.get("reviewer_image") or {}
        pinned = dict(arguments)
        if binding.get("sha256") and (pinned.get("image_path") or pinned.get("image_url")):
            pinned["sha256"] = binding["sha256"]
        return _reviewed(pinned, document, document["_review_image"], path, label)

    def _choice(self, group: str, *, shared: bool) -> ReviewedCover | None:
        return self._shared_cover if shared and self._shared_cover else self._choices.get(group)

    def assign(self, group: str, cover: ReviewedCover, *, shared: bool) -> None:
        self._choices[group] = cover
        if shared:
            self._shared_cover = cover

    def withdraw(self, group: str, *, shared: bool) -> None:
        self._choices.pop(group, None)
        if shared:
            self._shared_cover = None

    def _review_rows(self, facts: Sequence[AuditedCover], *, shared: bool) -> tuple[ToolRow, ...]:
        return tuple(
            cover_review_row(
                row,
                self._choice(row.group, shared=shared),
                keep_larger=self.settings.cover_write_keep_larger_existing,
                skip_identical=self.settings.cover_write_skip_identical,
                policy=self.settings.field_policy_cover,
                keeps_backup=self.keeps_backup,
                suggested=bool(self._suggested) and normalize_path(row.path) in self._suggested,
            )
            for row in facts
        )

    def adjust_rows(self, rows: Sequence[ToolRow], query: Mapping[str, Any]) -> tuple[ToolRow, ...]:
        """The rows with the covers chosen now. A track that a write may have changed stays left
        out until it is checked again."""

        self._note_plex(query)
        checked = iter(
            self._review_rows(
                [row.payload for row in rows if not _unsure(row)],
                shared=bool(query.get("all_albums")),
            )
        )
        return tuple(row if _unsure(row) else next(checked) for row in rows)

    def row_paths(self, row: ToolRow) -> tuple[Path, ...]:
        return (row.payload.path,)

    @staticmethod
    def proposal(row: ToolRow) -> object:
        """What a tick on this row means: this cover, in place of the one the track has."""

        return row.payload, row.new_digest if isinstance(row, _CoverRow) else None

    def write_blocker(self, paths: Sequence[Path]) -> str | None:
        return None if self._blocked is None else self._blocked(paths)

    def undo_paths(self) -> tuple[Path, ...]:
        return tuple(path for _, path in self._pending_undo.values())

    def preview(
        self,
        service: ToolService,
        rows: Sequence[ToolRow],
        *,
        query: Mapping[str, Any] | None = None,
        is_cancelled: Callable[[], bool] = lambda: False,
        progress: Progress = lambda _done, _total, _text: None,
    ) -> PreviewOutcome:
        remote = isinstance(service, ToolServerService)
        if not remote:
            service = self.service()
        elif self._server_file_only is None or self._prepared is not None:
            raise ValueError(words.COVERS_WRITE_READ_ONLY())
        query = query or {}
        shared = bool(query.get("all_albums"))
        grouped: dict[str, list[Path]] = defaultdict(list)
        left_out: dict[str, str] = {}
        if self._prepared is None:
            rows, left_out = self._as_shown(rows)
        shown: dict[str, ToolRow] = {row.key: row for row in rows}
        for row in rows:
            grouped[row.payload.group].append(row.payload.path)
        documents: list[dict[str, Any]] = []
        later: tuple[str, ...] = ()
        if self._prepared is not None:
            self._require_prepared()
            _, document, _ = self._prepared
            expected = set(map(Path, document["cohort_paths"]))
            selected = {path for group in grouped.values() for path in group}
            if expected != selected:
                return PreviewOutcome(None, 0, words.COVERS_WRITE_ASSISTANT())
            documents = [document]
        else:
            if remote:
                for group in grouped:
                    choice = self._choice(group, shared=shared)
                    if (
                        choice is None
                        or not _is_file_choice(choice.arguments)
                        or not (choice.arguments.get("sha256"))
                    ):
                        raise ValueError(words.COVERS_WRITE_SERVER())
            waiting = [
                (group, songs[start : start + _SCOPE_LIMIT])
                for group, songs in grouped.items()
                for start in range(0, len(songs), _SCOPE_LIMIT)
            ]
            for done, (group, paths) in enumerate(waiting):
                if is_cancelled():
                    break
                progress(done, len(waiting), words.COVERS_WRITE_VALIDATING())
                choice = self._choice(group, shared=shared)
                try:
                    document = self._plan_album(service, choice, group, paths, shown, query)
                except PlanEnded as ended:
                    return PreviewOutcome(None, 0, str(ended))
                except (OSError, RuntimeError, ValueError) as error:
                    if not album_refused(error):
                        raise
                    album = shown[normalize_path(paths[0])].payload.album
                    refused = words.COVER_CARDS_LEFT_ALBUM(album=album, reason=refusal_words(error))
                    left_out.update((normalize_path(path), refused) for path in paths)
                    continue
                left_out.update(_skipped(document, paths))
                if not document.get("confirmation_id"):
                    continue
                documents.append(document)
                if gone := plans_let_go(service, documents):
                    # What was planned first can't be written any more: it waits, still ticked,
                    # with the albums that were not planned.
                    if gone == len(documents):
                        raise ValueError(words.COVERS_WRITE_CACHE())
                    left = [path for plan in documents[:gone] for path in plan["cohort_paths"]]
                    left += [path for _group, paths in waiting[done + 1 :] for path in paths]
                    later = tuple(normalize_path(Path(path)) for path in left)
                    del documents[:gone]
                    break
        count = sum(int(doc["cohort_count"]) for doc in documents)
        excluded = list(dict.fromkeys(left_out.values()))
        if left_out:
            excluded.insert(0, words.COVER_CARDS_LEFT_OUT(n=len(left_out)))
        if not count:
            again = (*excluded[:4], words.COVER_LEFT_CHECK_AGAIN())
            message = " ".join(again) if left_out else words.COVERS_WRITE_NONE()
            return PreviewOutcome(None, 0, message, lines=tuple(excluded))
        if later:
            excluded.insert(0, words.COVER_CARDS_BATCH(n=len(later)))
        plex = self._note_plex(query)
        if plex:
            also = words.COVER_PLEX_ALSO
            excluded.insert(0, also(n=len(documents)))
        room = run_capacity.cover_allowance(
            documents,
            getattr(self.settings, "recovery_limit_mode", "both"),
            getattr(self.settings, "full_auto_recovery_response", "current"),
        )
        spec = run_capacity.recovery_question(
            _confirmation(documents, count, shown), {"raise_limits": room}
        )
        folder = bool(query.get("folder_original")) and self._prepared is None
        if folder:
            spec = replace(spec, summary=f"{spec.summary} {folder_note(documents, done=False)}")
        spec = replace(spec, problems=tuple(dict.fromkeys((*excluded, *spec.problems))))
        return PreviewOutcome(
            spec,
            count,
            words.COVERS_WRITE_READY(n=count),
            _HeldWrite(
                service,
                tuple(documents),
                plex,
                left_out,
                later,
                folder,
                bool(room),
                frozenset(
                    row.key for row in rows if isinstance(row, _CoverRow) and row.change_kept
                ),
            ),
            (*excluded, *(f"{row.track} · {row.field} · {row.after}" for row in spec.rows)),
        )

    def _as_shown(self, rows: Sequence[ToolRow]) -> tuple[list[ToolRow], dict[str, str]]:
        """The ticked tracks that still are as the check showed them, and why each other one (by
        its key) is left out: the person compared the new cover with the one it had then."""

        with self.service().session_factory() as session:
            repository = InventoryRepository(session)
            records = [repository.get_by_path(row.payload.path) for row in rows]
            _, protected = cover_decisions(session, [r.id for r in records if r is not None])
            repairs = self.settings.truncated_frame_handling == "repair"
            # None: the track left the inventory, or its audio must be checked again first.
            trims = [
                None if record is None else repairs and repair_needed(record, TRUNCATED_FINAL_FRAME)
                for record in records
            ]

        def look(row: ToolRow, trim: bool | None, protected_now: bool) -> Message | None:
            track: AuditedCover = row.payload
            if (protected_now or track.kept) and (
                not isinstance(row, _CoverRow) or not row.change_kept
            ):
                return words.COVER_CARDS_LEFT_CHANGED
            try:
                front = read_media_embedded_front_cover(track.path)
            except (OSError, ID3WriteError, ValueError):
                return words.COVER_CARDS_LEFT_UNREAD
            digest = None if front is None else hashlib.sha256(front.data).hexdigest()
            same = digest == track.cover_digest and trim == track.trim
            return None if same else words.COVER_CARDS_LEFT_CHANGED

        with ThreadPoolExecutor(max_workers=8, thread_name_prefix="cover-as-shown") as pool:
            reasons = list(
                pool.map(look, rows, trims, [r is not None and r.id in protected for r in records])
            )
        kept = [row for row, reason in zip(rows, reasons, strict=True) if reason is None]
        left = {
            row.key: reason(track=row.payload.path.name)
            for row, reason in zip(rows, reasons, strict=True)
            if reason is not None
        }
        return kept, left

    def _plan_album(
        self,
        service: ToolService,
        choice: ReviewedCover | None,
        group: str,
        paths: Sequence[Path],
        shown: Mapping[str, ToolRow],
        query: Mapping[str, Any],
    ) -> dict[str, Any]:
        """The plan of one album's ticked tracks. Refused without a checked cover, and when it
        would do more than the card showed: another picture, a larger cover replaced, a trim, or
        no Undo."""

        if choice is None or choice.anchor is None:
            raise ValueError(words.COVERS_WRITE_CHANGED())
        local_anchor = (
            choice.anchor if self._facts[normalize_path(choice.anchor)].group == group else paths[0]
        )
        arguments = dict(choice.arguments)
        if local_anchor not in paths and _is_file_choice(arguments):
            local_anchor = paths[0]
        if local_anchor != choice.anchor and "provider_key" in arguments:
            if choice.release_url is None:
                raise ValueError(words.COVERS_WRITE_SEPARATELY())
            arguments = {"image_url": choice.release_url}
        if (len(paths) > 1 or local_anchor not in paths) and arguments.get("reviewer_values"):
            # The choice's alternate search labels identify the image and may differ
            # from the current tags. Reviewed image URLs keep the original tag scope.
            if choice.release_url is None:
                raise ValueError(words.COVERS_WRITE_URL())
            arguments = {"image_url": choice.release_url}
        if len(paths) > ONE_REQUEST_TRACKS:
            arguments.update(as_run(service))
        document = finished_plan(
            service.preview_cover_only(
                local_anchor,
                scope="cohort" if len(paths) > 1 or local_anchor not in paths else "exact",
                paths=tuple(paths),
                preserve_capped_original=bool(query.get("folder_original")),
                replace_larger_existing=True,
                **arguments,
            )
        )
        if document.get("payload_sha256") != choice.digest:
            raise ValueError(words.COVERS_WRITE_CHANGED())
        for cover in document.get("replacing_larger_covers", ()):
            row = shown[normalize_path(Path(cover["path"]))]
            size = row.payload.cover_size if row.needs_choice else None
            if self.settings.cover_write_keep_larger_existing and size != (
                cover["width"],
                cover["height"],
            ):
                raise ValueError(words.COVER_CARDS_LEFT_LARGER())
        trims = document.get("source_trim_paths", ())
        if any(not shown[normalize_path(Path(path))].payload.trim for path in trims):
            raise ValueError(words.COVER_CARDS_LEFT_TRIM())
        if self.keeps_backup and not document.get("backup_retained", True):
            raise ValueError(words.COVER_CARDS_LEFT_NO_UNDO())
        # Display metadata only. Execution uses the service's original confirmation id.
        source = (
            Path(str(arguments["image_path"])).name if arguments.get("image_path") else choice.label
        )
        return {**document, "_cover_source": source}

    def apply(
        self, service: ToolService, preview: PreviewOutcome, progress: Progress
    ) -> ApplyOutcome:
        self._require_prepared()
        held: _HeldWrite = preview.context
        if not isinstance(held.service, ToolServerService):
            if not held.service.derived_writes_allowed():
                raise ValueError(words.COVERS_WRITE_WRITER())
            held.service.operation_runs.background = True
        self._active_write_service = held.service
        self._held = held
        self._plex_written = self._cancel_asked = False
        self._pending_undo = {}
        self._written_paths.clear()
        self._run_remaining = tuple(
            Path(path) for document in held.albums for path in document["cohort_paths"]
        )
        self._stale.update(map(normalize_path, self._run_remaining))
        self._selection_id = uuid4().hex
        self._parts = cover_batches(held.albums)
        self._part = 0
        self._poster_notes.clear()
        return self._wait_for_apply(held, self._submit_part(held), progress)

    def _submit_part(self, held: _HeldWrite) -> dict[str, Any]:
        # A decision made while the confirmation was open takes precedence over the plan.
        if self._prepared is None:
            with self.service().session_factory() as session:
                repository = InventoryRepository(session)
                ids = [
                    record.id
                    for document in self._parts[self._part]
                    for path in document["cohort_paths"]
                    if normalize_path(Path(path)) not in held.change_kept
                    and (record := repository.get_by_path(Path(path))) is not None
                ]
                if cover_decisions(session, ids)[1]:
                    raise ValueError(words.COVERS_WRITE_CHANGED())
        run = start_cover_batch(
            held.service,
            [
                {"path": document["source"], "confirmation_id": document["confirmation_id"]}
                for document in self._parts[self._part]
            ],
            synchronize_plex=held.synchronize_plex,
            selection_id=self._selection_id,
            transport="desktop",
            **({"raise_limits": True} if held.raise_limits else {}),
        )
        self._run_id = str(run["run_id"])
        return run

    def apply_control(self, action: str) -> None:
        self._cancel_asked = self._cancel_asked or action == "cancel"
        self._apply_requests.put(action)

    def cancel_apply(self) -> str:
        """Discard the saved position and leave completed covers in place."""

        if self._run_id is None:
            return words.COVERS_WRITE_NO_PAUSE()
        service = self._active_write_service or self.service()
        service.cancel_operation_run(self._run_id)
        self._run_remaining = ()
        self._run_id = None
        return self._cancelled_words()

    def _cancelled_words(self) -> str:
        """A write that was cancelled: what is written stays, or nothing was."""

        written = len(self._written_paths)
        if not written:
            return words.COVER_RUN_CANCELLED()
        kept = words.COVERS_WRITE_SO_FAR(count=written)
        kept += cover_backup_note(written, len(self._pending_undo))
        return words.COVERS_WRITE_CANCELLED(kept=kept)

    def on_applied(self, outcome: ApplyOutcome) -> None:
        if self._written is None or not outcome.count:
            return
        record_ids = frozenset(
            item.record_id
            for path in self._written_paths
            if (item := self._facts.get(normalize_path(path))) is not None
            and item.record_id is not None
        )
        self._written(record_ids)

    def continue_paths(self) -> tuple[Path, ...]:
        return self._run_remaining

    def continue_apply(self, service: ToolService, progress: Progress) -> ApplyOutcome:
        held = self._held
        if (
            held is None
            or self._run_id is None
            or (
                not isinstance(held.service, ToolServerService)
                and not held.service.derived_writes_allowed()
            )
        ):
            raise ValueError(words.COVERS_WRITE_CONTINUE())
        run = continue_run(held.service, self._run_id)
        return self._wait_for_apply(held, run, progress)

    def _wait_for_apply(
        self, held: _HeldWrite, run: dict[str, Any], progress: Progress
    ) -> ApplyOutcome:
        # Keep the Undo receipts of earlier parts even if a later part is refused.
        total = len(self._run_remaining)
        while True:
            part = self._parts[self._part]
            offset = sum(
                int(d["cohort_count"]) for batch in self._parts[: self._part] for d in batch
            )

            def report(done: int, _total: int, label: str, base: int = offset) -> None:
                progress(base + done, total, label)

            try:
                run = wait_for_cover_run(held.service, run, self._apply_requests, report)
            except (OSError, RuntimeError, ValueError) as error:
                if not self._part:
                    raise
                run = {"status": "failed", "error": {"message": str(error)}}
            result = run.get("result") or {}
            if result.get("refused") and not isinstance(held.service, ToolServerService):
                from beatneat.application.external_edits import collect_run_edits

                collect_run_edits(
                    held.service.session_factory,
                    result["refused"],
                    {Path(path) for doc in part for path in doc["cohort_paths"]},
                )
            receipts = result.get("receipts", ())
            for receipt in receipts:
                path = Path(receipt["source_path"])
                self._written_paths.add(path)
                operation = str(receipt["operation_id"])
                self._pending_undo[operation] = (operation, path)
            if held.synchronize_plex and receipts:
                self._plex_written |= plex_changed(result)
                if run["status"] != "paused":
                    self._poster_notes.append(plex_words(result))
            reached = not_reached(run, [len(doc["cohort_paths"]) for doc in part])
            if (
                run["status"] != "completed"
                or run.get("error")
                or result.get("problems")
                or len(receipts) != sum(len(doc["cohort_paths"]) for doc in part)
                or self._part + 1 == len(self._parts)
            ):
                break
            progress(len(self._written_paths), total, words.COVERS_WRITE_WRITING())
            if self._cancel_asked:
                break
            self._part += 1
            try:
                run = self._submit_part(held)
            except (OSError, RuntimeError, ValueError) as error:
                part, reached = self._parts[self._part], 0
                run = {"status": "failed", "error": {"message": str(error)}}
                break
        written = len(self._written_paths)
        paused = run["status"] == "paused"
        if run["status"] == "cancelled" and not self._cancel_asked:
            message = self._cancelled_words()  # cancelled in Activity
        elif run["status"] == "cancelled" and not written:
            message = words.COVER_RUN_NOTHING()  # the page puts "Cancelled" before it
        else:
            message = (words.COVERS_WRITE_PAUSED if paused else words.COVERS_WRITE_WROTE)(n=written)
            if len(self._pending_undo) < written:
                message += " " + cover_backup_note(written, len(self._pending_undo))
        if held.folder:
            complete = written == sum(int(doc["cohort_count"]) for doc in held.albums)
            message += " " + (
                folder_note(held.albums, done=True)
                if complete and not result.get("problems")
                else words.COVER_FOLDER_CHECK()
            )
        if held.synchronize_plex and written:
            message += " " + " ".join(self._poster_notes or [plex_words(result)])
        unreached = part[reached:] + [
            doc for batch in self._parts[self._part + 1 :] for doc in batch
        ]
        waiting = [path for document in unreached for path in document["cohort_paths"]]
        problems = list(result.get("problems", ()))
        if run.get("error"):
            problems.append(str(run["error"].get("message")))
        if not paused:
            self._run_remaining = ()
            self._run_id = None
        return ApplyOutcome(
            message,
            next(iter(self._pending_undo), None),
            written,
            tuple(problems),
            paused=paused,
            written=tuple(map(normalize_path, self._written_paths)),
            left_out=held.left_out,
            not_reached=(*held.later, *(normalize_path(Path(path)) for path in waiting)),
        )

    def undo(self, service: ToolService, operation_id: str) -> ActionOutcome:
        service = self._active_write_service or service
        if not isinstance(service, ToolServerService) and not service.derived_writes_allowed():
            raise ValueError(words.COVERS_WRITE_RECEIPT())
        restored = 0
        errors: list[str] = []
        for key, (operation, path) in reversed(tuple(self._pending_undo.items())):
            self._stale.add(normalize_path(path))
            try:
                service.undo_artwork(operation)
            except (OSError, RuntimeError, ValueError) as exc:
                errors.append(f"{path.name}: {exc}")
                if no_answer(exc):
                    break
            else:
                del self._pending_undo[key]
                self._forget_cover(path)
                restored += 1
        message = (
            words.COVERS_WRITE_RESTORED_TRACKS(n=restored)
            if restored or not errors
            else words.COVER_CARDS_NONE_RESTORED()
        )
        if restored and self._plex_written:
            message += " " + words.COVER_PLEX_AFTER_UNDO()
        # Undo stays for the tracks that are not back yet.
        return ActionOutcome(
            " ".join((message, *errors[:3])), lines=tuple(errors), keep_undo=bool(errors)
        )

    def undone_elsewhere(self, _undo: str, operations: Collection[str]) -> bool:
        """Activity put these covers back. True: this page's Undo has some left."""

        for operation in operations:
            if (written := self._pending_undo.pop(operation, None)) is not None:
                self._stale.add(normalize_path(written[1]))
                self._forget_cover(written[1])
        return bool(self._pending_undo)

    def _forget_cover(self, path: Path) -> None:
        """An album whose cover was put back waits for a new choice: the cover the person took
        back must not come ticked for the next write."""

        if (fact := self._facts.get(normalize_path(path))) is not None:
            self._choices.pop(fact.group, None)
            self._forgotten.add(fact.group)
        if self._shared_cover is not None:
            self._shared_cover = None
            self._forgotten.update(fact.group for fact in self._facts.values())

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        spec = cover_undo_spec(len(self._pending_undo))
        albums = dict.fromkeys(
            fact.album
            for _, path in self._pending_undo.values()
            if (fact := self._facts.get(normalize_path(path))) is not None
        )
        return replace(spec, scope=" · ".join(albums)) if albums else spec

    def _require_prepared(self) -> None:
        if self._prepared_check is not None and (reason := self._prepared_check()) is not None:
            raise ValueError(reason)

    def choose(self, service: AutomationService, row: ToolRow, value: str) -> str:
        return ""


def _is_file_choice(arguments: Mapping[str, Any]) -> bool:
    return (
        bool(arguments.get("image_path"))
        and not arguments.get("image_url")
        and set(arguments)
        <= {"image_path", "image_url", "sha256", "representative_kind", "allow_small"}
    )


def _reviewed(
    arguments: Mapping[str, Any], document: Mapping[str, Any], image: bytes, path: Path, label: str
) -> ReviewedCover:
    size, thumbnail = _picture(image)
    return ReviewedCover(
        arguments,
        size,
        str(document.get("payload_sha256") or hashlib.sha256(image).hexdigest()),
        thumbnail,
        label,
        path,
        (
            int(document.get("selected_width") or size[0]),
            int(document.get("selected_height") or size[1]),
        ),
        document.get("_review_source_url"),
        preview_source(document),
        byte_count=len(image),
    )


def _skipped(document: Mapping[str, Any], paths: Sequence[Path]) -> dict[str, str]:
    """Why the plan of an album leaves some of its ticked tracks out, by row key."""

    planned = set(map(normalize_path, map(Path, document.get("cohort_paths") or ())))
    if not document.get("confirmation_id"):
        planned = set()
    told = {
        normalize_path(Path(entry["path"])): notice
        for entry in entries(document.get("skipped_covers"))
        for notice in unreadable_cover_notices({"skipped_covers": [entry]})
    }
    return {
        key: told.get(key) or words.COVERS_WRITE_IDENTICAL()
        for key in map(normalize_path, paths)
        if key not in planned
    }


def _confirmation(
    documents: Sequence[dict[str, Any]], count: int, shown: Mapping[str, ToolRow]
) -> WriteConfirmationSpec:
    """The question before the write. Each track is named with the cover that it has now."""

    retained = sum(
        int(doc["cohort_count"]) for doc in documents if doc.get("backup_retained", True)
    )
    # What can't be undone is said in view, not only under How this is done.
    specs = tuple(
        replace(
            spec,
            can_undo=True,
            rows=_with_current(document, spec.rows, shown),
            scope=" · ".join(
                filter(
                    None,
                    (
                        shown[normalize_path(Path(document["cohort_paths"][0]))].payload.album,
                        document.get("cohort_artist"),
                        document.get("_cover_source"),
                    ),
                )
            )
            or spec.scope,
        )
        for document in documents
        for spec in (cover_write_spec(document),)
    )
    if len(specs) == 1:
        return specs[0]
    rows = tuple(
        replace(
            row,
            track=f"{spec.scope} · {row.track}",
        )
        for spec in specs
        for row in spec.rows
    )
    credit = specs[0].credit
    for document, spec in zip(documents[1:], specs[1:], strict=True):
        if spec.credit is not None and preview_source(document) is not None:
            if credit is None:
                credit = spec.credit
            else:
                credit = replace(
                    credit, links=tuple(dict.fromkeys((*credit.links, *spec.credit.links)))
                )
    return replace(
        specs[0],
        credit=credit,
        title=words.COVERS_WRITE_TITLE(n=count),
        summary=words.COVERS_WRITE_SUMMARY(),
        reversibility=cover_backup_note(count, retained),
        rows=rows,
        scope=words.COVER_CARDS_ALBUMS(
            n=len(
                {shown[normalize_path(Path(d["cohort_paths"][0]))].payload.group for d in documents}
            )
        ),
        confirm_label=words.COVERS_WRITE_TITLE(n=count),
        problems=tuple(problem for spec in specs for problem in spec.problems),
    )


def _with_current(
    document: Mapping[str, Any], rows: Sequence[ChangeRow], shown: Mapping[str, ToolRow]
) -> tuple[ChangeRow, ...]:
    """The question's rows of one album: its tracks first, then the images beside them."""

    tracks = [shown.get(normalize_path(Path(path))) for path in document["cohort_paths"]]
    named = (
        row
        if track is None
        else replace(
            row,
            before=picture_bytes(current_words(track.payload), track.payload.cover_bytes),
            after=picture_bytes(row.after or "", int(document.get("byte_count") or 0)),
        )
        for row, track in zip(rows, tracks, strict=False)
    )
    return (*named, *rows[len(tracks) :])
