"""A read-only review of current covers, followed by exact artwork transactions."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from io import BytesIO
from pathlib import Path
from queue import SimpleQueue
from typing import TYPE_CHECKING, Any

from PIL import Image, UnidentifiedImageError
from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Slot
from PySide6.QtGui import QCloseEvent, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.field_policies import cover_policy_lock
from beatneat.application.release_policy import (
    looks_like_compilation_title,
    title_is_catalog_identifier,
)
from beatneat.application.truncated_frame_repair import TRUNCATED_FINAL_FRAME
from beatneat.application.write_readiness import outdated_cover_refusal, repair_needed
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.config import UserSettings
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.repositories import InventoryRepository
from beatneat.messages import display_number
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import report_blocker, set_action_blocker
from beatneat.ui.cover_only_dialog import (
    CoverOnlyTrack,
    CoverPrefill,
    CoverSourcePicker,
    cover_backup_note,
    cover_undo_spec,
    cover_write_spec,
    scaled_pixmap,
    unreadable_cover_notices,
)
from beatneat.ui.cover_only_run import wait_for_cover_run
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.image_decode import decode_image
from beatneat.ui.lastfm_cover_credit import LastFmCoverCredit, preview_source
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.thread_lifetime import DestructionGuard, release_threads_before_destruction
from beatneat.ui.tool_run import (
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolFilter,
    ToolOption,
    ToolPicturePanel,
    ToolRow,
    ToolRunPage,
)
from beatneat.ui.tool_server_service import ToolServerService, ToolService
from beatneat.ui.write_confirmation import WriteConfirmationSpec

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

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
    has_cover: bool = False
    record_id: int | None = None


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


def _audit_text(source: str) -> str:
    label = _AUDIT_TEXT.get(source)
    return label() if label else source


@dataclass(frozen=True, slots=True)
class _CoverRow(ToolRow):
    """The result column can be translated or edited independently of this finding."""

    up_to_date: bool = False


def _same_picture(row: ToolRow) -> bool:
    return isinstance(row, _CoverRow) and row.up_to_date


def _size_words(size: tuple[int, int] | None) -> str:
    return (
        words.LIBRARY_NO_COVER()
        if size is None
        else f"{display_number(size[0])} \u00d7 {display_number(size[1])} px"
    )


def _current_words(track: AuditedCover) -> str:
    if track.cover_size is None and track.has_cover:
        return words.COVERS_WRITE_UNREADABLE()
    return _size_words(track.cover_size)


def cover_review_row(
    current: AuditedCover,
    new: ReviewedCover | None,
    *,
    keep_larger: bool,
    skip_identical: bool,
    policy: str = "propose",
) -> ToolRow:
    lock = cover_policy_lock(
        policy, has_cover=current.has_cover or current.cover_digest is not None, strong=True
    )
    larger = bool(
        new
        and current.cover_size
        and keep_larger
        and current.cover_size[0] * current.cover_size[1] > new.size[0] * new.size[1]
    )
    same = new is not None and skip_identical and current.cover_digest == new.digest
    selectable = bool(new and not current.problem and lock is None and not same)
    if current.problem:
        result, why = _audit_text(current.problem_result), _audit_text(current.problem)
    elif lock:
        result, why = words.COVERS_WRITE_POLICY(), _audit_text(lock)
    elif same:
        result, why = words.TOOLS_BADGE_UP_TO_DATE(), words.COVERS_WRITE_IDENTICAL()
    elif new is None:
        result, why = words.COVERS_WRITE_CHOICE(), words.COVERS_WRITE_CHOOSE()
    elif larger:
        result, why = (
            words.COVERS_WRITE_CHOICE(),
            words.COVERS_WRITE_LARGER(
                new=_size_words(new.size), current=_size_words(current.cover_size)
            ),
        )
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
    if current.scope_note:
        why += f" {_audit_text(current.scope_note)}"
    return _CoverRow(
        normalize_path(current.path),
        (current.album, current.title, _current_words(current), result),
        why,
        needs_choice=not lock and not current.problem and (new is None or larger),
        selectable=selectable,
        tooltip=why,
        payload=current,
        up_to_date=same and not current.problem and lock is None,
    )


def _picture(data: bytes) -> tuple[tuple[int, int], bytes]:
    with Image.open(BytesIO(data)) as image:
        dimensions = image.size
        image.thumbnail((_THUMBNAIL_SIDE, _THUMBNAIL_SIDE))
        with BytesIO() as buffer:
            image.convert("RGB").save(buffer, format="JPEG", quality=85)
            return dimensions, buffer.getvalue()


def _audited_track(
    path: Path,
    record: Any,
    track_hint: CoverOnlyTrack | None,
    settings: UserSettings,
    *,
    exact: bool,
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
    if record.status == "unavailable":
        return replace(audited, problem=words.COVERS_WRITE_UNAVAILABLE.text)
    try:
        if not path.is_file():
            return replace(audited, problem=words.COVERS_WRITE_UNAVAILABLE.text)
        if not path.stat().st_size:
            return replace(audited, problem=words.COVERS_WRITE_EMPTY.text)
        front = read_media_embedded_front_cover(path)
    except OSError:
        return replace(audited, problem=words.COVERS_WRITE_TRACK_ERROR.text)
    except (ID3WriteError, ValueError):
        return replace(audited, problem=words.COVERS_WRITE_READ_ERROR.text)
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
        thumbnail=thumbnail,
        has_cover=True,
    )


@dataclass(frozen=True, slots=True)
class _HeldWrite:
    service: ToolService
    albums: tuple[dict[str, Any], ...]
    synchronize_plex: bool


class WriteCoverTool:
    """Review each album's own cover and submit only the checked tracks."""

    key = "cover_only"
    apply_cancel_note = words.COVERS_WRITE_CANCEL_NOTE.text
    apply_text = words.COVERS_WRITE_WRITE_BUTTON.text
    undo_text = words.TOOL_RUN_UNDO_BUTTON.text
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
    stretch_why = True
    why_column = words.TOOL_ADAPTER_WHY.text
    noun = "track"
    cancellable = True
    resumable = True
    takes_query = True
    has_full_tool = False
    show_undo = True
    show_footnote = False
    sticky_footer = True
    filters: tuple[ToolFilter, ...] = (
        ToolFilter(
            "show",
            words.LIBRARY_SHOW.text,
            kind="choice",
            live=True,
            choices=(
                (words.HOME_ALL.text, ""),
                (words.COVERS_WRITE_GETS.text, "new"),
                (words.TOOLS_BADGE_UP_TO_DATE.text, "same"),
                (words.COVERS_WRITE_CHOICE.text, "choice"),
                (words.COVERS_WRITE_KEPT.text, "kept"),
            ),
            match=lambda row, value: (
                row.needs_choice
                if value == "choice"
                else _same_picture(row)
                if value == "same"
                else row.selectable and not row.needs_choice
                if value == "new"
                else not row.selectable and not row.needs_choice and not _same_picture(row)
            ),
        ),
    )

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
        self.apply_text = words.COVERS_WRITE_WRITE_BUTTON()
        self.undo_text = words.TOOL_RUN_UNDO_BUTTON()
        self.apply_cancel_note = words.COVERS_WRITE_CANCEL_NOTE()
        self._factory = service_factory
        self._paths = tuple(dict.fromkeys(Path(path) for path in paths))
        self._record_ids = tuple(dict.fromkeys(record_ids))
        self.anchor = anchor
        self.prefill = prefill
        self.cohort = cohort
        self.stand_in = stand_in
        self._blocked = blocked
        self._server_file_only = server_file_only
        self._prepared = prepared
        self._prepared_check = prepared_check
        self._written = written
        self._service: AutomationService | None = None
        self._active_write_service: ToolService | None = None
        self._scanned: tuple[Path, ...] = ()
        self._facts: dict[str, AuditedCover] = {}
        self._choices: dict[str, ReviewedCover] = {}
        self._prefills: dict[str, CoverPrefill] = {}
        self._pending_undo: dict[str, tuple[str, Path]] = {}
        self._written_paths: set[Path] = set()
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
                    "plex", words.COVERS_WRITE_POSTER.text, words.COVERS_WRITE_POSTER_TIP.text, True
                ),
            )
        if not self._record_ids and len(self._paths) <= 1 and self._prepared is None:
            self.options += (
                ToolOption(
                    "whole_album",
                    words.COVERS_WRITE_INCLUDE.text,
                    words.COVERS_WRITE_INCLUDE_TIP.text,
                    cohort,
                ),
            )
        if not self._paths and not self._record_ids and self.anchor is None:
            self.filters = (
                *self.filters,
                ToolFilter(
                    "path",
                    words.COVERS_WRITE_PATH.text,
                    placeholder=words.COVERS_WRITE_PATH_HINT.text,
                ),
            )

    def build_picture_panel(self, page: ToolRunPage) -> ToolPicturePanel:
        return _CoverPanel(page, self)

    @property
    def preview_after_audit(self) -> bool:
        return self._prepared is not None

    def service(self) -> AutomationService:
        if self._prepared is not None:
            return self._prepared[0]
        if self._service is None:
            self._service = self._factory()
        return self._service

    def server_file_only(self) -> bool:
        return self._server_file_only is not None and self._server_file_only()

    def _scope(self, service: AutomationService, query: Mapping[str, Any]) -> tuple[Path, ...]:
        if self._record_ids:
            from beatneat.application.album_index import album_tracks

            return tuple(
                Path(track.path)
                for track in album_tracks(
                    service.session_factory, self._record_ids[: _SCOPE_LIMIT + 1]
                )
            )
        path = str(query.get("path") or "").strip()
        paths = (
            self._paths
            or ((self.anchor.path,) if self.anchor else ())
            or ((Path(path).expanduser().absolute(),) if path else ())
        )
        if len(paths) == 1 and query.get("whole_album", self.cohort):
            context = service._cover_only_context(paths[0], None)
            return service._cover_only_cohort(paths[0], context, "").paths
        return paths

    def audit(
        self,
        service: AutomationService,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        offset: int = 0,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        if offset == 0:
            self._scanned = self._scope(service, query or {})
            self._facts.clear()
        paths = self._scanned
        total = len(paths)
        if total > _SCOPE_LIMIT:
            raise ValueError(words.COVERS_WRITE_LIMIT(count=_SCOPE_LIMIT))
        if not paths:
            return AuditOutcome(
                (),
                words.COVERS_WRITE_NO_SELECTION.text,
                words.COVERS_WRITE_SELECT.text,
                0,
                display_summary=lambda: (
                    words.COVERS_WRITE_NO_SELECTION(),
                    words.COVERS_WRITE_SELECT(),
                ),
            )
        rows: list[AuditedCover] = []
        with service.session_factory() as session:
            repository = InventoryRepository(session)
            for path in paths[offset:]:
                if is_cancelled():
                    break
                record = repository.get_by_path(path)
                hint = self.anchor if self.anchor and path == self.anchor.path else None
                item = _audited_track(
                    path,
                    record,
                    hint,
                    self.settings,
                    exact=(
                        self.anchor is not None
                        and not self._paths
                        and not (query or {}).get("whole_album", self.cohort)
                    ),
                )
                self._facts[normalize_path(path)] = item
                rows.append(item)
                progress(offset + len(rows), total, words.COVERS_WRITE_READING())
        if rows:
            self._read_initial_choices(rows)
        visible = self._review_rows(
            sorted(rows, key=lambda row: (row.group, row.path.name)),
            shared=bool((query or {}).get("all_albums")),
        )
        read = offset + len(rows)
        albums = len({row.group for row in self._facts.values()})
        return AuditOutcome(
            visible,
            f"{read:,} tracks in {albums:,} cover group{'' if albums == 1 else 's'}",
            words.COVERS_WRITE_READ.text,
            sum(row.selectable for row in visible),
            cancelled=read < total,
            next_offset=read,
            read=read,
            total=total,
            display_summary=lambda: (
                words.COVERS_WRITE_AUDIT(tracks=read, n=albums),
                words.COVERS_WRITE_READ(),
            ),
        )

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

    def _review_rows(self, facts: Sequence[AuditedCover], *, shared: bool) -> tuple[ToolRow, ...]:
        return tuple(
            cover_review_row(
                row,
                self._choice(row.group, shared=shared),
                keep_larger=self.settings.cover_write_keep_larger_existing,
                skip_identical=self.settings.cover_write_skip_identical,
                policy=self.settings.field_policy_cover,
            )
            for row in facts
        )

    def adjust_rows(self, rows: Sequence[ToolRow], query: Mapping[str, Any]) -> tuple[ToolRow, ...]:
        return self._review_rows(
            [row.payload for row in rows], shared=bool(query.get("all_albums"))
        )

    def row_paths(self, row: ToolRow) -> tuple[Path, ...]:
        return (row.payload.path,)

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
    ) -> PreviewOutcome:
        remote = isinstance(service, ToolServerService)
        if not remote:
            service = self.service()
        elif self._server_file_only is None or self._prepared is not None:
            raise ValueError(words.COVERS_WRITE_READ_ONLY())
        query = query or {}
        grouped: dict[str, list[Path]] = defaultdict(list)
        chosen_larger: dict[str, tuple[int, int]] = {}
        for row in rows:
            track: AuditedCover = row.payload
            grouped[track.group].append(track.path)
            if row.needs_choice and track.cover_size:
                chosen_larger[row.key] = track.cover_size
        documents: tuple[dict[str, Any], ...]
        excluded: list[str] = []
        if self._prepared is not None:
            self._require_prepared()
            _, document, _ = self._prepared
            expected = set(map(Path, document["cohort_paths"]))
            selected = {path for group in grouped.values() for path in group}
            if expected != selected:
                return PreviewOutcome(None, 0, words.COVERS_WRITE_ASSISTANT())
            documents = (document,)
        else:
            if remote:
                for group in grouped:
                    choice = self._choice(group, shared=bool(query.get("all_albums")))
                    if (
                        choice is None
                        or not _is_file_choice(choice.arguments)
                        or not (choice.arguments.get("sha256"))
                    ):
                        raise ValueError(words.COVERS_WRITE_SERVER())
            planned = []
            for group, paths in grouped.items():
                choice = self._choice(group, shared=bool(query.get("all_albums")))
                if choice is None or choice.anchor is None:
                    continue
                local_anchor = (
                    choice.anchor
                    if self._facts[normalize_path(choice.anchor)].group == group
                    else paths[0]
                )
                arguments = dict(choice.arguments)
                if local_anchor != choice.anchor and "provider_key" in arguments:
                    if choice.release_url is None:
                        raise ValueError(words.COVERS_WRITE_SEPARATELY())
                    arguments = {"image_url": choice.release_url}
                if (len(paths) > 1 or local_anchor not in paths) and arguments.get(
                    "reviewer_values"
                ):
                    # The choice's alternate search labels identify the image and may differ
                    # from the current tags. Reviewed image URLs keep the original tag scope.
                    if choice.release_url is None:
                        raise ValueError(words.COVERS_WRITE_URL())
                    arguments = {"image_url": choice.release_url}
                document = service.preview_cover_only(
                    local_anchor,
                    scope="cohort" if len(paths) > 1 or local_anchor not in paths else "exact",
                    paths=tuple(paths),
                    preserve_capped_original=bool(query.get("folder_original")),
                    replace_larger_existing=True,
                    **arguments,
                )
                if document.get("payload_sha256") != choice.digest:
                    raise ValueError(words.COVERS_WRITE_CHANGED())
                if self.settings.cover_write_keep_larger_existing:
                    for cover in document.get("replacing_larger_covers", ()):
                        key = normalize_path(Path(cover["path"]))
                        if chosen_larger.get(key) != (cover["width"], cover["height"]):
                            raise ValueError(words.COVERS_WRITE_NOW_LARGER())
                if document.get("confirmation_id"):
                    planned.append(document)
                else:
                    excluded.extend(unreadable_cover_notices(document))
            documents = tuple(planned)
            if not remote and any(
                service.held_artwork_plan_image(str(document["confirmation_id"])) is None
                for document in documents
            ):
                raise ValueError(words.COVERS_WRITE_CACHE())
        count = sum(int(doc["cohort_count"]) for doc in documents)
        if not count:
            return PreviewOutcome(None, 0, words.COVERS_WRITE_NONE(), lines=tuple(excluded))
        spec = _confirmation(documents, count)
        if excluded:
            spec = replace(spec, problems=(*spec.problems, *excluded))
        return PreviewOutcome(
            spec,
            count,
            words.COVERS_WRITE_READY(n=count),
            _HeldWrite(service, documents, bool(query.get("plex"))),
            tuple(f"{row.track} · {row.field} · {row.after}" for row in spec.rows),
        )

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
        self._pending_undo = {}
        self._written_paths.clear()
        self._run_remaining = tuple(
            Path(path) for document in held.albums for path in document["cohort_paths"]
        )
        run = held.service.execute_cover_only_batch(
            [
                {"path": document["source"], "confirmation_id": document["confirmation_id"]}
                for document in held.albums
            ],
            synchronize_plex=held.synchronize_plex,
            transport="desktop",
        )
        self._run_id = str(run["run_id"])
        return self._wait_for_apply(held.service, run, progress)

    def apply_control(self, action: str) -> None:
        self._apply_requests.put(action)

    def cancel_apply(self) -> str:
        """Discard the saved position and leave completed covers in place."""

        if self._run_id is None:
            return words.COVERS_WRITE_NO_PAUSE()
        service = self._active_write_service or self.service()
        service.cancel_operation_run(self._run_id)
        self._run_remaining = ()
        self._run_id = None
        written = len(self._written_paths)
        kept = (
            words.COVERS_WRITE_SO_FAR(count=written)
            + cover_backup_note(written, len(self._pending_undo))
            if written
            else ""
        )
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
        service = self._active_write_service or self.service()
        if self._run_id is None or (
            not isinstance(service, ToolServerService) and not service.derived_writes_allowed()
        ):
            raise ValueError(words.COVERS_WRITE_CONTINUE())
        run = service.resume_operation_run(self._run_id)
        return self._wait_for_apply(service, run, progress)

    def _wait_for_apply(
        self, service: ToolService, run: dict[str, Any], progress: Progress
    ) -> ApplyOutcome:
        run = wait_for_cover_run(service, run, self._apply_requests, progress)
        result = run.get("result") or {}
        for receipt in result.get("receipts", ()):
            path = Path(receipt["source_path"])
            self._written_paths.add(path)
            if receipt.get("backup_retained", True):
                operation = str(receipt["operation_id"])
                self._pending_undo[operation] = (operation, path)
        written = len(self._written_paths)
        paused = run["status"] == "paused"
        message = (
            words.COVERS_WRITE_PAUSED(n=written) if paused else words.COVERS_WRITE_WROTE(n=written)
        )
        if len(self._pending_undo) < written:
            message += " " + cover_backup_note(written, len(self._pending_undo))
        problems = list(result.get("problems", ()))
        if run.get("error"):
            problems.append(str(run["error"].get("message")))
        if not paused:
            self._run_remaining = ()
            self._run_id = None
        return ApplyOutcome(
            message, next(iter(self._pending_undo), None), written, tuple(problems), paused=paused
        )

    def undo(self, service: ToolService, operation_id: str) -> str:
        service = self._active_write_service or service
        if not isinstance(service, ToolServerService) and not service.derived_writes_allowed():
            raise ValueError(words.COVERS_WRITE_RECEIPT())
        restored = 0
        errors: list[str] = []
        for key, (operation, path) in reversed(tuple(self._pending_undo.items())):
            try:
                service.undo_artwork(operation)
            except (OSError, ValueError) as exc:
                errors.append(f"{path.name}: {exc}")
            else:
                del self._pending_undo[key]
                restored += 1
        if errors:
            raise ValueError(words.COVERS_WRITE_RESTORED(count=restored) + " ".join(errors))
        return words.COVERS_WRITE_RESTORED_TRACKS(n=restored)

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        return cover_undo_spec(len(self._pending_undo))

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
    )


def _confirmation(documents: Sequence[dict[str, Any]], count: int) -> WriteConfirmationSpec:
    specs = tuple(cover_write_spec(document) for document in documents)
    if len(specs) == 1:
        return specs[0]
    retained = sum(
        int(doc["cohort_count"]) for doc in documents if doc.get("backup_retained", True)
    )
    rows = tuple(
        replace(
            row,
            track=f"{document.get('cohort_album') or words.TRACK()} · {row.track}",
            field=(
                words.COVERS_WRITE_NO_UNDO(field=row.field)
                if retained and not document.get("backup_retained", True)
                else row.field
            ),
        )
        for document, spec in zip(documents, specs, strict=True)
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
        scope=words.COVERS_WRITE_GROUPS(n=len(documents)),
        confirm_label=words.COVERS_WRITE_TITLE(n=count),
        problems=tuple(problem for spec in specs for problem in spec.problems),
    )


class _CoverPanel(ToolPicturePanel):
    """Show the selected track's current front and the reviewed replacement."""

    def __init__(self, page: ToolRunPage, tool: WriteCoverTool) -> None:
        super().__init__(page)
        self.setObjectName("writeCoverPicturePanel")
        self.setAccessibleName(words.COVERS_WRITE_COMPARE())
        self.page = page
        self.tool = tool
        self._selected: AuditedCover | None = None
        self._wide: bool | None = None
        self._width_timer = deferred_layout_timer(self, self._draw_for_width)
        self._stand_in_pending = tool.stand_in
        self._icons: dict[str, QIcon] = {}
        self.result = QLabel()
        self.result.setTextFormat(Qt.TextFormat.PlainText)
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._on_result)
        self._runner.failed.connect(self._failed)
        self._runner.busy_changed.connect(self._update_actions)
        page.busy_changed.connect(self._update_actions)
        self._guard = DestructionGuard(self, self._release_threads)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 0, 0, 0)
        layout.setSpacing(8)
        top = QHBoxLayout()
        self.heading = QLabel(words.LIBRARY_COVER())
        self.heading.setTextFormat(Qt.TextFormat.PlainText)
        self.heading.setProperty("typeStyle", "bodyStrong")
        top.addWidget(self.heading, 1)
        self.change = QPushButton(words.COVERS_WRITE_CHANGE())
        self.change.setAccessibleName(words.COVERS_WRITE_CHANGE_TIP())
        self.change.setMinimumHeight(24)
        self.change.clicked.connect(self._change)
        top.addWidget(self.change)
        layout.addLayout(top)
        pictures = QHBoxLayout()
        pictures.setSpacing(16)
        self.now, self.now_detail = self._picture_column(pictures, words.NOW())
        self.new, self.new_detail = self._picture_column(pictures, words.COVERS_WRITE_NEW())
        pictures.addStretch(1)
        layout.addLayout(pictures)
        self.lastfm_credit = LastFmCoverCredit()
        layout.addWidget(self.lastfm_credit)
        self.full = QPushButton(words.COVERS_WRITE_FULL())
        self.full.setMinimumHeight(24)
        self.full.clicked.connect(self._full_size)
        layout.addWidget(self.full, alignment=Qt.AlignmentFlag.AlignLeft)
        self.result.setAccessibleName(words.COVERS_WRITE_SELECTED())
        self.result.setWordWrap(True)
        layout.addWidget(self.result)
        self.reason = QLabel()
        self.reason.setTextFormat(Qt.TextFormat.PlainText)
        self.reason.setWordWrap(True)
        self.reason.setAccessibleName(words.COVERS_WRITE_REASON())
        self.reason.hide()
        layout.addWidget(self.reason)
        self.options = QPushButton(words.COVERS_WRITE_MORE())
        self.options.setCheckable(True)
        self.options.setMinimumHeight(24)
        self.options.toggled.connect(self._show_options)
        layout.addWidget(self.options, alignment=Qt.AlignmentFlag.AlignLeft)
        self.folder_option = page.option_checkbox("folder_original")
        if self.folder_option is not None:
            layout.addWidget(self.folder_option)
            self.folder_option.hide()
        self.more = QLabel()
        self.more.setWordWrap(True)
        self.more.setAccessibleName(words.COVERS_WRITE_DETAILS())
        self.more.hide()
        layout.addWidget(self.more)
        layout.addStretch(1)
        self._update_actions()
        page.installEventFilter(self)

    @staticmethod
    def _picture_column(layout: QHBoxLayout, title: str) -> tuple[QLabel, QLabel]:
        column = QVBoxLayout()
        caption = QLabel(title)
        caption.setProperty("typeStyle", "caption")
        column.addWidget(caption)
        picture = QLabel()
        picture.setAccessibleName(words.COVERS_WRITE_SIDE(label=title))
        picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        picture.setProperty("kind", "card")
        column.addWidget(picture)
        detail = QLabel()
        detail.setAccessibleName(words.COVERS_WRITE_SIZE(label=title))
        detail.setWordWrap(True)
        column.addWidget(detail)
        layout.addLayout(column)
        return picture, detail

    def _choice(self) -> ReviewedCover | None:
        return (
            None
            if self._selected is None
            else self.tool._choice(self._selected.group, shared=self.page.option("all_albums"))
        )

    def _paint(self, label: QLabel, data: bytes | None, placeholder: str, side: int) -> None:
        label.setFixedSize(side, side)
        image = None if not data else scaled_pixmap(data, side, self.devicePixelRatioF())
        if image is None:
            label.setText(placeholder)
        else:
            label.setPixmap(image)

    def _is_wide(self) -> bool:
        return self.window().width() >= 1600

    def _draw(self) -> None:
        wide = self._is_wide()
        self._wide = wide
        side = 220 if wide else 132
        if self.page.picture_panel is self:
            why_column = self.page.table.columnCount() - 1
            if why_column > 0:
                self.page.table.setColumnHidden(why_column, not wide)
        self.reason.setVisible(not wide and bool(self.reason.text()))
        self.setMaximumWidth(2 * side + 70)
        current = self._selected
        new = self._choice()
        self._paint(
            self.now,
            current.thumbnail if current else None,
            _current_words(current) if current else words.LIBRARY_NO_COVER(),
            side,
        )
        self._paint(
            self.new, new.thumbnail if new else None, words.COVERS_WRITE_SELECT_COVER(), side
        )
        self.lastfm_credit.set_source(new.lastfm_source if new else None)
        self.now_detail.setText(_current_words(current) if current else "")
        self.new_detail.setText(_size_words(new.size) if new else "")
        self.heading.setText(current.album if current else words.COVERS_WRITE_COVERS())
        if current is None:
            self.result.setText(words.COVERS_WRITE_AUDIT_FIRST())
        elif new is None:
            self.result.setText(words.COVERS_WRITE_CHOOSE())
        else:
            group = tuple(row for row in self.page.rows if row.payload.group == current.group)
            ready = sum(row.selectable and not row.needs_choice for row in group)
            same = sum(_same_picture(row) for row in group)
            bigger = sum(row.selectable and row.needs_choice for row in group)
            pictures = len({row.payload.cover_digest for row in group if row.payload.cover_digest})
            text = words.COVERS_WRITE_READY_COUNT(n=ready, same=same)
            if pictures > 1:
                text += words.COVERS_WRITE_MIXED(n=pictures)
            if bigger:
                text += words.COVERS_WRITE_UNTICKED(n=bigger)
            self.result.setText(text)
        self._show_options(self.options.isChecked())
        self._update_actions()

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        self._width_timer.start()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            watched is self.page
            and event.type() == QEvent.Type.Resize
            and self.page.picture_panel is self
        ):
            self._width_timer.start()
        return super().eventFilter(watched, event)

    def _draw_for_width(self) -> None:
        if self._wide != self._is_wide():
            self._draw()

    def _show_options(self, show: bool) -> None:
        if self.folder_option is not None:
            self.folder_option.setVisible(show)
        self.more.setVisible(show)
        # 0.9.8: an option that is on says so while the options are folded away.
        folded_on = not show and self.page.option("folder_original")
        self.options.setText(
            words.COVERS_WRITE_MORE() + (words.COVERS_WRITE_KEEPS_FOLDER() if folded_on else "")
        )
        if not show:
            return
        settings = self.tool.settings
        text = words.COVERS_WRITE_MAXIMUM(value=settings.artwork_max_dimension)
        choice = self._choice()
        if choice and choice.selected_size and choice.selected_size != choice.size:
            text += words.COVERS_WRITE_ORIGINAL_SIZE(
                source=_size_words(choice.selected_size), target=_size_words(choice.size)
            )
            if self.page.option("folder_original"):
                text += words.COVERS_WRITE_FOLDER()
        text += words.COVERS_WRITE_UNDO_INFO()
        self.more.setText(text)

    def show_row(self, row: ToolRow | None) -> None:
        if row is None and self.page.rows:
            row = self.page.rows[0]
        self._selected = row.payload if row is not None else None
        self.reason.setText(
            row.why if row is not None and (row.needs_choice or not row.selectable) else ""
        )
        self._draw()
        if self._selected is not None and self._stand_in_pending:
            self._stand_in_pending = False
            QTimer.singleShot(0, self, self._change)

    def decorate_row(self, row: ToolRow, cells: Sequence[QTableWidgetItem]) -> None:
        result = cells[-2]
        result.setData(Qt.ItemDataRole.AccessibleTextRole, f"{result.text()}. {row.why}")
        current: AuditedCover = row.payload
        if not current.thumbnail or not current.cover_digest:
            return
        icon = self._icons.get(current.cover_digest)
        if icon is None:
            image = scaled_pixmap(current.thumbnail, 24, self.devicePixelRatioF())
            if image is None:
                return
            icon = self._icons[current.cover_digest] = QIcon(image)
        cells[3].setIcon(icon)

    def _cover_blocker(self) -> str:
        if self._runner.busy:
            return words.COVERS_WRITE_WAIT_COMPARE()
        if self.page.busy:
            return words.COVERS_WRITE_WAIT_JOB()
        if self._selected is None:
            return words.COVERS_WRITE_SELECT_ONE()
        return ""

    @Slot(bool)
    def _update_actions(self, _busy: bool = False) -> None:
        reason = self._cover_blocker()
        prepared_reason = words.COVERS_WRITE_APPLY_FIRST()
        set_action_blocker(self.change, reason or (prepared_reason if self.tool._prepared else ""))
        set_action_blocker(self.full, reason)

    @Slot(str, str)
    def _failed(self, _phase: str, error: str) -> None:
        self.result.setText(error)

    def _release_threads(self) -> None:
        self._runner.discard()
        release_threads_before_destruction(self, workers=(self._runner.worker,), wait_ms=0)

    def _change(self) -> None:
        current = self._selected
        reason = self._cover_blocker()
        if current is not None and current.track is None and not reason:
            reason = words.COVERS_WRITE_READ_FIRST()
        if report_blocker(reason, self.result.setText) or current is None:
            return
        picker = _ChooseCover(self.tool, current, self)
        shared = self.page.option("all_albums")

        def review(cover: ReviewedCover) -> None:
            if self.page.adapter is not self.tool:
                self.page._set_message(
                    words.COVERS_WRITE_MOVED(name=current.path.name),
                    "neutral",
                )
                return
            if self.page.busy or self.tool._prepared:
                reason = (
                    words.COVERS_WRITE_WAIT_JOB()
                    if self.page.busy
                    else words.COVERS_WRITE_PREVIEW_FIRST()
                )
                self.result.setText(
                    words.COVERS_WRITE_NOT_APPLIED(name=current.path.name, reason=reason)
                )
                return
            checked = {
                row.key
                for row in self.page.checked_rows()
                if not shared and row.payload.group != current.group
            }
            self.tool.assign(current.group, cover, shared=shared)
            rows = self.tool.adjust_rows(self.page.rows, self.page.query())
            checked.update(
                row.key
                for row in rows
                if (shared or row.payload.group == current.group)
                and row.selectable
                and not row.needs_choice
            )
            self.page.update_review_rows(rows)
            self.page.set_checked(tuple(checked))
            self.page.select_key(normalize_path(current.path))

        picker.chosen = review
        picker.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        picker.open()

    def _full_size(self) -> None:
        current, choice = self._selected, self._choice()
        if report_blocker(self._cover_blocker(), self.result.setText) or current is None:
            return

        def work(_progress: Progress) -> object:
            front = read_media_embedded_front_cover(current.path)
            if choice is None:
                new_data = None
            elif self.tool._prepared is not None:
                new_data = self.tool._prepared[2]
            else:
                if choice.anchor is None:
                    raise ValueError(words.COVERS_WRITE_CHOOSE_AGAIN())
                preview = self.tool.service().preview_cover_only(
                    choice.anchor,
                    preserve_capped_original=False,
                    _include_review_image=True,
                    **choice.arguments,
                )
                if choice.digest != preview.get("payload_sha256"):
                    raise ValueError(words.COVERS_WRITE_CHANGED())
                new_data = preview["_review_image"]
            # 0.8.65: decoded without the interpreter lock in Qt's image locks (ui/image_decode).
            return (
                current.path,
                decode_image(front.data) if front else None,
                decode_image(new_data) if new_data else None,
                choice.lastfm_source if choice else None,
            )

        self._runner.start("compare", work)

    def _on_result(self, _phase: str, result: object) -> None:
        if (
            not isinstance(result, tuple)
            or self._selected is None
            or result[0] != self._selected.path
        ):
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(words.COVERS_WRITE_FULL_TITLE())
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        columns = QHBoxLayout(dialog)
        for index, (caption, data) in enumerate(
            zip((words.NOW(), words.COVERS_WRITE_NEW()), result[1:3], strict=True)
        ):
            column = QVBoxLayout()
            column.addWidget(QLabel(caption))
            picture = QLabel(words.LIBRARY_NO_COVER())
            picture.setAccessibleName(words.COVERS_WRITE_FULL_IMAGE(label=caption))
            if isinstance(data, QImage) and not data.isNull():
                picture.setPixmap(QPixmap.fromImage(data))
            scroll = QScrollArea()
            scroll.setWidget(picture)
            column.addWidget(scroll)
            if index == 1 and result[3] is not None:
                credit = LastFmCoverCredit()
                column.addWidget(credit)
                credit.set_source(result[3])
            columns.addLayout(column, 1)
        dialog.resize(min(1100, self.window().width()), min(680, self.window().height()))
        dialog.open()


class _ChooseCover(QDialog):
    """Choose a source, then validate its pixels on a worker before reviewing it."""

    def __init__(self, tool: WriteCoverTool, current: AuditedCover, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle(words.COVERS_WRITE_PICKER(album=current.album))
        self.setObjectName("writeCoverSourceDialog")
        self.tool = tool
        self.current = current
        self.chosen: Callable[[ReviewedCover], None] = lambda _cover: None
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._done)
        self._runner.failed.connect(lambda _phase, error: self.status.setText(error))
        self._runner.busy_changed.connect(self._enable)
        self._guard = DestructionGuard(self, self._release_threads)
        self._loaded_saved = False
        layout = QVBoxLayout(self)
        file_only = tool.server_file_only()
        self.picker = CoverSourcePicker(
            ("file",) if file_only else ("file", "url", "store", "discovered"),
            track=current.track,
            defer_file_reads=True,
            parent=self,
        )
        self.picker.set_search_enabled(tool.settings.online_lookup_enabled)
        self.picker.changed.connect(self._source_changed)
        self.picker.search_requested.connect(self._search)
        layout.addWidget(self.picker)
        self.status.setAccessibleName(words.COVERS_WRITE_STATUS())
        self.status.setWordWrap(True)
        if file_only:
            self.status.setText(words.COVERS_WRITE_SERVER())
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton(words.CANCEL())
        cancel.setMinimumHeight(24)
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self.use = QPushButton(words.COVERS_WRITE_REVIEW())
        self.use.setMinimumHeight(24)
        self.use.clicked.connect(self._review)
        buttons.addWidget(self.use)
        layout.addLayout(buttons)
        self.resize(570, 370)
        if (prefill := tool._prefills.get(current.group)) is not None:
            self.picker.prefill(prefill)
        elif tool.stand_in or tool._record_ids:
            self.picker.set_source("discovered")

    def reject(self) -> None:
        # 0.9.8: Cancel during a search closes the window too (the search only reads; its
        # answer is dropped).
        if self._runner.busy:
            self._runner.discard()
        super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._runner.busy:
            self._runner.discard()
        super().closeEvent(event)

    def _release_threads(self) -> None:
        self._runner.discard()
        release_threads_before_destruction(self, workers=(self._runner.worker,), wait_ms=0)

    def _source_blocker(self) -> str:
        if not self._runner.busy:
            return ""
        notice = {
            "saved": words.COVERS_WRITE_WAIT_SAVED,
            "search": words.COVERS_WRITE_WAIT_SEARCH,
        }.get(self._runner.phase, words.COVERS_WRITE_WAIT_CHECK)
        return notice()

    def _enable(self, busy: bool) -> None:
        self.picker.setEnabled(not busy)
        set_action_blocker(self.use, self._source_blocker())

    def _source_changed(self) -> None:
        if self.picker.source() != "store" or self._loaded_saved or self._runner.busy:
            return
        self._loaded_saved = True
        self.status.setText(words.COVERS_WRITE_SAVED())

        def work(_progress: Progress) -> object:
            store = self.tool.service()._reviewed_cover_store()
            return (
                ()
                if store is None
                else tuple(
                    (
                        cover.sha256,
                        _picture(cover.image.data)[1],
                        f"{_size_words((cover.image.width, cover.image.height))} "
                        f"· {cover.stored_at[:10]}",
                    )
                    for cover in store.recent()
                )
            )

        self._runner.start("saved", work)

    def _search(self, values: object) -> None:
        reason = self._source_blocker()
        if not isinstance(values, Mapping) and not reason:
            reason = words.COVERS_WRITE_WHAT()
        if report_blocker(reason, self.status.setText) or not isinstance(values, Mapping):
            return
        if not self.tool.settings.online_lookup_enabled:
            self.status.setText(words.COVERS_WRITE_OFFLINE())
            return
        self.status.setText(words.COVERS_WRITE_SEARCHING())
        path = self.current.path
        track = self.current.track

        def work(_progress: Progress) -> object:
            service = self.tool.service()
            if values.get("representative"):
                labels = {key: value for key, value in values.items() if key != "representative"}
                document = service.discover_representative_artwork(path, reviewer_values=labels)
                reviewer_values = None
            else:
                candidate = track.candidate_id if track and values.get("candidate") else None
                reviewer_values = None if candidate else dict(values)
                document = service.discover_artwork(
                    path, candidate, reviewer_values=reviewer_values
                )
            discovery = service.remembered_artwork_discovery(path, str(document.get("context_id")))
            return (discovery, reviewer_values, bool(document.get("representative")))

        self._runner.start("search", work)

    def _review(self) -> None:
        if report_blocker(self._source_blocker(), self.status.setText):
            return
        problem = self.picker.problem()
        if problem:
            self.status.setText(problem)
            return
        arguments, label = self.picker.cover_only_arguments(), self.picker.describe()
        self.status.setText(words.COVERS_WRITE_VALIDATING())
        self._runner.start(
            "review",
            lambda _progress: self.tool.review_choice(self.current.path, arguments, label),
        )

    def _done(self, phase: str, result: object) -> None:
        if phase == "review" and isinstance(result, ReviewedCover):
            self.chosen(result)
            self.accept()
        elif phase == "search" and isinstance(result, tuple):
            discovery, values, representative = result
            count = len(discovery.candidates) if discovery else 0
            if representative:
                text = words.COVERS_WRITE_REPRESENTATIVES(n=count)
            else:
                text = (
                    words.COVERS_WRITE_PICTURES(n=count) if count else words.COVERS_WRITE_NOTHING()
                )
            self.picker.set_discovery(discovery, values, text)
            self.status.setText(text)
        elif phase == "saved" and isinstance(result, tuple):
            for digest, image, caption in result:
                item = QListWidgetItem(caption)
                item.setData(Qt.ItemDataRole.UserRole, digest)
                pixmap = scaled_pixmap(image, 80, self.devicePixelRatioF())
                if pixmap is not None:
                    item.setIcon(QIcon(pixmap))
                self.picker.saved_list.addItem(item)
            self.status.setText(
                words.COVERS_WRITE_CHOOSE_SAVED() if result else words.COVERS_WRITE_NO_SAVED()
            )
            if result:
                self.picker.saved_list.setCurrentRow(0)
