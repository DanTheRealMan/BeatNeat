"""After a write, album details must follow the remaining selection and Review."""

from sqlalchemy import create_engine
from tests.ui.test_v08xav_albums_view import (
    _open_albums,
    _select,
    _window,
)
from tests.ui.test_v08xav_albums_view import seeded as seeded
from tests.ui.test_v08xav_albums_view import session_factory as session_factory


def test_library_words_and_more_groups(qtbot, session_factory, seeded):
    from beatneat.ui.library_labels import badge_word, pipeline_label

    window = _window(qtbot, session_factory)
    try:
        bar = window.library_workspace.selection_actions
        bar.more_menu.aboutToShow.emit()
        assert len([a for a in bar.more_menu.actions() if a.menu()]) >= 4
        assert badge_word("read") == "Scanned"
        assert pipeline_label("read") == "Tags read"
    finally:
        window.close()


def test_cover_choice_alone_after_undo_is_not_a_waiting_approval():
    from beatneat.application.album_index import _APPROVED_COVERS

    with create_engine("sqlite://").begin() as connection:
        for statement in (
            "CREATE TABLE inventory_records (id, artwork_count, review_state)",
            "CREATE TABLE reviewer_decisions (id, inventory_record_id, kind, document)",
            "CREATE TABLE reviewer_decision_events (decision_id, event)",
            "INSERT INTO inventory_records VALUES (1,0,'not_ready'),(2,0,'approved')",
            "INSERT INTO reviewer_decisions VALUES (1,1,'cover','{}'),(2,2,'cover','{}')",
        ):
            connection.exec_driver_sql(statement)
        assert list(connection.scalars(_APPROVED_COVERS)) == [2]


def test_no_selection_hides_details_and_filter_explains_missing_covers(
    qtbot, session_factory, seeded
):
    from beatneat.ui.albums_view import album_filter_label

    window = _window(qtbot, session_factory)
    try:
        controller = _open_albums(qtbot, window)
        view = window.albums_view
        _select(controller, "Live at the Orpheum")
        qtbot.waitUntil(lambda: view.album_track_list.count() == 2)
        view.grid.clearSelection()
        assert view.album_tracks.isHidden()
        assert "cover" in album_filter_label("some_missing").lower()
    finally:
        window.close()


def test_tagged_total_survives_switch_to_list(qtbot, session_factory, seeded):
    from sqlalchemy import update

    from beatneat.db.models import InventoryRecordModel
    from beatneat.ui.albums_view import COMPLETENESS_COLUMN, COMPLETENESS_LABEL_ROLE

    with session_factory.begin() as s:
        for n, path in enumerate(seeded, 1):
            s.execute(
                update(InventoryRecordModel)
                .where(InventoryRecordModel.path == str(path))
                .values(track_total=len(seeded), track_number=n, disc_number=1, disc_total=1)
            )
    window = _window(qtbot, session_factory)
    try:
        controller = _open_albums(qtbot, window)
        model = controller.view.model
        model.set_completeness({})
        index = model.index(0, COMPLETENESS_COLUMN)
        assert index.data(COMPLETENESS_LABEL_ROLE)
        assert index.data() == index.data(COMPLETENESS_LABEL_ROLE)
    finally:
        window.close()
