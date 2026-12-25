"""Use the album's main cover on N tracks… in the Albums view (0.8.17).

The Albums view offers the fix for an album flagged *Mixed covers* (its details panel) and for
several albums (its selection bar). :class:`MixedCoversFlow` runs it through the automation
service's own operations, off the GUI thread (``service_task.TaskRunner``), with one service
instance per run so the preview's held confirmation is the one the write uses:

1. **Preview** (``preview_mixed_covers``): the plan checked on disk. The flow also reads the
   pictures the confirmation draws: each album's main cover (scaled once, drawn large) and each
   odd track's current cover (a thumbnail), from the files' tags, never the audio.
2. **The one structured write confirmation** (``write_confirmation.confirm_cover_picks``):
   the albums left out and the protected tracks first (problems), then each album's main cover
   large with its size, how many tracks carry it and the file it comes from, and every odd track
   with its current thumbnail and a checkbox (a reviewed, kept, waiting or stand-in cover starts
   unchecked). One amber button names the action and counts the checked tracks ("Write the cover
   to 7 tracks"); nothing is written before it is pressed.
3. **The write** (``execute_mixed_covers``): the existing artwork transaction, with its backup,
   verification, journal and Undo. The completion message offers Undo (the structured Undo
   confirmation, then ``artwork.undo`` for each written file); errors are banners.

0.8.19 (Cover ties): an album whose most common pictures tie comes back from the preview
``needs_choice`` with its candidates. The confirmation shows its tied pictures side by side, large,
with their sizes, track counts and folders, none preselected (``write_confirmation``'s tie
sections); picking one lists the tracks that picture would be written to. When the user picked
any, the write first previews the confirmed albums again with the picks (``choices``), which
checks the picked pictures on disk and binds them, keeps only the confirmed tracks that preview
still offers with the same main cover, and executes that confirmation. A tied album left unpicked
is skipped and named as skipped in the completion message.

``shutdown`` (the window closes) ignores a call still running.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QWidget

from beatneat.application.cover_fact_reader import read_front_picture
from beatneat.application.mixed_covers import folder_of
from beatneat.ui import review_messages as texts
from beatneat.ui.image_decode import decode_image, encode_image
from beatneat.ui.job_controls import track_progress
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.window_jobs import JobControls, WindowJob
from beatneat.ui.write_confirmation import (
    CoverCandidateOption,
    CoverChoice,
    CoverDecision,
    CoverPicture,
    CoverSection,
    WriteConfirmationSpec,
    confirm_cover_picks,
    confirm_write,
)

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow

# The main cover is scaled once to this many pixels (sharp at 220 px on a 200 % screen); the
# odd tracks' thumbnails to this many.
MAIN_SIDE: Final = 440
THUMBNAIL_SIDE: Final = 96
# The pictures one confirmation draws at most (thumbnails beyond it say "Not drawn").
MAX_DRAWN: Final = 400
ACTION_NAME: Final = "Use the album's main cover"
_KEEP: Final = Qt.AspectRatioMode.KeepAspectRatio
_SMOOTH: Final = Qt.TransformationMode.SmoothTransformation


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    return f"{count:,} {singular if count == 1 else (plural or singular + 's')}"


def not_written_lines(result: Mapping[str, Any]) -> list[str]:
    """Why files of a write have another cover than planned. One that could not be put back is
    never said to have kept its cover."""

    lines = [
        f"{album.get('album') or 'An album'}: {album.get('refusal')}"
        for album in result.get("albums") or ()
        if album.get("status") == "refused"
    ]
    if dropped := int(result.get("tracks_dropped") or 0):
        lines.append(
            f"{_plural(dropped, 'track')} changed after the confirmation (or its cover "
            "did) and kept its cover."
        )
    doubt = len(result.get("recovery_paths") or ())
    if doubt:
        lines.append(texts.TOOL_FILES_IN_DOUBT(n=doubt))
    if (failed := len(result.get("failed_paths") or ()) - doubt) > 0:
        kept = "its" if failed == 1 else "their"
        lines.append(f"{_plural(failed, 'file')} could not be written and kept {kept} cover.")
    return lines


def write_label(count: int) -> str:
    """The button's words for ``count`` checked tracks."""

    return f"Write the cover to {_plural(count, 'track')}"


def offer_label(count: int) -> str:
    """The Albums view's button for an album with ``count`` odd tracks."""

    return f"Use the album's main cover on {_plural(count, 'track')}…"


def _size_text(byte_count: int) -> str:
    if byte_count >= 1_000_000:
        return f"{byte_count / 1_000_000:.1f} MB"
    return f"{max(1, round(byte_count / 1000)):,} KB"


def scaled_picture(data: bytes, side: int) -> bytes | None:
    """``data`` decoded and scaled to fit ``side`` pixels, as PNG bytes (None: no picture).
    Thread-safe (``QImage``, never ``QPixmap``)."""

    if not data:
        return None
    # 0.8.65: decoded without the interpreter lock in Qt's image locks (ui/image_decode).
    image = decode_image(data)
    if image.isNull():
        return None
    if max(image.width(), image.height()) > side:
        image = image.scaled(side, side, _KEEP, _SMOOTH)
    return encode_image(image, b"png")


def _picture_bytes(path: str, side: int) -> bytes | None:
    try:
        picture = read_front_picture(path)
    except Exception:  # an unreadable tag draws "No cover"
        return None
    return None if picture is None else scaled_picture(bytes(picture.data), side)


def _covers_to_draw(album: Mapping[str, Any]) -> list[tuple[str, Sequence[Mapping[str, Any]]]]:
    """An album's covers drawn large (each with the odd tracks it would be written to): an
    offered album's main cover, or a tied album's candidates (0.8.19)."""

    if album.get("status") == "offered" and album.get("main_cover"):
        return [(str(album["main_cover"]["source_path"]), album.get("odd_tracks") or ())]
    if album.get("status") == "needs_choice":
        return [
            (str(candidate["source_path"]), candidate.get("odd_tracks") or ())
            for candidate in album.get("candidates") or ()
            if candidate.get("source_path")
        ]
    return []


def read_pictures(preview: Mapping[str, Any]) -> dict[str, bytes | None]:
    """The pictures a preview's confirmation draws (path -> scaled bytes): each offered album's
    main cover, each tied album's candidates and each current odd track's cover, at most
    ``MAX_DRAWN`` (worker thread)."""

    pictures: dict[str, bytes | None] = {}
    albums = list(preview.get("albums") or ())
    # The large pictures first, so a long preview never leaves one undrawn.
    for album in albums:
        for source, _tracks in _covers_to_draw(album):
            if source not in pictures:
                pictures[source] = _picture_bytes(source, MAIN_SIDE)
    for album in albums:
        for _source, tracks in _covers_to_draw(album):
            for track in tracks:
                path = str(track.get("path") or "")
                if not track.get("current", True) or path in pictures:
                    continue
                if len(pictures) >= MAX_DRAWN:
                    return pictures
                pictures[path] = _picture_bytes(path, THUMBNAIL_SIDE)
    return pictures


def _name(path: str) -> str:
    return PureWindowsPath(path).name


def _album_title(album: Mapping[str, Any]) -> str:
    return " · ".join(
        str(value) for value in (album.get("album"), album.get("album_artist")) if value
    )


def _short_folder(folder: str) -> str:
    """A folder's last two names ("…\\Juniper Vale\\Glasshouse"), for a narrow caption."""

    windows = "\\" in folder
    parts = (PureWindowsPath(folder) if windows else PurePosixPath(folder)).parts
    separator = "\\" if windows else "/"
    return folder if len(parts) <= 3 else "…" + separator + separator.join(parts[-2:])


def _cover_caption(main: Mapping[str, Any], album_tracks: int, *, short: bool = False) -> str:
    """A cover's size, bytes, how many tracks carry it and where it is read from (``short``:
    each folder by its last two names, for a tied picture's narrow card)."""

    source = str(main["source_path"])
    parent = folder_of(source)
    folders = [str(folder) for folder in main.get("folders") or ()]
    shown = _short_folder if short else str
    caption = (
        f"{int(main['width']):,} \u00d7 {int(main['height']):,} px · "
        f"{_size_text(int(main['bytes']))} · carried by {int(main['tracks']):,} of "
        f"{album_tracks:,} tracks · from {_name(source)} in {shown(parent)}"
    )
    if int(main.get("renditions") or 1) > 1:
        caption += " (its largest copy)"
    others = [folder for folder in folders if folder != parent]
    if others:
        caption += " · also in " + "; ".join(shown(folder) for folder in others[:2])
        if len(others) > 2:
            caption += f" and {_plural(len(others) - 2, 'more folder')}"
    return caption


def _track_choices(
    tracks: Sequence[Mapping[str, Any]], pictures: Mapping[str, bytes | None]
) -> tuple[CoverChoice, ...]:
    """The odd tracks a cover would be written to, each with its thumbnail and default check."""

    choices: list[CoverChoice] = []
    for track in tracks:
        if not track.get("current", True):
            continue
        path = str(track["path"])
        picture = track.get("picture")
        words = (
            f"{int(picture['width']):,} \u00d7 {int(picture['height']):,} px"
            if isinstance(picture, Mapping)
            else "No cover"
        )
        protection = track.get("protection")
        detail = f"{folder_of(path)} · {track.get('why') or ''}".strip(" ·")
        choices.append(
            CoverChoice(
                key=str(track["record_id"]),
                track=str(track.get("title") or _name(path)) + f" ({_name(path)})",
                detail=detail,
                picture=CoverPicture(pictures.get(path), words) if picture else None,
                checked=bool(track.get("checked")),
                flagged=bool(protection),
            )
        )
    return tuple(choices)


def _tie_section(album: Mapping[str, Any], pictures: Mapping[str, bytes | None]) -> CoverSection:
    """A tied album's section: its candidates side by side, none picked (0.8.19)."""

    options = []
    for candidate in album.get("candidates") or ():
        source = str(candidate["source_path"])
        note = str(candidate.get("why") or "") if candidate.get("skipped") else ""
        options.append(
            CoverCandidateOption(
                key=str(candidate["choice"]),
                picture=CoverPicture(
                    pictures.get(source),
                    _cover_caption(candidate, int(album["tracks"]), short=True),
                    _cover_caption(candidate, int(album["tracks"])),
                ),
                choices=_track_choices(candidate.get("odd_tracks") or (), pictures),
                note=note,
            )
        )
    count = len(options)
    reason = (
        f"No clear main cover: {_plural(count, 'picture')} are carried by the same number of "
        "tracks."
    )
    return CoverSection(
        _album_title(album),
        CoverPicture(None, reason),
        (),
        key=str(album["key"]),
        candidates=tuple(options),
    )


def mixed_covers_spec(
    preview: Mapping[str, Any], pictures: Mapping[str, bytes | None]
) -> WriteConfirmationSpec | None:
    """The one structured write confirmation of a preview (None: nothing to write)."""

    albums = list(preview.get("albums") or ())
    sections: list[CoverSection] = []
    protected: set[str] = set()
    for album in albums:
        if album.get("status") == "needs_choice" and album.get("candidates"):
            section = _tie_section(album, pictures)
            if any(option.selectable for option in section.candidates):
                sections.append(section)
                protected.update(
                    choice.key
                    for option in section.candidates
                    for choice in option.choices
                    if choice.flagged
                )
            continue
        if album.get("status") != "offered":
            continue
        main = album["main_cover"]
        source = str(main["source_path"])
        choices = _track_choices(album.get("odd_tracks") or (), pictures)
        protected.update(choice.key for choice in choices if choice.flagged)
        if choices:
            sections.append(
                CoverSection(
                    _album_title(album),
                    CoverPicture(pictures.get(source), _cover_caption(main, int(album["tracks"]))),
                    choices,
                    key=str(album["key"]),
                )
            )
    if not sections:
        return None
    ties = sum(1 for section in sections if section.tie)
    problems: list[str] = []
    skipped = [album for album in albums if album.get("status") == "skipped"]
    if skipped:
        names = "; ".join(
            f"{album.get('album') or 'an album'}: {album.get('why') or album.get('skipped')}"
            for album in skipped[:5]
        )
        more = f" (and {len(skipped) - 5:,} more)" if len(skipped) > 5 else ""
        problems.append(f"{_plural(len(skipped), 'album')} left out. {names}{more}")
    left_out = int(preview.get("tracks_left_out") or 0)
    if left_out:
        problems.append(
            f"{_plural(left_out, 'track')} left out: changed on disk since the last scan."
        )
    if protected:
        problems.append(
            f"{_plural(len(protected), 'track has', 'tracks have')} a reviewed, kept, waiting or "
            "stand-in cover and start unchecked: check one only if the album's cover is right "
            "for it."
        )
    capacity = preview.get("recovery_capacity")
    if isinstance(capacity, Mapping) and capacity.get("warning"):
        problems.append(f"Backup space: {capacity.get('warning')}")
    checked = sum(1 for section in sections for choice in section.choices if choice.checked)
    retained = preview.get("backup_retained", True)
    summary = (
        "The album's main cover, read from one of the album's own files, is written into each "
        "checked track. Each file is backed up and verified first."
    )
    if ties:
        summary += (
            f" {_plural(ties, 'album has', 'albums have')} no clear main cover: pick the "
            "picture to write for each (nothing is preselected); an album left unpicked is "
            "skipped."
        )
    return WriteConfirmationSpec(
        title=write_label(checked),
        summary=summary,
        rows=(),
        steps=(
            "Check the main cover's file (or the picked picture's) still holds the picture "
            "shown here.",
            "Check each track is exactly as it was in the preview.",
            "Back up each file and verify the copy.",
            "Write the cover into a copy of the file and verify it.",
            "Put the verified copy in place and record it in Activity.",
        ),
        confirm_label=write_label(checked),
        problems=tuple(problems),
        unchanged=("tags", "audio", "file names", "folders"),
        reversibility=(
            "Undo in the completion message restores every file from its verified backup."
            if retained
            else "The old pictures are not kept. These cover writes cannot be undone."
        ),
        scope=_plural(len(sections), "album"),
        cover_sections=tuple(sections),
        count_label=write_label,
    )


def _write_with_picks(
    service: Any,
    album_records: Mapping[str, set[int]],
    expected: Mapping[str, str],
    picks: Mapping[str, str],
    progress: Progress,
    *,
    backup_retained: bool,
) -> dict[str, Any]:
    """0.8.19: write the confirmed tracks when tied albums were picked (worker thread).

    The confirmed albums are previewed again with the picks, which checks the picked pictures
    on disk and binds them; only the confirmed tracks that preview still offers, under the same
    main cover the confirmation showed, are written with its confirmation."""

    keys = sorted(album_records)
    choices = {key: picks[key] for key in keys if key in picks}
    bound: dict[str, Any] = service.preview_mixed_covers(
        keys=keys, choices=choices, progress=progress, _confirmed_backup=backup_retained
    )
    allowed: set[int] = set()
    for album in bound.get("albums") or ():
        key = str(album.get("key"))
        main = album.get("main_cover") or {}
        if album.get("status") != "offered" or str(main.get("sha256")) != expected.get(key):
            continue
        allowed.update(
            int(track["record_id"])
            for track in album.get("odd_tracks") or ()
            if track.get("current", True) and int(track["record_id"]) in album_records[key]
        )
    confirmed = sorted(record for records in album_records.values() for record in records)
    use = [record for record in confirmed if record in allowed]
    confirmation = bound.get("confirmation_id")
    if not confirmation or not use:
        return {
            "albums": [],
            "tracks_written": 0,
            "failed_paths": [],
            "undo": {"operation": "artwork.undo", "operation_ids": []},
            "tracks_dropped": len(confirmed),
        }
    result: dict[str, Any] = service.execute_mixed_covers(
        confirmation_id=str(confirmation),
        record_ids=use,
        choices=bound.get("choices") or {},
        synchronize_plex=True,
        progress=progress,
    )
    result["tracks_dropped"] = len(confirmed) - len(use)
    return result


def undo_spec(operations: int) -> WriteConfirmationSpec:
    """Undo the write: the one structured confirmation, like every Undo."""

    noun = _plural(operations, "file")
    return WriteConfirmationSpec(
        title=f"Undo the album covers ({noun})",
        summary=f"The {noun} this write changed are restored from their verified backups.",
        rows=(),
        steps=(
            "Check each file is still as the write left it.",
            "Restore each file from its verified backup and verify it.",
            "Record the Undo in Activity.",
        ),
        confirm_label="Undo the album covers",
        unchanged=("every other file", "tags"),
        reversibility="A restored track can be given the album's cover again.",
    )


@dataclass(frozen=True)
class MixedCoversHost:
    """What the window lends the flow."""

    service_factory: Callable[[], Any]
    dialog_parent: Callable[[], QWidget]
    # Why the desktop may not write these files now (Safe Mode, an active job), or None.
    write_blocker: Callable[[Sequence[Path]], str | None] = lambda _paths: None
    # The window's data changed (the inventory, Review, Activity, the Albums view).
    written: Callable[[object], None] = lambda _result: None
    # A completion message: (title, detail, Undo slot or None).
    announce: Callable[[str, str, Callable[[], None] | None], None] = lambda *_args: None
    # A problem banner: (title, message).
    problem: Callable[[str, str], None] = lambda *_args: None
    status: Callable[[str], None] = lambda _text: None
    confirm: Callable[[QWidget, WriteConfirmationSpec], CoverDecision | None] = confirm_cover_picks
    confirm_undo: Callable[[QWidget, WriteConfirmationSpec], bool] = confirm_write


def _announce(window: MainWindow, title: str, detail: str, undo: Callable[[], None] | None) -> None:
    window.shell.announce(title, detail, undo=undo)


def window_host(window: MainWindow) -> MixedCoversHost:
    """What the main window lends the flow: its automation service, its write blockers (Safe
    Mode, an active job, a read-only window), its refresh after a cover write, its completion
    messages and its banners."""

    def blocker(paths: Sequence[Path]) -> str | None:
        if window.database_writer_state != "ready":
            # Only at the flow's write steps (clicks): read-only only also asks (0.9.7).
            lease = window.writer_lease_controller
            if lease.read_only_reason_for("write the covers") is not None:
                lease.ask_to_write("write the covers")
            return lease.review_read_only_hint("write the covers")
        return window.reviewer_decisions_controller.cover_only_write_blocker(paths)

    return MixedCoversHost(
        service_factory=window._create_ui_automation_service,
        dialog_parent=lambda: window,
        write_blocker=blocker,
        written=window.reviewer_decisions_controller.on_cover_only_changed,
        announce=lambda title, detail, undo: _announce(window, title, detail, undo),
        problem=window._show_operation_warning,
        status=window.status_label.setText,
    )


def _window_of(parent: QObject | None) -> QObject | None:
    current = parent
    while current is not None:
        if hasattr(current, "register_tool_job"):
            return current
        current = current.parent()
    return None


class MixedCoversFlow(QObject):
    """Preview, confirm, write and undo Use the album's main cover (see the module)."""

    # The albums whose covers were written (their keys), after the window refreshed.
    albums_written = Signal(object)
    busy_changed = Signal(bool)

    def __init__(self, host: MixedCoversHost, parent: QObject) -> None:
        super().__init__(parent)
        self.host = host
        self.runner = TaskRunner(self)
        self.runner.succeeded.connect(self._on_done)
        self.runner.failed.connect(self._on_failed)
        self.runner.progress.connect(self._on_progress)
        self.runner.busy_changed.connect(self.busy_changed)
        self._service: Any = None
        self._closed = False
        # 0.8.23: the plan, preview and write on the job base, in the activity strip.
        self.job: WindowJob[QObject] = WindowJob(
            "album_covers",
            label="Using the albums' main covers",
            unit="albums",
            busy=lambda: self.busy,
            controls=JobControls(
                pause_note=(
                    "The albums' cover write runs each album's verified cover write in one "
                    "confirmed batch (at most 500 albums): it can't hold part-way from here."
                ),
                stop_note=(
                    "The albums' cover write is one confirmed batch from the Albums view: it "
                    "can't pause or be cancelled part-way here (as an operation run it can, "
                    "between albums). The preview says which covers you can undo."
                ),
                writes_files=True,
            ),
        )
        register = getattr(_window_of(parent), "register_tool_job", None)
        if callable(register):
            register(self.job)
        self.last_result: dict[str, Any] | None = None
        self.last_preview: dict[str, Any] | None = None
        # 0.8.19: the tied albums the last confirmation left unpicked (their titles).
        self.last_unpicked: tuple[str, ...] = ()

    @property
    def busy(self) -> bool:
        return self.runner.busy

    @property
    def writing(self) -> bool:
        """A write or an Undo of the flow runs (the cover facts read waits for it)."""

        return self.runner.phase in {"write", "undo"}

    def _service_now(self) -> Any:
        if self._service is None:
            self._service = self.host.service_factory()
        return self._service

    def start(self, keys: Sequence[str]) -> bool:
        """Preview the albums of ``keys`` (False: a call already runs, or nothing to do)."""

        wanted = [key for key in dict.fromkeys(keys) if key]
        if self._closed or self.busy or not wanted:
            return False
        self._service = None
        self.last_unpicked = ()

        def work(progress: Progress) -> object:
            service = self._service_now()
            preview = service.preview_mixed_covers(keys=wanted, progress=progress)
            return preview, read_pictures(preview)

        self.host.status(f"{ACTION_NAME}: checking {_plural(len(wanted), 'album')}…")
        return self.runner.start("preview", work)

    def _on_progress(self, _phase: str, done: int, total: int, text: str) -> None:
        track_progress(self.job, done, total)
        if not self._closed and text:
            self.host.status(f"{ACTION_NAME}: {text} ({done:,} of {total:,})")

    def _on_failed(self, phase: str, message: str) -> None:
        if self._closed:
            return
        if phase != "write":
            self._service = None
        verb = {"preview": "checking the albums", "write": "writing", "undo": "the Undo"}
        self.host.problem(
            f"{ACTION_NAME}: {verb.get(phase, phase)} failed",
            f"{message} Nothing else was changed."
            if phase == "preview"
            else f"{message} Activity lists every file that was written.",
        )
        self.host.status(f"{ACTION_NAME} stopped · {message}")

    def _on_done(self, phase: str, result: object) -> None:
        if self._closed:
            return
        if phase == "preview" and isinstance(result, tuple):
            self._previewed(*result)
        elif phase == "write" and isinstance(result, dict):
            self._written(result)
        elif phase == "undo" and isinstance(result, dict):
            self._undone(result)

    def _previewed(self, preview: dict[str, Any], pictures: dict[str, bytes | None]) -> None:
        self.last_preview = preview
        spec = mixed_covers_spec(preview, pictures)
        confirmation = preview.get("confirmation_id")
        ties = [section for section in spec.cover_sections if section.tie] if spec else []
        if spec is None or (not confirmation and not ties):
            self._service = None
            reasons = sorted((preview.get("skipped_by_reason") or {}).items())
            why = ", ".join(f"{reason.replace('_', ' ')} {count:,}" for reason, count in reasons)
            self.host.status(
                f"{ACTION_NAME}: nothing to write" + (f" · left out: {why}" if why else "")
            )
            albums = list(preview.get("albums") or [])
            if len(albums) == 1:
                self.host.problem(f"{ACTION_NAME}: nothing to write", str(albums[0].get("why")))
            return
        decision = self.host.confirm(self.host.dialog_parent(), spec)
        if decision is None:
            self._service = None
            self.host.status(f"{ACTION_NAME} cancelled · no file was written")
            return
        tie_keys = {section.key: section for section in ties}
        picks = {key: value for key, value in decision.picks.items() if key in tie_keys}
        self.last_unpicked = tuple(
            section.title for key, section in tie_keys.items() if key not in picks
        )
        record_ids = sorted(int(key) for key in decision.keys)
        if not record_ids:
            self._service = None
            self.host.status(
                f"{ACTION_NAME}: no track checked · no file was written" + self._unpicked_words()
            )
            return
        wanted = set(record_ids)
        # The confirmed tracks: an offered album's odd tracks, a picked album's picked picture's.
        expected: dict[str, str] = {}
        album_records: dict[str, set[int]] = {}
        paths: list[Path] = []
        for album in preview.get("albums") or ():
            key = str(album.get("key"))
            tracks: Sequence[Mapping[str, Any]] = ()
            if album.get("status") == "offered" and album.get("main_cover"):
                expected[key] = str(album["main_cover"]["sha256"])
                tracks = album.get("odd_tracks") or ()
            elif key in picks:
                expected[key] = picks[key]
                tracks = next(
                    (
                        candidate.get("odd_tracks") or ()
                        for candidate in album.get("candidates") or ()
                        if str(candidate.get("choice")) == picks[key]
                    ),
                    (),
                )
            for track in tracks:
                if int(track["record_id"]) in wanted:
                    album_records.setdefault(key, set()).add(int(track["record_id"]))
                    paths.append(Path(str(track["path"])))
        blocker = self.host.write_blocker(paths)
        if blocker is not None:
            self._service = None
            self.host.problem(f"{ACTION_NAME}: not written", blocker)
            return
        service = self._service

        def work(progress: Progress) -> object:
            if not picks:
                result: dict[str, Any] = service.execute_mixed_covers(
                    confirmation_id=str(confirmation),
                    record_ids=record_ids,
                    synchronize_plex=True,
                    progress=progress,
                )
                return result
            return _write_with_picks(
                service,
                album_records,
                expected,
                picks,
                progress,
                backup_retained=preview.get("backup_retained", True),
            )

        self.host.status(
            f"{ACTION_NAME}: writing the cover to {_plural(len(record_ids), 'track')}…"
        )
        self.runner.start("write", work)

    def _written(self, result: dict[str, Any]) -> None:
        self._service = None
        self.last_result = result
        written = int(result.get("tracks_written") or 0)
        keys = tuple(
            str(album["key"]) for album in result.get("albums") or () if album.get("written")
        )
        self.host.written(result)
        if keys:
            self.albums_written.emit(keys)
        operations = [str(item) for item in (result.get("undo") or {}).get("operation_ids", [])]
        if lines := not_written_lines(result):
            self.host.problem(f"{ACTION_NAME}: some covers were not written", "\n".join(lines))
        if not written:
            doubt = len(result.get("recovery_paths") or ())
            told = texts.TOOL_FILES_IN_DOUBT(n=doubt) if doubt else "no file was written"
            self.host.status(f"{ACTION_NAME}: {told}" + self._unpicked_words())
            return
        albums = sum(1 for album in result.get("albums") or () if album.get("written"))
        detail = (
            "backups verified"
            if result.get("backup_retained", True)
            else "old pictures not kept. These cover writes cannot be undone."
        )
        self.host.announce(
            f"Wrote the album's main cover to {_plural(written, 'track')}",
            f"{_plural(albums, 'album')} · {detail}" + self._unpicked_words(),
            (lambda: self._undo_slot(operations)) if operations else None,
        )
        self.host.status(
            f"Wrote the album's main cover to {_plural(written, 'track')}" + self._unpicked_words()
        )

    def _unpicked_words(self) -> str:
        """The tied albums left unpicked, as skipped (empty: none)."""

        unpicked = self.last_unpicked
        if not unpicked:
            return ""
        names = "; ".join(unpicked[:3]) + (
            f" and {len(unpicked) - 3:,} more" if len(unpicked) > 3 else ""
        )
        return f" · skipped (no cover picked): {names}"

    def _undo_slot(self, operation_ids: Sequence[str]) -> None:
        self.undo(operation_ids)

    def undo(self, operation_ids: Sequence[str]) -> bool:
        """Undo the write's artwork transactions, after the structured Undo confirmation."""

        operations = [str(value) for value in operation_ids if value]
        if self._closed or self.busy or not operations:
            return False
        if not self.host.confirm_undo(self.host.dialog_parent(), undo_spec(len(operations))):
            self.host.status("Undo cancelled · nothing changed")
            return False

        def work(_progress: Progress) -> object:
            service = self.host.service_factory()
            restored = [
                str(service.undo_artwork(operation)["operation_id"]) for operation in operations
            ]
            return {"restored": restored}

        self.host.status(f"Restoring {_plural(len(operations), 'file')} from their backups…")
        return self.runner.start("undo", work)

    def _undone(self, result: dict[str, Any]) -> None:
        restored = len(result.get("restored") or ())
        self.host.written(result)
        self.host.announce(f"Restored {_plural(restored, 'track')} from cover backups", "", None)
        self.host.status(f"Restored {_plural(restored, 'track')} from cover backups")

    def shutdown(self) -> None:
        """The window closes: ignore the call still running."""

        self._closed = True
        self.runner.discard()
        self._service = None


__all__ = [
    "MAIN_SIDE",
    "THUMBNAIL_SIDE",
    "MixedCoversFlow",
    "MixedCoversHost",
    "mixed_covers_spec",
    "offer_label",
    "read_pictures",
    "scaled_picture",
    "undo_spec",
    "window_host",
    "write_label",
]
