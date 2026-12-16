"""Track details show unlisted indexed custom text without re-reading the file."""

from pathlib import Path

from mutagen.id3 import ID3, TIT2, TXXX
from sqlalchemy import delete

from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.custom_tag_values import CUSTOM_TAG_VALUES
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def test_track_details_show_indexed_custom_fields(qtbot, tmp_path: Path, monkeypatch) -> None:
    media = tmp_path / "Music"
    media.mkdir()
    track = media / "Title.mp3"
    track.write_bytes(mpeg_frames(layer=3))
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Title"]))
    tags.add(TXXX(encoding=3, desc="ShelfCode", text=["Cabinet A"]))
    tags.add(TXXX(encoding=3, desc="LongNote", text=["x" * 70_000]))
    tags.save(track)
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        service.add_root(media)
        service.scan(roots=[media])
        original = track.read_bytes()
        with service.session_factory.begin() as session:
            session.execute(delete(CUSTOM_TAG_VALUES))
        from beatneat.audio import tag_editor

        def refuse_read(*_args, **_kwargs):
            raise AssertionError("Library details tried to reopen the track")

        monkeypatch.setattr(tag_editor, "read_custom_tags", refuse_read)
        window = MainWindow(service.session_factory, user_settings=UserSettings())
        qtbot.addWidget(window)
        monkeypatch.setattr(window, "_create_ui_automation_service", lambda: service)
        window.show()
        window.shell.open_workspace(Workspace.LIBRARY)
        workspace = window.library_workspace
        workspace.track_details_toggle.setChecked(True)
        table = window.library_page.inventory_table
        table.setCurrentIndex(window.inventory_model.index(0, 0))
        menu = workspace.column_menu()
        action = next(
            item for item in menu.actions() if item.objectName() == "indexCustomTagsAction"
        )
        qtbot.waitUntil(
            lambda: any(
                "Index custom tags" in value for _, value in workspace.track_details.fields
            ),
            timeout=5_000,
        )
        action.trigger()
        qtbot.waitUntil(
            lambda: (
                (
                    "Custom fields",
                    "LongNote: Too long to show\nShelfCode: Cabinet A",
                )
                in workspace.track_details.fields
            ),
            timeout=5_000,
        )
        assert track.read_bytes() == original
        window.close()
    finally:
        service.close()
