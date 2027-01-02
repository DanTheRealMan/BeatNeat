from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select, update
from tests.ui.test_v08xl_library_refresh import _seed

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import InventoryRecordModel
from beatneat.ui.library_workspace import INVENTORY_NEEDS_COLUMN, LIBRARY_NEEDS_ROLE
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.track_context_menu import TrackGroup, TrackMenuItem, TrackMenuSpec


def test_track_inspector_follows_single_and_album_selections(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed(factory, tmp_path / "Music")
    with factory.begin() as session:
        session.execute(
            update(InventoryRecordModel).values(
                title="A track", album="One album", artist="Neon Atlas", album_artist="Neon Atlas"
            )
        )
    window = MainWindow(factory)
    qtbot.addWidget(window)
    try:
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        window.show()
        pane = window.library_workspace.track_details
        table = window.library_page.inventory_table
        table.selectRow(0)
        assert pane.track_heading.text() == "A track"
        assert pane.track_subtitle.text() == "Neon Atlas"
        assert pane.album.text() == "One album"
        assert window.library_workspace.play_button.isVisible()
        assert window.library_workspace.tag_editor_button.isEnabled()
        assert any(label == "Full path" for label, _value in pane.fields)

        table.selectAll()
        assert pane.track_heading.text() == "3 tracks selected"
        assert pane.track_subtitle.text() == "Looks like one album"
        assert window.library_workspace.research_button.isVisible()
        assert not pane.file_block.isVisible()
        assert table.currentIndex().isValid()
        table.clearSelection()
        assert pane.empty_label.isVisible()
        assert not pane.fields
    finally:
        window.close()


def test_fix_for_indexed_need_uses_the_exact_track_and_existing_route(
    qtbot: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed(factory, tmp_path / "Music")
    with factory.begin() as session:
        session.execute(update(InventoryRecordModel).values(metadata_state="read", artwork_count=0))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    seen = []

    def route() -> TrackMenuSpec:
        paths = window.library_actions_controller.selected_inventory_paths()
        return TrackMenuSpec(
            "Library",
            len(paths),
            (
                TrackMenuItem(
                    "write_cover", TrackGroup.COVERS, "Write a cover", lambda: seen.append(paths)
                ),
            ),
        )

    monkeypatch.setattr(window.track_menu_controller, "library_menu", route)
    try:
        page = window.library_page
        record = window.inventory_model.record_at(1)
        page.inventory_table.selectAll()
        menu = page._need_menu(1)
        assert menu is not None
        fix = next(action for action in menu.actions() if action.text() == "Fix no cover…")
        fix.trigger()
        assert seen == [(record.path,)]
    finally:
        window.close()


def test_advanced_needs_open_the_track_album_and_exact_fingerprint_review(
    qtbot: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    paths = _seed(factory, tmp_path / "Music")
    with factory.begin() as session:
        work = IdentificationWorkRepository(session)
        for number, path in enumerate(paths[:2], start=1):
            row = session.scalar(
                select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
            )
            assert row is not None
            row.album_artist = "Neon Atlas"
            row.album = "One album"
            row.metadata_state = "read"
            row.track_number, row.track_total = number, 3
            work.attach_fingerprint(
                inventory_record_id=row.id,
                fingerprint_payload="synthetic fingerprint",
                duration_seconds=180.0,
                generated_at=datetime(2026, 11, 26, tzinfo=UTC),
                algorithm_version="2",
            )
    window = MainWindow(factory)
    qtbot.addWidget(window)
    try:
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        model = window.inventory_model
        row_number = next(i for i in range(model.rowCount()) if model.record_at(i).path == paths[0])
        needs = model.index(row_number, INVENTORY_NEEDS_COLUMN).data(LIBRARY_NEEDS_ROLE)
        assert ("similar_audio", "Sounds like 1 other") in needs
        assert ("incomplete_album", "Missing from album") in needs
        page = window.library_page
        menu = page._need_menu(row_number)
        assert menu is not None
        next(action for action in menu.actions() if action.text() == "Fix similar audio…").trigger()
        look_alikes = window.look_alikes_controller.page
        assert window.workspace_stack.currentIndex() == Workspace.TOOLS
        assert look_alikes.model.rowCount() == 1 and look_alikes.in_group
        assert paths[0] in [card.path for card in look_alikes.group.cards]
        assert look_alikes.marked_copies() == ()
        assert not look_alikes.bar.apply_button.isEnabled()
        look_alikes.header.back_button.click()
        assert window.workspace_stack.currentIndex() == Workspace.LIBRARY

        revealed = []
        monkeypatch.setattr(
            window.albums_controller, "reveal_path", lambda path: revealed.append(path) or True
        )
        next(
            action for action in menu.actions() if action.text() == "Fix missing from album…"
        ).trigger()
        assert window.library_workspace.library_view == "albums"
        assert revealed == [paths[0]]
    finally:
        window.close()
