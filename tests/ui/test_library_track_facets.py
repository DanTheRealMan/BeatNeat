from pathlib import Path
from typing import Any

from sqlalchemy import update
from tests.ui.test_v08xl_library_refresh import _seed

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def test_quality_genre_year_and_needs_combine_on_the_library_table(
    qtbot: Any, tmp_path: Path
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    paths = _seed(factory, tmp_path / "Music")
    with factory.begin() as session:
        session.execute(
            update(InventoryRecordModel).values(
                metadata_state="read", artwork_count=1, genre="City Pop", year=2002
            )
        )
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.path == str(paths[1]))
            .values(artwork_count=0)
        )
    window = MainWindow(factory)
    qtbot.addWidget(window)
    try:
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        page = window.library_page
        workspace = window.library_workspace
        model = window.inventory_model
        generation = model.inventory_revision
        workspace.inventory_quality_filter.setCurrentIndex(
            workspace.inventory_quality_filter.findData("lossless")
        )
        workspace.inventory_genre_filter.setText("city pop")
        workspace.inventory_year_filter.setText("2002")
        workspace.inventory_needs_filter.setCurrentIndex(
            workspace.inventory_needs_filter.findData("no_cover")
        )
        qtbot.waitUntil(lambda: model.total_rows == 1)
        assert model.record_at(0).path == paths[1]
        browse = model.inventory_filter.browse
        assert (browse.quality, browse.genre, browse.year, browse.need) == (
            "lossless",
            "city pop",
            2002,
            "no_cover",
        )

        page.clear_inventory_filters()
        qtbot.waitUntil(lambda: model.total_rows == 3)
        assert not model.inventory_filter.browse.active
        assert model.inventory_revision == generation
        model.reload()
        assert model.inventory_revision == generation + 1
    finally:
        window.close()
