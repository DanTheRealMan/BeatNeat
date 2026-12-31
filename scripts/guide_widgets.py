"""Render the guide views. Imported by guide_pictures only after isolating the process."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from mutagen.id3 import APIC, ID3
from PIL import Image
from PySide6.QtCore import QEvent, QRect, Qt
from PySide6.QtGui import QImage, QStandardItemModel
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QToolButton, QWidget
from scripts import (
    guide_album_picture,
    guide_collection,
    guide_earlier_commands,
    guide_status_icon,
)
from scripts.guide_pictures import MUSIC, THEMES, VIEWS, caption
from tests.duplicate_group_fixtures import DOWNLOAD, FLAC, SAMPLER, STANDARD, audited
from tests.ui import test_v0865_apply_window as apply_example
from tests.ui.lazy_pages import build_page
from tests.ui.measuring_pages import FakeRuns
from tests.ui.test_v0864_duplicates_panes import SONGS, SavedComparison
from tests.ui.test_v0865_review_saved_covers import _IMAGE as _COVER_IMAGE
from tests.ui.test_v0865_review_saved_covers import _choose_cover, _library, _select

from beatneat.automation.audio_leveling_operations import LevelingItem
from beatneat.automation.tempo_key_review import TempoKeyReading
from beatneat.config import UserSettings
from beatneat.domain.audio_leveling import GainMethod, LevelingOptions
from beatneat.domain.tempo_key_choice import TempoKeyChoice
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.ui import duplicates_controller, tempo_key_workbench
from beatneat.ui.appearance import apply_appearance
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.format_conversion_page import FormatConversionPage
from beatneat.ui.leveling_workbench import LevelingWorkbench
from beatneat.ui.main_window import MainWindow
from beatneat.ui.measuring_page import MeasureRows, MeasuringPage
from beatneat.ui.measuring_parts import MeasureRow
from beatneat.ui.media_server_settings import _FolderMappingsDialog
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tempo_key_workbench import TempoKeyWorkbench
from beatneat.ui.window_banners import WindowBanners
from beatneat.ui.write_confirmation import StructuredWriteDialog

_TITLES = ("Dawn", "Bracken", "Mist", "Cliffs", "Low Tide", "Dunes", "Waves", "Buoy", "Pier", "Bay")
_ALBUMS = (
    ("Paper Lanterns", "Autumn Lights"),
    ("Waves Between", "Juniper Signal"),
    ("Neon Atlas", "Low Harbour"),
)
_TRACKS = (
    MUSIC / "Harbor Lines" / "01 Soundings.flac",
    MUSIC / "Harbor Lines" / "02 Tidal Light.flac",
)


def _wait(ready: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 15
    while not ready():
        if time.monotonic() >= deadline:
            raise RuntimeError("The guide view did not finish loading.")
        QTest.qWait(25)
    # Allow the deferred layouts and font metrics to settle, also for hidden windows.
    QTest.qWait(100)


def _show(widget: QWidget, width: int, height: int) -> None:
    widget.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    widget.resize(width, height)
    widget.show()
    _wait(widget.isVisible)


def _close(widget: QWidget) -> None:
    widget.close()
    widget.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _wait_for_layout(widget: QWidget, name: str) -> None:
    """The native font and deferred Help rows can take several event turns to settle."""
    panel = getattr(widget, "help_panel", None)
    help_visible = panel is not None and panel.isVisible()
    content = panel.content if help_visible else widget
    previous = None
    deadline = time.monotonic() + 15
    while True:
        rows = [child for child in content.findChildren(QWidget) if child.isVisible()]
        geometry = content.height(), tuple((child.y(), child.height()) for child in rows)
        # Only Help promises each child its natural minimum. Other views include
        # intentionally thin progress bars and constrained headers. Their entire
        # visible layout still has to remain stable for two observations.
        short = [
            child
            for child in (panel.findChildren(QWidget) if help_visible else ())
            if child.isVisible() and child.height() < child.minimumSizeHint().height()
        ]
        ready = not short and not (help_visible and getattr(panel, "_rest", ()))
        if ready and geometry == previous:
            return
        if time.monotonic() >= deadline:
            examples = ", ".join(
                f"{type(child).__name__} {child.objectName()} "
                f"{child.height()}/{child.minimumSizeHint().height()}"
                for child in short[:6]
            )
            raise RuntimeError(f"{name} did not settle at {content.height()} px. {examples}")
        previous = geometry if ready else None
        QTest.qWait(50)


def _save(widget: QWidget, name: str, output: Path, theme: str) -> None:
    _wait_for_layout(widget, name)
    # Stop on an unexpected path instead of publishing the workstation's name.
    for label in widget.findChildren(QLabel):
        if label.isVisible() and output.name in label.text().replace("\u200b", ""):
            raise RuntimeError(f"Unexpected temporary path in {name}.")
    source = widget.grab().toImage().convertToFormat(QImage.Format.Format_RGB888)
    if source.isNull():
        raise RuntimeError(f"No image for {name}.")
    picture = Image.frombytes(
        "RGB",
        (source.width(), source.height()),
        source.constBits().tobytes(),
        "raw",
        "RGB",
        source.bytesPerLine(),
        1,
    )
    if picture.width > 1400:
        size = (1400, round(picture.height * 1400 / picture.width))
        picture = picture.resize(size, Image.Resampling.LANCZOS)
    with (output / f"{name}-{theme}.png").open("xb") as target:
        picture.quantize(colors=256, dither=Image.Dither.NONE).save(target, format="PNG")


def _library_picture(window: MainWindow, root: Path, save: Callable[[QWidget, str], None]) -> None:
    workspace = window.library_workspace
    details = workspace.track_details
    show_fields = details.show_fields

    def display(fields: Sequence[tuple[str, str, str]]) -> None:
        show_fields([(label, caption(text, root), "") for label, text, _tip in fields])

    # Keep all reads on the fixtures. Shorten only the display, before measuring the rows.
    with patch.object(details, "show_fields", display):
        _select_library(window, root, save)


def _select_library(window: MainWindow, root: Path, save: Callable[[QWidget, str], None]) -> None:
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    workspace = window.library_workspace
    table = workspace.inventory_table
    _wait(lambda: table.model().rowCount() == len(_TITLES))
    table.clearSelection()
    table.selectRow(0)
    details = workspace.track_details
    _wait(lambda: any(label == "Full path" for label, _text in details.fields))

    # Substitute the display only, after the reads. Keep the database, scan model and
    # selected track pointed at their temporary files. Do this last before closing.
    scope = QStandardItemModel(workspace)
    scope.setHorizontalHeaderLabels(["Folder", "Recursion"])
    scope.appendRow([window.scope_model.item(0, i).clone() for i in (0, 1)])
    scope.item(0, 0).setText(caption(scope.item(0, 0).text(), root))
    workspace.scope_view.setModel(scope)
    workspace.folder_button.set_roots((Path(MUSIC),), files=0)
    save(window, "library")


# The invented album of the Review example, and the seeds of its two covers: the song's own
# small faded cover and the crisp one Review proposes.
_COVER = ("Tidewater", "The Paper Lanterns")
_COVER_SEEDS = (40, 7)


def _embed_cover(song: Path, picture: bytes) -> None:
    tags = ID3(song)
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Front cover", data=picture))
    tags.save(song, v2_version=3)


def _propose_cover(window: MainWindow) -> None:
    """Choose the invented cover as the cover gallery does, with a full picture to show."""

    _choose_cover(window)
    data = guide_collection.cover_art(*_COVER, seed=_COVER_SEEDS[1], side=1000)
    selection = window.review_selection
    payload = ArtworkImageBytes(
        url=_COVER_IMAGE.image_url,
        content_type="image/jpeg",
        data=data,
        width=1000,
        height=1000,
        final_url=_COVER_IMAGE.image_url,
    )
    selection.artwork_payload = payload
    if selection.artwork_provenance is not None:
        selection.artwork_provenance = replace(
            selection.artwork_provenance, payload_sha256=hashlib.sha256(data).hexdigest()
        )
    window.artwork_lookup_controller.render_proposed_cover_art(
        selection.artwork_candidate, approved=False, payload=payload
    )
    window.review_selection_controller.update_review_decision_actions()
    preview = window.review_page.current_cover_art_preview
    guide_collection.settle(
        lambda: preview.pixmap() is not None and not preview.pixmap().isNull(), "The current cover"
    )


def _groups_of_copies() -> list[dict[str, Any]]:
    """The invented songs with the plans that the real ranking makes for them."""

    groups = []
    for number, title in enumerate(SONGS):
        copies = (FLAC, STANDARD, SAMPLER, DOWNLOAD) if number == 0 else (STANDARD, SAMPLER)
        plan = audited(
            [
                replace(
                    copy,
                    place=copy.place.replace("Afterglow", title).replace("afterglow", title),
                    title=title,
                    album=title if copy.album == "Afterglow" else copy.album,
                )
                for copy in copies
            ]
        )
        # The saved comparison of the tests compares paths with forward slashes.
        text = json.dumps(plan).replace("M:\\\\", "C:/").replace("\\\\", "/")
        groups.append(
            {
                **json.loads(text),
                "group_id": f"dup-{number:020d}",
                "status": "copies",
                "bytes_freed": 6_100_000,
                "removable": True,
                "not_removable": [],
            }
        )
    return groups


def _workspaces(root: Path, settings: UserSettings, save: Callable[[QWidget, str], None]) -> None:
    # The same small invented album and offline proposals as the Review regression tests.
    factory, songs = _library(root, _TITLES, same_tags=False)
    for song in songs:
        _embed_cover(song, guide_collection.cover_art(*_COVER, seed=_COVER_SEEDS[0], dull=True))
    try:
        window = MainWindow(factory, user_settings=settings)
        try:
            if "BeatNeat" not in window.windowTitle():
                raise RuntimeError("Use the BeatNeat checkout for the guide.")
            build_page(window, Workspace.DUPLICATES)
            service = SavedComparison(_groups_of_copies())
            controller = window.duplicates_controller
            controller._hooks = replace(
                controller._hooks, service_factory=lambda: service, persistent_compare=True
            )
            _show(window, 1720, 1040)
            window.banners.area.clear()
            window.navigation.setCurrentRow(Workspace.REVIEW)
            window.review_queue_controller.set_review_state_filter("all")
            _wait(lambda: window.review_page.review_model.rowCount() == len(_TITLES))
            _select(window, (1,))
            approve = window.findChild(QPushButton, "approveProposalButton")
            _wait(approve.isEnabled)
            approve.click()  # One decision in the throwaway database, never Apply.
            _select(window, (0,))
            _wait(lambda: window.review_selection.candidate_id is not None)
            _propose_cover(window)
            folder = window.review_page.review_path_value
            folder.setText(caption(folder.text(), root))
            save(window, "review")
            # Leave room for the first Do next card below the shortcut list.
            review_size = window.size()
            window.resize(window.width(), 1060)
            window.top_bar.help_button.click()
            window.help_panel.ensure_built()
            _wait(lambda: window.help_panel.isVisible() and window.help_panel.topic_id == "review")
            # Qt positions the search icon by hand inside the line edit, outside
            # the layout. Give its button the style's full height before measuring.
            search = window.help_panel.search_box
            for button in search.findChildren(QToolButton):
                height = button.minimumSizeHint().height()
                if button.height() < height <= search.height():
                    button.setMinimumHeight(height)
                    button.move(button.x(), (search.height() - height) // 2)
            folder.setText(caption(folder.text(), root))
            save(window, "help-panel")
            window.top_bar.help_button.click()
            window.resize(review_size)

            window.navigation.setCurrentRow(Workspace.DUPLICATES)
            workspace = window.duplicates_workspace
            _wait(
                lambda: (
                    workspace.group_model.rowCount() == len(SONGS)
                    and len(workspace.comparison.cards) == 4
                    and any(name == "preview" for name, _options in service.calls)
                    and not controller.busy()
                )
            )
            save(window, "duplicates")
            _library_picture(window, root, save)
        finally:
            _close(window)
    finally:
        factory.kw["bind"].dispose()


def _measured[Page: MeasuringPage](
    page_type: type[Page], rows: Sequence[MeasureRow], total: int, options: dict[str, object]
) -> Page:
    """The page on the readings of a finished measurement. Nothing is measured or written."""

    group = rows[0].group

    class Shown(page_type):  # type: ignore[misc, valid-type]
        def read_rows(self, *_arguments: object) -> MeasureRows:
            chips = {chip.value: 0 for chip in self.chips()}
            counts = {**chips, group: len(rows), "tagged": total - len(rows)}
            return MeasureRows(rows, len(rows), {name: counts[name] for name in chips}, extra=())

    service = FakeRuns(total=total)
    service.runs["guide"] = {
        "run_id": "guide",
        "operation": page_type.measure_operation,
        "arguments": {"request": options, "scope": options["scope"]},
        "status": "completed",
        "controls": {},
        "progress": {"done": total, "total": total, "percent": 100},
        "result": {},
    }
    page: Page = Shown(lambda: service)
    page.open_run("guide")
    _wait(lambda: page.stage == "review" and bool(page.model.rows))
    page.table.selectRow(0)
    return page


def _conversion_replies() -> SimpleNamespace:
    """Format conversion's count and plan of two invented WAV files, from their names alone."""

    items = [
        {
            "source": str(path.with_suffix(".wav")),
            "target": str(path),
            "status": "ready",
            "retire_source": True,
            "audio": {"verification": "identical_pcm"},
            "tag_note": "Copies title, artist, album and front cover.",
            "source_identity": {"size_bytes": size},
        }
        for path, size in zip(_TRACKS, (43_800_000, 38_100_000), strict=False)
    ]
    replies = {
        "library.convert_formats.plan": {"total": 1_204, "extensions": {".flac": 1_202, ".wav": 2}},
        "library.convert_formats.preview": {
            "confirmation_id": "guide-only",
            "location": "replace",
            "total": len(items),
            "items": items,
        },
    }
    return SimpleNamespace(
        derived_writes_allowed=lambda: True,
        invoke=lambda operation, _arguments, controls=None: replies[operation],
    )


def _tools(save: Callable[[QWidget, str], None]) -> None:
    # Supply just the preview replies. No page connects to an automation service.
    options = LevelingOptions()
    gains = [
        LevelingWorkbench._row(
            LevelingItem(
                source=Path(path),
                status="ready",
                gain_method=GainMethod.TAGS,
                track_gain_db=gain,
                true_peak_dbtp=peak,
                measured_lufs=options.target_lufs - gain,
                measured_peak_dbtp=peak - gain,
            ),
            options,
            "ready",
        )
        for path, gain, peak in ((_TRACKS[0], 2.1, -1.0), (_TRACKS[1], -1.3, -1.7))
    ]
    scope = {"paths": [str(path) for path in _TRACKS]}
    leveling = _measured(LevelingWorkbench, gains, 2, {"scope": scope})
    conversion = FormatConversionPage(_conversion_replies)
    reading = TempoKeyReading(
        1,
        str(_TRACKS[0]),
        "suggested",
        "measured",
        bpm=123.8,
        key="C minor",
        proposed={"bpm": 124, "initial_key": "Cm"},
        windows=3,
        bpm_agreements=3,
        key_agreements=2,
        places=(0.0, 94.0, 188.0),
    )
    listed = [tempo_key_workbench._row(reading, "suggested", TempoKeyChoice())]
    tempo = _measured(TempoKeyWorkbench, listed, 1, {"scope": {"paths": [str(_TRACKS[0])]}})
    try:
        conversion.open_selection((), UserSettings())
        _wait(conversion.plan_button.isEnabled)
        conversion.plan_button.click()
        _wait(conversion.write_button.isEnabled)
        for name, page in (
            ("audio-leveling-preview", leveling),
            ("format-conversion-preview", conversion),
            ("bpm-key-preview", tempo),
        ):
            _show(page, 1240, 860 if page is conversion else 560)
            save(page, name)
    finally:
        for page in (leveling, conversion, tempo):
            page.shutdown()
            _close(page)


def _dialogs(save: Callable[[QWidget, str], None]) -> None:
    parent = QWidget()
    mapping = _FolderMappingsDialog(
        parent,
        "Jellyfin",
        False,
        [
            {"local_root": str(MUSIC), "server_root": "/audio/music"},
            {"local_root": str(MUSIC / "Jazz"), "server_root": "/audio/jazz"},
        ],
        server="jellyfin",
    )
    try:
        _show(mapping, 900, 270)
        save(mapping, "media-servers-folders")
    finally:
        _close(mapping)
        _close(parent)

    with (
        patch.object(apply_example, "_ALBUMS", _ALBUMS),
        patch.object(
            apply_example.write_confirmation,
            "screen_geometry",
            return_value=QRect(0, 0, 1920, 1200),
        ),
    ):
        spec = apply_example._spec(36, problems=("1 file left out because it changed on disk.",))
        if len(spec.rows) != 101:
            raise RuntimeError("The example no longer matches the 101 changes in the guide.")
        dialog = StructuredWriteDialog(spec)
        try:
            _show(dialog, dialog.width(), dialog.height())
            _wait(lambda: dialog.panel.summary is not None)
            save(dialog, "apply-changes")
        finally:
            _close(dialog)


type Builder = Callable[[Path, UserSettings, Callable[[QWidget, str], None]], None]

# The views each builder takes, in the guide's order. A builder runs when any of its views is
# chosen; it takes the others too, without saving them.
_BUILDERS: tuple[tuple[tuple[str, ...], Builder], ...] = (
    (("review", "help-panel", "duplicates", "library"), _workspaces),
    (("media-servers-folders", "apply-changes"), lambda _root, _settings, save: _dialogs(save)),
    (
        ("audio-leveling-preview", "bpm-key-preview", "format-conversion-preview"),
        lambda _root, _settings, save: _tools(save),
    ),
    (("status-icon",), lambda root, _settings, save: guide_status_icon.capture(root, save)),
    (
        ("earlier-commands",),
        lambda root, _settings, save: guide_earlier_commands.capture(root, save),
    ),
    (
        ("album-picture-undo",),
        lambda root, _settings, save: guide_album_picture.capture(root, save),
    ),
    (
        ("home", "albums", "analytics", "genre-explorer", "settings", "guide"),
        lambda root, settings, save: guide_collection.capture(root, settings, save),
    ),
)


def render(base: Path, output: Path, views: Sequence[str] = VIEWS) -> None:
    if {view for chosen, _build in _BUILDERS for view in chosen} != set(VIEWS):
        raise RuntimeError("Every guide view needs exactly one builder.")
    application = QApplication([])
    application.setQuitOnLastWindowClosed(False)
    if not register_bundled_fonts().complete:
        raise RuntimeError("Install the bundled guide fonts before capturing.")
    with (
        patch.object(WindowBanners, "follow_provider_credentials", lambda *_: None),
        # The duplicate paths are fictional labels. Never open a file at one.
        patch.object(duplicates_controller, "read_media_embedded_front_cover", lambda _: None),
    ):
        for theme, setting in THEMES.items():
            root = base / theme
            root.mkdir()
            settings = UserSettings(
                theme=setting,
                worker_processes=1,
                backup_directory=str(root / "recovery"),
                apply_changes_immediately=False,
                embed_artwork=True,
                path_update_mode="keep_current",
                online_lookup_enabled=False,
                update_check_schedule="on_request",
            )
            # Native controls follow Windows' own light or dark mode. Show the matching pair,
            # whichever mode this PC uses.
            application.styleHints().setColorScheme(
                Qt.ColorScheme.Dark if setting == "midnight" else Qt.ColorScheme.Light
            )
            apply_appearance(application, settings.theme, settings.font_size)

            def save(widget: QWidget, name: str, current: str = theme) -> None:
                if name in views:
                    _save(widget, name, output, current)

            for chosen, build in _BUILDERS:
                if set(chosen) & set(views):
                    build(root, settings, save)
