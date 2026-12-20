"""Folder artwork keeps its guarded quarantine and Plex actions on the five-step page."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QShortcut
from PySide6.QtWidgets import QFileDialog
from tests.unit.application.test_v0743_folder_art import club_style, cover_image, write_track

from beatneat.application.cover_fact_reader import read_front_picture
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.folder_art_operations import FolderArtOperations
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.ui.folder_art_panel import FolderArtworkPanel
from beatneat.ui.job_choices import answer_with
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.tool_adapters_folder_art import FolderArtworkTool
from beatneat.ui.tool_catalog import ADAPTERS
from beatneat.ui.tool_run import ToolRunPage


def test_folder_page_audits_quarantines_and_restores_reviewed_paths(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(FolderArtOperations, "network_path", lambda _path: True)
    folder = club_style(tmp_path / "Music")
    image = folder / "Folder.jpg"
    original = image.read_bytes()
    confirmed = []
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as service:
        backup = tmp_path / "Recovery"
        backup.mkdir()
        service.update_settings({"backup_directory": str(backup)})
        page = ToolRunPage(
            lambda: service, confirm=lambda _parent, spec: not confirmed.append(spec)
        )
        qtbot.addWidget(page)
        page.open_tool(ADAPTERS["folder_art"], last_audit=None)
        page.set_filter_values({"folder": str(folder), "recursive": False})
        page.audit()
        qtbot.waitUntil(lambda: bool(page.rows) and not page.busy, timeout=10_000)
        assert page.picture_panel is not None
        assert page.rows[0].key == str(folder)
        assert "albums" in page.rows[0].why.lower()
        assert image.read_bytes() == original

        page.run_action("quarantine")
        qtbot.waitUntil(lambda: not image.exists() and not page.busy, timeout=10_000)
        assert len(confirmed) == 1 and confirmed[0].kind == "remove"
        assert "Folder.jpg" in confirmed[0].plain_text()
        assert page.undo_button.isEnabled()
        page.undo()
        qtbot.waitUntil(lambda: image.exists() and not page.busy, timeout=10_000)
        assert image.read_bytes() == original
        assert len(confirmed) == 2


def _audit_page(
    qtbot: Any, service: AutomationService, folder: Path, *, recursive: bool = False
) -> ToolRunPage:
    page = ToolRunPage(lambda: service, confirm=lambda *_args: True)
    qtbot.addWidget(page)
    page.open_tool(FolderArtworkTool(), last_audit=None)
    page.set_filter_values({"folder": str(folder), "recursive": recursive})
    page.resize(1366, 768)
    page.show()
    page.audit()
    qtbot.waitUntil(lambda: bool(page.rows) and not page.busy, timeout=15_000)
    return page


def test_replacing_the_folder_panel_releases_its_table_shortcuts(qtbot: Any) -> None:
    page = ToolRunPage(lambda: None)
    qtbot.addWidget(page)
    page.open_tool(FolderArtworkTool(), last_audit=None)
    shortcuts = page.results_splitter.findChildren(QShortcut)
    assert shortcuts and all(shortcut.isEnabled() for shortcut in shortcuts)

    page.open_tool(FolderArtworkTool(), last_audit=None)

    assert all(not shortcut.isEnabled() for shortcut in shortcuts)
    assert len(
        [
            shortcut
            for shortcut in page.results_splitter.findChildren(QShortcut)
            if shortcut.isEnabled()
        ]
    ) == len(shortcuts)


@pytest.mark.parametrize(
    ("width", "height", "theme"), [(1366, 768, "midnight"), (1920, 1080, "light")]
)
def test_review_keys_and_filters_keep_approved_folders(
    qtbot: Any, tmp_path: Path, width: int, height: int, theme: str
) -> None:
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as service:
        library = tmp_path / "Albums"
        for index in range(40):
            folder = library / f"Album {index + 1:02}"
            small = cover_image(index, size=200)
            write_track(
                folder / "01 Song.mp3", album=folder.name, artist="Example Act", cover=small
            )
            (folder / "Folder.jpg").write_bytes(cover_image(index, size=400))
        page = _audit_page(qtbot, service, library, recursive=True)
        page.resize(width, height)
        page.setStyleSheet(stylesheet_for_theme(theme))
        panel = page.picture_panel
        assert isinstance(panel, FolderArtworkPanel)
        assert page.table.rowCount() == 40
        assert "200" in panel.now_words.text() and "400" in panel.proposed_words.text()
        qtbot.waitUntil(lambda: panel.proposed.width() == (192 if width == 1366 else 340))
        page.activateWindow()
        page.table.setFocus()
        qtbot.keyClick(page.table, Qt.Key.Key_A)
        qtbot.waitUntil(lambda: len(page.checked_rows()) == 1)
        assert panel.similar.isVisible()
        panel.similar.click()
        assert len(page.checked_rows()) == 40
        page.set_filter_values({"state": "waiting"})
        assert page.table.rowCount() == 0 and page.preview_button.isEnabled()
        page.set_filter_values({"state": "approved"})
        assert page.table.rowCount() == 40


def test_exact_folder_without_art_keeps_saved_intake_protection(qtbot: Any, tmp_path: Path) -> None:
    intake = tmp_path / "For Review"
    folder = intake / "Album"
    write_track(folder / "01 Song.mp3", album="Album", artist="Example Act")
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as service:
        service.update_settings({"intake_folders": [str(intake)]})
        page = _audit_page(qtbot, service, folder)
        panel = page.picture_panel
        assert isinstance(panel, FolderArtworkPanel)
        assert "managed by hand" in panel.reason.text()
        assert not panel.own.isVisible()
        assert not page.preview_button.isEnabled()


def test_no_cover_can_stay_unresolved_or_use_a_local_image(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "Album"
    track = write_track(folder / "01 Song.mp3", album="Album", artist="Example Act")
    (folder / "Folder.jpg").write_bytes(b"invalid JPEG")
    chosen = tmp_path / "Selected cover.jpg"
    chosen.write_bytes(cover_image(33, size=500))
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as service:
        page = _audit_page(qtbot, service, folder)
        panel = page.picture_panel
        assert isinstance(panel, FolderArtworkPanel)
        assert "No usable front cover" in panel.reason.text()
        assert not panel.use.isEnabled() and panel.find_image.isVisible()
        assert not page.preview_button.isEnabled()
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (str(chosen), ""))
        panel.own.click()
        qtbot.waitUntil(lambda: panel.use.isEnabled())
        assert "500" in panel.proposed_words.text()
        panel.use.click()
        assert page.preview_button.isEnabled()
        assert read_front_picture(track) is None


def test_ten_renditions_and_mixed_embeds_use_the_picture_strip(qtbot: Any, tmp_path: Path) -> None:
    folder = tmp_path / "Album"
    names = (
        "Folder.jpg",
        "Cover.jpg",
        "Front.jpg",
        "Album.jpg",
        "Default.jpg",
        "Thumb.jpg",
        "Poster.jpg",
    )
    for index, name in enumerate(names):
        folder.mkdir(exist_ok=True)
        (folder / name).write_bytes(cover_image(1, size=300 + index * 24))
    for index in range(3):
        write_track(
            folder / f"0{index + 1} Song.mp3",
            album="Album",
            artist="Example Act",
            cover=cover_image(1 if index == 0 else 8, size=600 + index * 44),
        )
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as service:
        page = _audit_page(qtbot, service, folder)
        panel = page.picture_panel
        assert isinstance(panel, FolderArtworkPanel)
        assert "10 cover renditions" in panel.strip_title.text()
        assert "2 different pictures" in panel.strip_title.text()
        assert "1 track" in panel.now_words.text()
        assert "different covers" in panel.reason.text()
        assert panel.all_covers.isVisible() and panel.all_covers.text() == "All 10…"


def test_generated_stand_in_is_previewed_and_written_offline(qtbot: Any, tmp_path: Path) -> None:
    from mutagen.id3 import ID3

    from beatneat.application.scan_service import ScanService
    from beatneat.audio.media import inspect_media
    from beatneat.domain.scope import OperationScope, ScanRoot

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-stand-in")
    track = seed.source_path
    tags = ID3(track)
    tags.delall("APIC")
    tags.save(track)
    (track.parent / "Folder.jpg").write_bytes(b"invalid JPEG")
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {"online_lookup_enabled": False, "representative_cover_generated": True}
        )
        ScanService(service.session_factory, inspector=inspect_media).scan(
            OperationScope(roots=(ScanRoot(track.parent, recursive=False),))
        )
        page = _audit_page(qtbot, service, track.parent)
        panel = page.picture_panel
        assert isinstance(panel, FolderArtworkPanel)
        panel.find_image.click()
        qtbot.waitUntil(lambda: panel.use.isEnabled())
        assert "Generated" in panel.proposed_words.text()
        panel.use.click()
        page.preview()
        qtbot.waitUntil(lambda: not page.busy)
        assert page.apply_button.isEnabled(), page.log.toPlainText()
        assert read_front_picture(track) is None
        page.apply()
        qtbot.waitUntil(lambda: not page.busy and page.undo_button.isEnabled())
        assert read_front_picture(track) is not None


def test_folder_cover_explains_why_the_only_song_cannot_be_written(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-folder-cover")
    (seed.media_directory / "Folder.jpg").write_bytes(cover_image(7, size=450))
    with closing(AutomationService.open(seed.app_paths)) as service:
        page = _audit_page(qtbot, service, seed.media_directory)
        panel = page.picture_panel
        assert isinstance(panel, FolderArtworkPanel)
        panel.use.click()
        skipped = {"path": str(seed.source_path), "reason": "unreadable", "message": "Empty file."}
        monkeypatch.setattr(
            service,
            "preview_cover_only",
            lambda *_args, **_kwargs: {"confirmation_id": None, "skipped_covers": [skipped]},
        )
        preview = FolderArtworkTool().preview(service, page.checked_rows())
        assert preview.count == 0 and preview.spec is None
        assert any(seed.source_path.name in line and "Empty file" in line for line in preview.lines)


def test_a_folder_cover_writes_only_after_preview_and_undo_restores_exact_bytes(
    qtbot: Any, tmp_path: Path
) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-folder-cover")
    image = seed.media_directory / "Folder.jpg"
    image.write_bytes(cover_image(7, size=450))
    before = seed.source_path.read_bytes()
    with closing(AutomationService.open(seed.app_paths)) as service:
        page = _audit_page(qtbot, service, seed.media_directory)
        panel = page.picture_panel
        assert isinstance(panel, FolderArtworkPanel)
        panel.use.click()
        assert page.preview_button.isEnabled() and not page.apply_button.isEnabled()
        page.preview()
        qtbot.waitUntil(lambda: not page.busy, timeout=10_000)
        assert seed.source_path.read_bytes() == before
        assert page.apply_button.isEnabled(), page.message_label.text()
        page.apply()
        qtbot.waitUntil(lambda: not page.busy and page.undo_button.isEnabled(), timeout=10_000)
        assert read_front_picture(seed.source_path).data == image.read_bytes()
        page.undo()
        qtbot.waitUntil(lambda: not page.busy and not page.undo_button.isEnabled(), timeout=10_000)
        assert seed.source_path.read_bytes() == before


def test_changed_picture_fails_closed_after_preview(qtbot: Any, tmp_path: Path) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-folder-cover")
    image = seed.media_directory / "Folder.jpg"
    image.write_bytes(cover_image(10, size=450))
    before = seed.source_path.read_bytes()
    with closing(AutomationService.open(seed.app_paths)) as service:
        page = _audit_page(qtbot, service, seed.media_directory)
        panel = page.picture_panel
        assert isinstance(panel, FolderArtworkPanel)
        panel.use.click()
        page.preview()
        qtbot.waitUntil(lambda: not page.busy and page.apply_button.isEnabled(), timeout=10_000)
        image.write_bytes(cover_image(11, size=450))
        page.apply()
        qtbot.waitUntil(lambda: not page.busy, timeout=10_000)
        assert seed.source_path.read_bytes() == before
        assert "changed" in page.message_label.text()
        assert not page.undo_button.isEnabled()


def test_reopen_offers_quarantine_undo_before_an_audit(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(FolderArtOperations, "network_path", lambda _path: True)
    folder = club_style(tmp_path / "Music")
    image = folder / "Folder.jpg"
    before = image.read_bytes()
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as service:
        backup = tmp_path / "Recovery"
        backup.mkdir()
        service.update_settings({"backup_directory": str(backup)})
        preview = service.preview_folder_art_quarantine([folder])
        service.execute_folder_art_quarantine([folder], confirmation_id=preview["confirmation_id"])
        assert not image.exists()
        page = ToolRunPage(lambda: service, confirm=lambda *_args: True)
        qtbot.addWidget(page)
        page.open_tool(FolderArtworkTool(), last_audit=None)
        qtbot.waitUntil(lambda: page.undo_button.isEnabled(), timeout=10_000)
        assert not page.rows
        page.undo()
        qtbot.waitUntil(lambda: not page.busy and image.exists(), timeout=10_000)
        assert image.read_bytes() == before


def test_many_albums_show_individual_posters_and_keep_plex_repair(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    folder = tmp_path / "Music" / "Mixed albums"
    for index in range(132):
        write_track(
            folder / f"{index + 1:03} Song.mp3",
            album=f"Album {index + 1:03}",
            artist="Example Act",
            cover=cover_image(index, size=96) if index < 4 else None,
        )
    (folder / "Folder.jpg").write_bytes(cover_image(139, size=600))
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as service:
        settings = service._settings().model_copy(update={"plex_enabled": True})
        monkeypatch.setattr(service, "_settings", lambda: settings)
        previewed = []
        executed = []

        def repair_preview(folders: list[Path]) -> dict[str, Any]:
            previewed.extend(folders)
            return {
                "confirmation_id": "fixture-confirmation",
                "upload_count": 4,
                "refresh_count": 128,
                "actions": [],
                "albums": [{"album": "Album 001", "action": "upload_embedded_cover"}],
            }

        def repair_execute(folders: list[Path], *, confirmation_id: str, **_options: Any) -> Any:
            executed.append((folders, confirmation_id))
            return {
                "outcome_counts": {"uploaded_verified": 4},
                "needs_cover_count": 128,
                "albums": [
                    {"album": "Album 132", "outcome": "needs_cover", "album_artist": "Example Act"}
                ],
            }

        monkeypatch.setattr(service, "preview_plex_folder_art_repair", repair_preview)
        monkeypatch.setattr(service, "execute_plex_folder_art_repair", repair_execute)
        page = _audit_page(qtbot, service, folder)
        panel = page.picture_panel
        assert isinstance(panel, FolderArtworkPanel)
        assert panel.strip_title.text() == "132 albums in this folder"
        assert "128 albums need a cover" in panel.proposed_words.text()
        assert not panel.proposed.pixmap().isNull()
        assert panel.all_covers.text() == "All 132…"
        assert panel.quarantine.isVisible() and panel.repair.isVisible()
        panel.repair.click()
        qtbot.waitUntil(lambda: bool(executed) and not page.busy, timeout=10_000)
        assert previewed == [folder]
        assert executed == [([folder], "fixture-confirmation")]
        assert "Album 132" in page.log.toPlainText()


def test_saved_opt_in_finds_a_checked_same_album_image_destination_outside_the_audit(
    qtbot: Any, tmp_path: Path
) -> None:
    from shutil import copyfile

    from beatneat.application.scan_service import ScanService
    from beatneat.audio.media import inspect_media
    from beatneat.domain.scope import OperationScope, ScanRoot

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-art-scope")
    second_track = seed.media_directory / "Second album folder" / "02 Song.mp3"
    second_track.parent.mkdir()
    copyfile(seed.source_path, second_track)
    (seed.media_directory / "Cover.jpg").write_bytes(cover_image(5, size=600))
    with closing(AutomationService.open(seed.app_paths)) as service:
        ScanService(service.session_factory, inspector=inspect_media).scan(
            OperationScope(roots=(ScanRoot(seed.media_directory, recursive=True),))
        )
        service.update_settings(
            {"artwork_max_dimension": 300, "artwork_preserve_capped_originals": True}
        )
        page = _audit_page(qtbot, service, seed.media_directory)
        panel = page.picture_panel
        assert isinstance(panel, FolderArtworkPanel)
        assert not panel.include_siblings.isVisible()
        service.update_settings({"folder_art_find_album_folders_outside_audit": True})
        page.audit()
        qtbot.waitUntil(lambda: not page.busy and panel.include_siblings.isVisible())
        assert page.table.rowCount() == 1
        assert panel._sibling_paths() == (second_track,)
        assert not page.checked_rows()
        assert not (second_track.parent / "Folder.jpg").exists()
        service.update_settings({"intake_folders": [str(second_track.parent)]})
        page.audit()
        qtbot.waitUntil(lambda: not page.busy)
        assert not panel.include_siblings.isVisible()
        assert panel._sibling_paths() == ()


def test_embedded_donor_changed_after_preview_does_not_write_its_sibling(
    qtbot: Any, tmp_path: Path
) -> None:
    from shutil import copyfile

    from mutagen.id3 import APIC, ID3

    from beatneat.application.scan_service import ScanService
    from beatneat.audio.media import inspect_media
    from beatneat.domain.scope import OperationScope, ScanRoot

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-art-donor")
    donor = seed.media_directory / "Z Folder donor.mp3"
    copyfile(seed.source_path, donor)
    tags = ID3(donor)
    tags.setall("APIC", [APIC(mime="image/jpeg", type=3, data=cover_image(6, size=500))])
    tags.save(donor)
    original = seed.source_path.read_bytes()
    with closing(AutomationService.open(seed.app_paths)) as service:
        ScanService(service.session_factory, inspector=inspect_media).scan(
            OperationScope(roots=(ScanRoot(seed.media_directory, recursive=True),))
        )
        page = _audit_page(qtbot, service, seed.media_directory)
        panel = page.picture_panel
        assert isinstance(panel, FolderArtworkPanel)
        panel.use.click()
        page.preview()
        qtbot.waitUntil(lambda: not page.busy)
        assert page.apply_button.isEnabled(), page.log.toPlainText() or panel.reason.text()
        with donor.open("ab") as handle:
            handle.write(b"the original picture is still present, but the file changed")
        page.apply()
        qtbot.waitUntil(lambda: not page.busy, timeout=10_000)
        assert seed.source_path.read_bytes() == original
        assert not page.undo_button.isEnabled()
        assert "holding the reviewed cover changed" in page.message_label.text()


@pytest.mark.parametrize("interrupt", ["pause", "cancel", "pause_then_cancel"])
def test_folder_cover_run_continues_after_the_first_finished_folder(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, interrupt: str
) -> None:
    from shutil import copyfile
    from threading import Event

    from mutagen.id3 import ID3, TALB

    from beatneat.application.scan_service import ScanService
    from beatneat.audio.media import inspect_media
    from beatneat.domain.scope import OperationScope, ScanRoot

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-art-run")
    second_track = seed.media_directory / "Second album folder" / "02 Song.mp3"
    second_track.parent.mkdir()
    copyfile(seed.source_path, second_track)
    tags = ID3(second_track)
    tags.setall("TALB", [TALB(encoding=3, text=["Second album"])])
    tags.save(second_track)
    second_original = second_track.read_bytes()
    for index, folder in enumerate((seed.media_directory, second_track.parent)):
        (folder / "Folder.jpg").write_bytes(cover_image(16 + index, size=500))

    with closing(AutomationService.open(seed.app_paths)) as service:
        ScanService(service.session_factory, inspector=inspect_media).scan(
            OperationScope(roots=(ScanRoot(seed.media_directory, recursive=True),))
        )
        hold, confirmed_control = Event(), Event()
        executed = []
        execute = service._execute_confirmed_artwork_plan
        method = "cancel_operation_run" if interrupt == "cancel" else "pause_operation_run"
        control = getattr(service, method)

        def write(plan: Any, **options: Any) -> dict[str, Any]:
            executed.append(plan.source)
            if len(executed) == 1:
                assert hold.wait(8)
            return execute(plan, **options)

        def request(run_id: str) -> dict[str, Any]:
            result = control(run_id)
            confirmed_control.set()
            return result

        monkeypatch.setattr(service, "_execute_confirmed_artwork_plan", write)
        monkeypatch.setattr(service, method, request)
        page = _audit_page(qtbot, service, seed.media_directory, recursive=True)
        confirmed = []
        page._confirm = lambda _parent, spec: not confirmed.append(spec)
        panel = page.picture_panel
        assert isinstance(panel, FolderArtworkPanel)
        for row in page.rows:
            assert page.select_key(row.key)
            panel.use.click()
        page.preview()
        qtbot.waitUntil(lambda: not page.busy)
        assert page.apply_button.isEnabled(), page.log.toPlainText()
        page.apply()
        try:
            qtbot.waitUntil(lambda: len(executed) == 1)
            button = page.cancel_button if interrupt == "cancel" else page.pause_button
            assert button.isEnabled() and button.isVisible()
            # 0.8.61: Cancel asks first; the question says the written files stay, with Undo.
            with answer_with(cancel=True) as asked:
                button.click()
            assert bool(asked) == (interrupt == "cancel")
            if asked:
                assert "Undo can still put them back" in asked[-1].detail
            qtbot.waitUntil(confirmed_control.is_set)
        finally:
            hold.set()
        if interrupt == "cancel":
            # Cancel: the first folder's cover stays written (with its Undo); nothing is left
            # to continue and the second folder is untouched. The cover write and the run's end
            # take longer on a loaded computer (0.8.61 matrix), hence the longer wait.
            qtbot.waitUntil(lambda: not page.busy, timeout=20_000)
            assert not page.continue_button.isVisible()
            assert executed == [seed.source_path]
            assert second_track.read_bytes() == second_original
            assert page.message_label.text().startswith("Cancelled")
            assert page.undo_button.isEnabled()
            return
        qtbot.waitUntil(lambda: not page.busy and page.continue_button.isVisible(), timeout=20_000)
        assert len(executed) == 1
        assert second_track.read_bytes() == second_original
        if interrupt == "pause_then_cancel":
            # 0.8.61: a paused write can be cancelled: its run ends, nothing is left to
            # continue, and the written cover keeps its Undo.
            assert page.cancel_button.isVisible() and page.cancel_button.isEnabled()
            with answer_with(cancel=True) as asked:
                page.cancel_button.click()
            assert asked and "Undo can still put them back" in asked[-1].detail
            qtbot.waitUntil(lambda: not page.continue_button.isVisible(), timeout=20_000)
            assert page.message_label.text().startswith("Cancelled.")
            assert executed == [seed.source_path] and page.undo_button.isEnabled()
            run = service.list_operation_runs(operation="artwork.cover_only_batch.execute")
            assert run["runs"][0]["status"] == "cancelled"
            return
        page.continue_button.click()
        qtbot.waitUntil(lambda: not page.busy and not page.continue_button.isVisible())
        assert executed == [seed.source_path, second_track]
        assert (
            read_front_picture(second_track).data
            == (second_track.parent / "Folder.jpg").read_bytes()
        )
        assert len(confirmed) == 1
        if interrupt == "pause":
            undo = service.undo_artwork
            requested = []

            def undo_with_one_blocked(operation_id: str) -> dict[str, Any]:
                requested.append(operation_id)
                if len(requested) == 1:
                    raise ValueError("Recovery is temporarily blocked.")
                return undo(operation_id)

            monkeypatch.setattr(service, "undo_artwork", undo_with_one_blocked)
            page.undo()
            qtbot.waitUntil(lambda: not page.busy and len(requested) == 2)
            assert page.undo_button.isEnabled()
            page.undo()
            qtbot.waitUntil(lambda: not page.busy and not page.undo_button.isEnabled())
            assert requested == [requested[0], requested[1], requested[0]]
            assert second_track.read_bytes() == second_original


def test_folder_picture_controls_follow_the_first_and_later_rows(qtbot: Any) -> None:
    from dataclasses import replace

    from PySide6.QtGui import QAccessible

    from beatneat.ui.folder_art_review import FolderPicture, FolderReview
    from beatneat.ui.tool_adapters_folder_art import review_row

    page = ToolRunPage(lambda: None)
    qtbot.addWidget(page)
    page.open_tool(FolderArtworkTool(), last_audit=None)
    page.show()
    panel = page.picture_panel
    assert isinstance(panel, FolderArtworkPanel)

    def check_empty() -> None:
        for control in (panel.all_covers, panel.strip, panel.strip_title):
            assert control.isHidden()
            assert QAccessible.queryAccessibleInterface(control).state().invisible
        page.setFocus()
        for _ in range(40):
            qtbot.keyClick(page.focusWidget() or page, Qt.Key.Key_Tab)
            assert not panel.all_covers.hasFocus()
            assert not panel.strip.hasFocus()

    check_empty()
    folder = Path("Album")
    covers = tuple(
        FolderPicture(folder / f"Image{i}.jpg", "file", (str(i), "0", 600, 600, 200), b"")
        for i in range(9)
    )
    review = FolderReview(
        folder=folder,
        facts={
            "classification": "single_album",
            "album_count": 1,
            "manual_lane": False,
            "untitled_track_count": 0,
            "unread_track_count": 0,
            "eligible_for_quarantine": False,
        },
        paths=(folder / "Track.mp3",),
        now=None,
        candidates=covers,
        counts=(),
        distinct_pictures=len(covers),
        preferred_pixels=600,
        cap=1200,
        preserve_original=True,
        save_back=False,
        save_discs=False,
        plex_enabled=False,
    )
    panel.show_row(review_row(review))
    assert panel.all_covers.isVisible() and panel.all_covers.text()
    assert panel.strip.isVisible() and panel.strip_title.isVisible()
    assert not QAccessible.queryAccessibleInterface(panel.all_covers).state().invisible
    panel.show_row(review_row(replace(review, candidates=covers[:1], distinct_pictures=1)))
    assert panel.all_covers.isHidden() and panel.strip.isVisible()
    panel.show_row(review_row(replace(review, candidates=(), distinct_pictures=0)))
    check_empty()
