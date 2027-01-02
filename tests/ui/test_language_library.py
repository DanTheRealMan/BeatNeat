"""The Library presents the draft language without changing data, IDs or actions."""

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QLabel
from sqlalchemy import update
from tests.ui.test_v08xl_library_refresh import _seed

from beatneat.application.album_index import AlbumEntry
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.library_workspace import (
    INVENTORY_NEEDS_COLUMN,
    INVENTORY_TITLE_COLUMN,
    LIBRARY_NEEDS_ROLE,
    PipelineCounts,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.page_controls import PageControls
from beatneat.ui.track_context_menu import build_track_menu


@pytest.mark.parametrize(
    "language,known,unknown",
    [
        ("de", "Seite 2 von 12.345", "Seite 2"),
        ("fr", "Page 2 sur 12\u202f345", "Page 2"),
        ("es", "Página 2 de 12.345", "Página 2"),
    ],
)
def test_page_controls_keep_numeric_requests(
    qtbot: Any, language: str, known: str, unknown: str
) -> None:
    with using_catalog(load_catalog(language)):
        pager = PageControls()
        qtbot.addWidget(pager)
        pager.set_state(1, 25, 25 * 12345)
        assert pager._status.text() == pager._status.accessibleName() == known
        assert pager._sizes.accessibleName() != "Rows per page"
        assert pager._sizes.currentData() == 25
        with qtbot.waitSignal(pager.page_requested) as request:
            pager._next.click()
        assert request.args == [2]
        pager.set_state(1, 25, None, loaded_rows=50)
        assert pager._status.text() == unknown
        assert not pager._next.isEnabled() and not pager._last.isEnabled()
        assert "results" not in pager._next.toolTip() + pager._last.toolTip()


@pytest.fixture
def library(qtbot: Any, tmp_path: Path) -> Iterator[MainWindow]:
    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    _seed(factory, tmp_path / "Music")
    with factory.begin() as session:
        session.execute(
            update(InventoryRecordModel).values(
                title="Library {n}", artist="Scan now", metadata_state="read", artwork_count=0
            )
        )
    with using_catalog(load_catalog("de")):
        window = MainWindow(factory)
        qtbot.addWidget(window)
        try:
            window.navigation.setCurrentRow(Workspace.LIBRARY)
            window.show()
            yield window
        finally:
            window.close()
            engine.dispose()


def test_library_filters_use_ids_and_pipeline_counts_keep_their_targets(
    library: MainWindow, qtbot: Any
) -> None:
    view = library.library_workspace
    assert view.findChild(QLabel, "libraryTitle").text() == "Bibliothek"
    assert view.inventory_search_box.placeholderText() == "Titel suchen"
    assert view.inventory_quality_filter.itemText(1) == "Verlustfrei"
    assert view.inventory_quality_filter.itemData(1) == "lossless"
    assert view.inventory_pipeline_filter.itemText(1) != "Waiting in Review"
    assert view.inventory_pipeline_filter.itemData(1) == "review_required"
    assert view.inventory_needs_filter.itemData(1) == "no_cover"
    assert view.inventory_needs_filter.itemText(1) == "Kein Cover"
    view.update_pipeline_counts(PipelineCounts(12345, 23, 0, 0, 0, 0))
    scanned = view.pipeline_counts.buttons["scanned"]
    assert "12.345" in scanned.text()
    assert scanned.text() in scanned.accessibleName()
    with qtbot.waitSignal(view.pipeline_count_requested) as signal:
        scanned.click()
    assert signal.args == ["scanned"]
    view.set_library_roots((Path("Scan now"), Path("Tracks")), files=0)
    assert view.folder_button.text() == "Hinzufügen"
    assert view.folder_buttons[Path("Scan now")].title == "Scan now"
    assert "more" not in view.folder_button.text()
    view._fill_folder_menu()
    assert view.folder_button.folder_menu.findChild(QAction, "libraryAddFolderAction").text() == (
        "Ordner hinzufügen…"
    )


def test_library_columns_and_details_preserve_the_users_tags(library: MainWindow) -> None:
    view = library.library_workspace
    view.inventory_table.selectRow(0)
    model = library.inventory_model
    assert model.headers[INVENTORY_TITLE_COLUMN] == "Title"
    assert model.headerData(INVENTORY_TITLE_COLUMN, Qt.Orientation.Horizontal) == "Titel"
    assert model.index(0, INVENTORY_TITLE_COLUMN).data() == "Library {n}"
    chips = model.index(0, INVENTORY_NEEDS_COLUMN).data(LIBRARY_NEEDS_ROLE)
    assert ("no_cover", "Kein Cover") in chips
    assert view.track_details.track_heading.text() == "Library {n}"
    assert "Scan now" in view.track_details.track_subtitle.text()
    assert ("Vollständiger Pfad", str(model.record_at(0).path)) in view.track_details.fields
    column = view.column_menu().findChild(QAction, f"libraryColumnAction{INVENTORY_TITLE_COLUMN}")
    assert column.text() == "Titel" and not column.isEnabled()


def test_library_menus_keep_selection_and_action_identity(
    library: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = library.library_workspace
    view.inventory_table.selectAll()
    assert view.selection_count_label.text() == "3 ausgewählt"
    assert view.track_details.track_heading.text() == "3 Titel ausgewählt"
    view.selection_actions._fill_menu()
    more = view.selection_actions.more_menu
    assert more.findChild(QAction, "fingerprintSelectedButtonMenuAction").text() == (
        view.fingerprint_button.text()
    )
    assert "Fingerprint" not in view.fingerprint_button.text()
    monkeypatch.setattr(library.writer_lease_controller, "probe_tool_server", lambda: None)
    spec = library.track_menu_controller.library_menu()
    menu = build_track_menu(spec, view)
    assert menu.accessibleName() == "Aktionen für 3 Titel"
    assert (
        menu.findChild(QAction, "trackMenu_show_in_review").text() == "3 Titel in „Prüfen“ anzeigen"
    )
    assert not menu.findChild(QAction, "trackMenu_play").isEnabled()


def test_saved_columns_round_trip_between_english_and_german(qtbot: Any, tmp_path: Path) -> None:
    from PySide6.QtGui import QShortcut

    from beatneat.ui.library_workspace import INVENTORY_ARTIST_COLUMN

    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    previous = None
    try:
        for language, title, width, sort in (
            ("en", "Title", 233, INVENTORY_ARTIST_COLUMN),
            ("de", "Titel", 244, INVENTORY_TITLE_COLUMN),
            ("en", "Title", 0, 0),
        ):
            with using_catalog(load_catalog(language)):
                window = MainWindow(factory)
                qtbot.addWidget(window)
                try:
                    window.navigation.setCurrentRow(Workspace.LIBRARY)
                    window.show()
                    view = window.library_workspace
                    table = view.inventory_table
                    header = table.horizontalHeader()
                    assert (
                        table.model().headerData(INVENTORY_TITLE_COLUMN, Qt.Orientation.Horizontal)
                        == title
                    )
                    assert any(key.key().toString() == "/" for key in view.findChildren(QShortcut))
                    if previous:
                        assert (
                            table.columnWidth(INVENTORY_TITLE_COLUMN),
                            header.sortIndicatorSection(),
                        ) == previous
                        assert header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
                    if width:
                        table.setColumnWidth(INVENTORY_TITLE_COLUMN, width)
                        table.sortByColumn(sort, Qt.SortOrder.DescendingOrder)
                        qtbot.wait(300)
                        previous = (width, sort)
                finally:
                    window.close()
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "language,artist,selection,read",
    [
        ("de", "Albuminterpret", "1 Album ausgewählt · 2 Titel", "Ersten Titel abspielen"),
        (
            "fr",
            "Artiste de l\u2019album",
            "1 album sélectionné · 2 morceaux",
            "Lire le premier morceau",
        ),
        (
            "es",
            "Artista del álbum",
            "1 álbum seleccionado · 2 canciones",
            "Reproducir la primera canción",
        ),
    ],
)
def test_albums_filters_headers_and_counts(
    qtbot: Any, language: str, artist: str, selection: str, read: str
) -> None:
    from beatneat.ui.albums_view import AlbumsView

    with using_catalog(load_catalog(language)):
        view = AlbumsView()
        qtbot.addWidget(view)
        assert view.model.headerData(2, Qt.Orientation.Horizontal) == artist
        view.set_sort_choice("album_artist", False)
        assert view.sort_combo.currentData() == "album_artist"
        assert artist in view.sort_combo.currentText()
        view.set_selection_summary(1, 2)
        assert view.selection_count_label.text() == selection
        assert view.play_button.text() == read
        assert "Remove" not in view.recycle_button.text()
        assert "Search" not in view.search_box.placeholderText()


def test_single_item_selection_has_singular_labels(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    _seed(factory, tmp_path / "Music")
    window = MainWindow(factory)
    qtbot.addWidget(window)
    try:
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        window.show()
        view = window.library_workspace
        view.scope_view.selectRow(0)
        combo = view.inventory_format_filter
        combo.setCurrentIndex(combo.findData("flac"))
        table = view.inventory_table
        assert table.model().rowCount() == 1
        table.clearSelection()
        actions = window.library_actions_controller
        actions.update_library_actions()
        scan_name = view.scan_button.accessibleName()
        all_name = view.process_all_button.accessibleName()
        statuses: list[str] = []
        original_set = window.status_label.setText

        def observe_status(text: str) -> None:
            statuses.append(text)
            original_set(text)

        monkeypatch.setattr(window.status_label, "setText", observe_status)
        actions.toggle_all_inventory_rows(True)
        actions.update_filename_rename_action()
        assert (
            scan_name,
            all_name,
            view.process_all_button.accessibleName(),
            window.review_page.rename_selected_files_button.accessibleName(),
            next(text for text in statuses if text.startswith("Preparing selection")),
            next(text for text in statuses if text.startswith("Selected 1 filtered")),
        ) == (
            "Scan 1 selected scope item",
            "Rescan and process 1 current Library track to Review approval",
            "Process 1 selected track up to approval in Review",
            "Rename 1 selected Library file with the saved naming format",
            "Preparing selection of 1 filtered track…",
            "Selected 1 filtered Library track",
        )
        # A select-all across pages can narrow to one row without loading that row.
        actions._summary = replace(actions._selection_summary(), single=None)
        actions.update_audio_integrity_selection_status()
        assert view.integrity_status.text() == (
            "1 file selected · Check audio integrity only reads it."
        )
    finally:
        window.close()
        engine.dispose()


def test_library_active_controls_and_status_in_following_reads(library: MainWindow) -> None:
    view = library.library_workspace
    view.inventory_table.selectRow(0)
    assert view.scan_button.text() == "Jetzt scannen"
    assert view.process_all_button.text() == "Bis zur Freigabe (1)"
    assert view.delete_button.text() == "1 aus Bibliothek entfernen…"
    assert "Titel" in view.inventory_filter_count.text()
    assert "track" not in view.inventory_filter_count.text()
    assert "Folder" not in library.scope_model.headerData(0, Qt.Orientation.Horizontal)
    assert library.scope_model.index(0, 1).data() == "Mit Unterordnern"
    assert library.scan_controller.roots_from_model()[0].recursive is True


def test_inventory_state_displays_a_label_but_still_returns_the_unchanged_key(
    library: MainWindow,
) -> None:
    from beatneat.ui.design_system import STATE_KEY_ROLE
    from beatneat.ui.library_workspace import INVENTORY_STATE_COLUMN

    state = library.inventory_model.index(0, INVENTORY_STATE_COLUMN)
    assert state.data(STATE_KEY_ROLE) == "read"
    assert state.data() == "Gescannt"
    assert "Tags" in state.data(Qt.ItemDataRole.ToolTipRole)
    assert "read" not in state.data(Qt.ItemDataRole.ToolTipRole)


def _one_track_album() -> AlbumEntry:
    return AlbumEntry(
        key="album",
        title="No cover",
        owner="Singles",
        tracks=1,
        with_cover=1,
        discs=1,
        year_min=None,
        year_max=None,
        genre=None,
        formats=("mp3",),
        added_at="",
        live_genre_tracks=0,
        record_ids=(1,),
        cover_record_id=1,
        first_title="No cover",
        tagged_completeness=(1, 1),
    )


@pytest.mark.parametrize(
    "language,one_track",
    [
        ("en", "1 of 1 track"),
        ("de", "1 von 1 Titel"),
        ("fr", "1 morceau sur 1"),
        ("es", "1 de 1 canción"),
    ],
)
def test_single_album_completeness(qtbot: Any, language: str, one_track: str) -> None:
    from beatneat.application.album_completeness import AlbumCompleteness
    from beatneat.ui.albums_view import COMPLETENESS_LABEL_ROLE, AlbumsView

    album = _one_track_album()
    with using_catalog(load_catalog(language)):
        view = AlbumsView()
        qtbot.addWidget(view)
        model = view.model
        model.set_rows([album], {})
        assert model.index(0, 1).data() == album.title
        assert model.index(0, 2).data() == album.owner
        index = model.index(0, 0)
        assert index.data(COMPLETENESS_LABEL_ROLE) == one_track
        report = AlbumCompleteness("edition", 1, 1, (), (), (), 1)
        model.set_completeness({album.key: report})
        assert index.data(COMPLETENESS_LABEL_ROLE) == one_track
        view.details.set_completeness(report, loaded=True)
        assert one_track in view.details.completeness_note.text()
        assert report.label == "1 of 1"


def test_album_cover_count_and_release_action_use_the_original_evidence() -> None:
    from types import SimpleNamespace

    from beatneat.application.album_index import (
        EMPTY_FACTS,
        AlbumIndex,
        AlbumRules,
        AlbumStates,
    )
    from beatneat.application.cover_facts import AlbumCoverSummary, CoverFactsCoverage
    from beatneat.ui.albums_controller import AlbumsController, details_facts

    entry = _one_track_album()
    facts = replace(
        EMPTY_FACTS,
        summaries={entry.key: AlbumCoverSummary(1, 1, 500, False)},
        coverage=CoverFactsCoverage(1, 1, None),
        loaded=True,
    )
    partial = SimpleNamespace(
        index=AlbumIndex.build([entry]), text="", in_singles=False, facts=facts
    )
    for language, count in [("en", "1 of 1 track"), ("de", "1 von 1 Titel")]:
        with using_catalog(load_catalog(language)):
            details = details_facts(entry, AlbumStates(), facts, AlbumRules(), None)
            assert not details.add_to_musicbrainz
            assert details.add_to_musicbrainz_reason
            assert details.title == entry.title
            assert count in dict(details.rows).values()
            assert count in AlbumsController._count_line(partial, 1, "all")
            unresolved = AlbumStates(not_identified_tracks=1, unresolved_tracks=1)
            assert details_facts(entry, unresolved, facts, AlbumRules(), None).add_to_musicbrainz


def test_album_flag_explanations_are_view_only() -> None:
    from beatneat.application.album_index import (
        EMPTY_FACTS,
        AlbumRules,
        AlbumStates,
        CheckCover,
        why_flagged,
    )
    from beatneat.ui.albums_controller import details_facts

    entry = replace(_one_track_album(), tracks=2, record_ids=(1, 2))
    facts = replace(EMPTY_FACTS, loaded=True)
    rules = AlbumRules()
    reviewed = replace(facts, check={entry.key: CheckCover(stand_in=1, waiting=1)})
    examples = [
        (AlbumStates(some_missing=True), reviewed),
        (AlbumStates(no_cover=True), facts),
        (AlbumStates(mixed_covers=True, approved=True, applied=True), facts),
        (AlbumStates(small_cover=True, short_side=120, live_show=True), facts),
        (AlbumStates(ready=True, in_review=1), facts),
        (AlbumStates(), facts),
    ]
    for states, evidence in examples:
        english = why_flagged(entry, states, rules, evidence)
        assert details_facts(entry, states, evidence, rules, None).why == english
        for language in ("de", "fr", "es", "pseudo"):
            with using_catalog(load_catalog(language)):
                text = details_facts(entry, states, evidence, rules, None).why
                assert text and text != english
                assert why_flagged(entry, states, rules, evidence) == english


def _track_evidence_example() -> Any:
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from beatneat.db.plex_plays import PlexPlaysRead, PlexTrackFacts
    from beatneat.ui.library_track_evidence import TrackEvidence, _plex_fields, _proposed_fields

    instant = datetime(2025, 6, 2, 12, tzinfo=UTC)
    read = PlexPlaysRead(
        key="read",
        configuration="test",
        server_id="test",
        library_key="music",
        started_at=instant.isoformat(),
        published_at=instant.isoformat(),
    )
    plex = PlexTrackFacts(read, True, "track", 8.5, 0, {})
    proposal = SimpleNamespace(
        current_title="No cover",
        proposed_title="Library {n}",
        current_artist=None,
        proposed_artist=None,
        current_album=None,
        proposed_album=None,
        current_date=None,
        proposed_date=None,
        current_genre=None,
        proposed_genre=None,
    )
    return TrackEvidence(_proposed_fields(proposal), _plex_fields(plex, instant))


def test_detail_evidence_uses_catalog_only_for_labels_and_numeric_ratings() -> None:
    with using_catalog(load_catalog("de")):
        evidence = _track_evidence_example()
        assert evidence.proposed == (("Vorgeschlagener Titel", "No cover → Library {n}", ""),)
        assert evidence.plex[1][1] == "8,5/10"
        assert "gerade eben" in evidence.plex[0][2]
    plain = _track_evidence_example()
    assert plain.proposed == (("Proposed title", "No cover → Library {n}", ""),)
    assert plain.plex[1][1] == "8.5/10"


def test_background_library_details_follow_the_window_catalog(
    library: MainWindow,
    qtbot: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from beatneat.ui import library_page

    monkeypatch.setattr(library_page, "read_track_evidence", lambda *_: _track_evidence_example())
    workspace = library.library_workspace
    # A startup refresh may already have requested row zero before patching the read.
    workspace.inventory_table.clearSelection()
    workspace.inventory_table.selectRow(1)
    qtbot.waitUntil(
        lambda: (
            ("Vorgeschlagener Titel", "No cover → Library {n}") in workspace.track_details.fields
        )
    )


@pytest.fixture(scope="module")
def _library_fonts(qapp: Any) -> None:
    from beatneat.ui.fonts import register_bundled_fonts

    register_bundled_fonts()


@pytest.mark.parametrize("language", ["en", "de", "fr", "es"])
def test_paused_research_fits_above_the_buttons(
    language: str, qtbot: Any, tmp_path: Path, _library_fonts: None
) -> None:
    from beatneat.ui.appearance import appearance_stylesheet

    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        with using_catalog(load_catalog(language)):
            window = MainWindow(create_session_factory(engine), show_disk_alerts=False)
            qtbot.addWidget(window)
            window.setStyleSheet(appearance_stylesheet("light", window._user_settings.font_size))
            window.navigation.setCurrentRow(Workspace.LIBRARY)
            window.show()
            view = window.library_workspace
            view.set_identification_activity(
                "Research paused · 20 of 109 tracks done; completed results are saved. "
                "Continue researches the rest.",
                active=False,
                resumable=True,
            )
            label = view.identification_activity_status
            for width in (1080, 1280):
                window.resize(width, 900)
                qtbot.waitUntil(label.isVisible)
                assert label.wordWrap()
                assert label.height() >= label.heightForWidth(label.width())
                assert label.geometry().bottom() < view.resume_identification_button.y()
            window.close()
    finally:
        engine.dispose()


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_draft_library_controls_fit_a_minimum_window(
    language: str, qtbot: Any, tmp_path: Path, _library_fonts: None
) -> None:
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QPushButton

    from beatneat.ui.appearance import appearance_stylesheet

    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    _seed(factory, tmp_path / "Music")
    try:
        with using_catalog(load_catalog(language)):
            window = MainWindow(factory, cache_dir=tmp_path / "cache", show_disk_alerts=False)
            qtbot.addWidget(window)
            try:
                window.setStyleSheet(
                    appearance_stylesheet("light", window._user_settings.font_size)
                )
                window.navigation.setCurrentRow(Workspace.LIBRARY)
                window.resize(1080, 900)
                window.show()
                view = window.library_workspace
                qtbot.wait(100)
                view.update_pipeline_counts(PipelineCounts(12345, 123, 23, 0, 0, 0))
                qtbot.wait(100)
                issues = []
                for control in view.findChildren(QPushButton) + view.findChildren(QLabel):
                    if not control.isVisible() or not control.text():
                        continue
                    name = control.objectName()
                    right = control.mapTo(window, QPoint(control.width(), 0)).x()
                    if right > window.width():
                        issues.append((name, "outside", right))
                    if isinstance(control, QLabel) and control.wordWrap():
                        required = control.heightForWidth(control.width())
                        if required > control.height() + 2:
                            issues.append((name, "height", required, control.height()))
                    elif control.sizeHint().width() > control.width() + 2:
                        issues.append((name, "width", control.sizeHint().width(), control.width()))
                assert not issues, repr(issues)
                view.albums_view_button.click()
                qtbot.wait(120)
                albums = window.albums_view
                assert albums.isVisible()
                for chip in albums.chips.values():
                    assert chip.width() + 2 >= chip.sizeHint().width(), chip.text()
            finally:
                window.close()
    finally:
        engine.dispose()


def test_library_analytics_chip_identity_and_export_status() -> None:
    from beatneat.domain.analytics import AnalyticsFilters, AnalyticsSlice
    from beatneat.ui.library_page import (
        analytics_slice_chips,
        analytics_slice_without,
        export_failed_text,
        level_count_text,
    )

    filters = AnalyticsFilters(folders=("Library",), genres=("No genre", ""), year_from=1984)
    analytics = AnalyticsSlice(filters=filters, level="albums")
    with using_catalog(load_catalog("de")):
        chips = analytics_slice_chips(analytics)
        assert [key for key, *_ in chips] == ["folder:0", "genre:0", "genre:1", "years"]
        assert [label for _, label, _ in chips] == [
            "Ordner: Library",
            "Genre: No genre",
            "Genre: Kein Genre",
            "Ab 1984, Erscheinungsjahr",
        ]
        changed = analytics_slice_without(analytics, "genre:1")
        assert changed is not None and changed.filters.genres == ("No genre",)
        assert level_count_text(12345, "album", "albums") == " · 12.345 Alben"
        assert export_failed_text(ValueError()) == "Export fehlgeschlagen"
    assert export_failed_text(ValueError()) == "Export failed"


def test_library_album_origin_and_live_stage_do_not_relabel_user_values(
    library: MainWindow,
) -> None:
    view = library.library_workspace
    view.set_analytics_filter("Albums", source="Albums")
    assert view.analytics_filter_label.text() == "Aus Alben: Albums"
    model = library.inventory_model
    path = model.record_at(0).path
    assert model.set_live_stage(path, column=3, label="Checking…")
    assert model.index(0, 3).data() == "Prüfung…"
    assert model.record_at(0).path == path
    model.clear_live_stages()
    assert model.index(0, 3).data() != "Prüfung…"


@pytest.mark.parametrize("malformed", ["unknown", "duplicate", "wrong_id"])
def test_library_export_unknown_privacy_fails_closed(
    malformed: str,
    library: MainWindow,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QComboBox, QFileDialog, QInputDialog

    target = tmp_path / "export.json"

    def invalid(dialog: QInputDialog) -> int:
        picker = dialog.findChild(QComboBox)
        picker.setCurrentIndex(2)
        if malformed == "unknown":
            picker.setItemText(2, "Unknown choice")
        elif malformed == "duplicate":
            picker.setItemText(2, picker.itemText(0))
        else:
            picker.setItemData(2, "filename")
        return QInputDialog.DialogCode.Accepted

    monkeypatch.setattr(QInputDialog, "exec", invalid)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(target), ""))
    library.library_page.export_library()
    assert not target.exists() and not target.with_suffix(".csv").exists()
    assert "Export" in library.status_label.text()


def test_library_export_unknown_filter_and_suffix_write_nothing(
    library: MainWindow,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QFileDialog

    target = tmp_path / "export"
    _privacy_picker(monkeypatch, 0, language="de")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(target), "unknown"))
    library.library_page.export_library()
    assert not target.exists() and not target.with_suffix(".csv").exists()
    assert "Export" in library.status_label.text()


def _privacy_picker(
    monkeypatch: pytest.MonkeyPatch, choice: int | None, *, language: str = "en"
) -> None:
    from PySide6.QtWidgets import QComboBox, QInputDialog

    def choose(dialog: QInputDialog) -> int:
        picker = dialog.findChild(QComboBox)
        assert picker is not None and not picker.isEditable()
        assert picker.currentIndex() == 0
        assert [picker.itemData(i) for i in range(picker.count())] == [
            "filename",
            "relative",
            "absolute",
        ]
        labels = tuple(picker.itemText(i) for i in range(picker.count()))
        assert len(set(labels)) == 3 and all(labels)
        if language == "en":
            assert dialog.windowTitle() == "Export path privacy"
            assert dialog.labelText() == "Path detail"
            assert labels == (
                "Filenames only · Recommended",
                "Paths relative to a selected library root",
                "Absolute paths (least private)",
            )
        else:
            assert dialog.windowTitle() != "Export path privacy"
            assert dialog.labelText() != "Path detail"
            assert labels[0] != "Filenames only · Recommended"
        if choice is None:
            return QInputDialog.DialogCode.Rejected
        picker.setCurrentIndex(choice)
        return QInputDialog.DialogCode.Accepted

    monkeypatch.setattr(QInputDialog, "exec", choose)


def test_translated_exports_match_english_bytes_for_every_path_and_format(
    library: MainWindow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog

    from beatneat.application.library_export import LibraryExportService

    root = tmp_path / "Music"
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(root))
    service = LibraryExportService(library._session_factory)
    for privacy_index, privacy in enumerate(("filename", "relative", "absolute")):
        for format_index, kind in enumerate(("csv", "json", "m3u8")):
            reference = tmp_path / f"reference-{privacy}.{kind}"
            with using_catalog(load_catalog("en")):
                exported = service.export(
                    target=reference,
                    export_format=kind,
                    path_privacy=privacy,
                    relative_root=root if privacy == "relative" else None,
                    inventory_filter=library.inventory_model.shown_filter,
                )
            assert exported.record_count == 3
            for language in ("en", "de", "fr", "es"):
                target = tmp_path / f"{language}-{privacy}-{kind}"
                _privacy_picker(monkeypatch, privacy_index, language=language)

                def save(
                    _parent: Any,
                    title: str,
                    initial: str,
                    filters: str,
                    *,
                    destination: Path = target,
                    index: int = format_index,
                    locale: str = language,
                ) -> tuple[str, str]:
                    assert initial == "beatneat-library.csv"
                    choices = filters.split(";;")
                    assert len(choices) == 3
                    for label, suffix in zip(choices, ("csv", "json", "m3u8"), strict=True):
                        assert label.endswith(f" (*.{suffix})")
                    if locale == "en":
                        assert title == "Export Library"
                        assert (
                            filters
                            == "CSV report (*.csv);;JSON report (*.json);;M3U8 playlist (*.m3u8)"
                        )
                    else:
                        assert title != "Export Library"
                        assert not choices[0].startswith("CSV report")
                    return str(destination), choices[index]

                monkeypatch.setattr(QFileDialog, "getSaveFileName", save)
                with using_catalog(load_catalog(language)):
                    library.library_page.export_library()
                assert target.with_suffix(f".{kind}").read_bytes() == reference.read_bytes()
                if language != "en":
                    assert "Exported" not in library.status_label.text()


def test_export_cancel_and_malformed_choices_preserve_existing_destination(
    library: MainWindow,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QFileDialog, QInputDialog

    from beatneat.ui import review_messages as words

    target = tmp_path / "previous.csv"
    target.write_bytes(b"keep this report")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: pytest.fail("no save chooser"))
    _privacy_picker(monkeypatch, None, language="de")
    library.library_page.export_library()
    _privacy_picker(monkeypatch, 1, language="de")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: "")
    library.library_page.export_library()
    _privacy_picker(monkeypatch, 0, language="de")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: ("", ""))
    library.library_page.export_library()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(target), "unknown"))
    monkeypatch.setattr(QInputDialog, "exec", lambda *_: pytest.fail("ambiguous privacy choices"))
    monkeypatch.setattr(words, "LIBRARY_EXPORT_ABSOLUTE", words.LIBRARY_EXPORT_FILENAME)
    library.library_page.export_library()
    assert "Export" in library.status_label.text()
    assert target.read_bytes() == b"keep this report"


def test_unknown_export_filter_uses_only_a_recognized_suffix(
    library: MainWindow,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QFileDialog

    _privacy_picker(monkeypatch, 0, language="de")
    for suffix, start in ((".JsOn", b"[\n"), (".M3U8", b"#EXTM3U"), (".csv", b"\xef\xbb\xbf")):
        target = tmp_path / f"report{suffix}"
        monkeypatch.setattr(
            QFileDialog, "getSaveFileName", lambda *_, path=target: (str(path), "unknown")
        )
        library.library_page.export_library()
        assert target.read_bytes().startswith(start)


def test_english_badges_and_pipeline_labels_match_the_underlying_states() -> None:
    from beatneat.domain.pipeline import (
        FingerprintState,
        IdentificationState,
        MetadataState,
        ProviderLookupState,
        ReviewState,
    )
    from beatneat.domain.source_damage import SOURCE_INTEGRITY_LABELS
    from beatneat.ui.design_system import ALL_STATES_BY_KEY
    from beatneat.ui.library_labels import (
        badge_meaning,
        badge_word,
        integrity_label,
        pipeline_label,
    )
    from beatneat.ui.window_text import friendly_pipeline_label

    for group in (
        MetadataState,
        FingerprintState,
        ProviderLookupState,
        IdentificationState,
        ReviewState,
    ):
        for state in group:
            # 0.9.10: "Read" alone did not say what was read.
            read = state is MetadataState.READ
            assert pipeline_label(state) == (
                "Tags read" if read else friendly_pipeline_label(state)
            )
    # The album badge uses the short form. The filter spells out "Mixed covers".
    badge_labels = {"read": "Scanned", "mixed_covers": "Mixed"}
    for key, presentation in ALL_STATES_BY_KEY.items():
        assert badge_word(key).strip(), key
        assert badge_word(key) == badge_labels.get(key, presentation.word)
        assert badge_meaning(key) == presentation.meaning
    for key, label in SOURCE_INTEGRITY_LABELS.items():
        assert integrity_label(key) == label
