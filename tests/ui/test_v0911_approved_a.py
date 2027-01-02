"""Review and Tools navigation under changing widths, filters and evidence."""

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMenu
from tests.ui.test_v0858_review_workbench import _library, _window


def test_review_disclosure_preserves_selection_and_exact_return(qtbot: Any, tmp_path: Path) -> None:
    factory, paths = _library(tmp_path)
    window = _window(qtbot, factory)
    page = window.review_workspace
    rail = page.filters_rail
    assert list(rail.headings) == ["queue", "issue", "change", "evidence", "other"]
    rail.entries["change:cover"].click()
    rail.entries["issue:low"].click()
    heading = rail.headings["change"]
    qtbot.keyClick(heading, Qt.Key.Key_Return)
    assert not rail.entries["change:cover"].isVisibleTo(rail)
    assert "1 active" in heading.accessibleName()
    assert rail.entries["issue:low"].isVisibleTo(rail)
    assert len(window.review_page.review_filter_chip_row.chips) == 2
    qtbot.keyClick(heading, Qt.Key.Key_Space)
    assert rail.entries["change:cover"].isChecked()
    assert not rail.restore_button.isCheckable()
    page.set_evidence_visible(True)
    window.review_queue_controller.show_research((paths[0],), state="approved")
    assert not page.queue_panel.isHidden() and page.state_segment.current() == "approved"
    assert window.review_queue_controller._research == (paths[0],)


def test_narrow_filters_are_the_same_controls(qtbot: Any) -> None:
    from beatneat.ui.review_workspace import ReviewWorkspace

    page = ReviewWorkspace()
    qtbot.addWidget(page)
    page.resize(690, 700)
    page.show()
    QApplication.processEvents()
    assert page.filters_button.isVisible()
    page.filters_button.click()
    assert page.filters_rail.isVisible()
    page.filters_rail.entries["issue:low"].click()
    page.filters_rail.headings["issue"].setFocus()
    page.resize(1100, 700)
    QApplication.processEvents()
    assert page.filters_rail.isVisible() and not page.filters_button.isVisible()
    assert page.filters_rail.entries["issue:low"].isChecked()


def test_three_restoration_links_and_approval_shortcut(qtbot: Any, tmp_path: Path) -> None:
    from beatneat.ui.main_window import Workspace

    factory, _ = _library(tmp_path)
    window = _window(qtbot, factory)
    window.review_workspace.filters_rail.restore_button.click()
    tools = window.tools_workspace
    recovery = tools.current_moved_page()
    assert recovery.adapter.key == "rolled_back_approvals"
    assert not recovery.busy
    recovery.back_button.click()
    _ = tools.rows
    page = tools.list_page
    for _ in range(2):
        page._fill_menu()
        assert not page.show_menu.findChild(QMenu, "restorationSettings")
    window.navigation.setCurrentRow(Workspace.ACTIVITY)
    window.activity_workspace.repair_button.click()
    menu = window.activity_workspace.earlier_changes.restoration.menu()
    assert len(menu.actions()) == 3
    for action, name in zip(
        menu.actions(),
        (
            "creditsRestoreGenresCheckBox",
            "creditsRestoreId3v1CommentCheckBox",
            "commentFramesRestoreTrailerCheckBox",
        ),
        strict=True,
    ):
        action.trigger()
        assert window.navigation.currentRow() == Workspace.SETTINGS
        target = window.settings_workspace.find_control(name)
        assert target is not None and target.isVisible()
        window.navigation.setCurrentRow(Workspace.ACTIVITY)
        window.activity_workspace.repair_button.click()


def test_directory_history_is_evidence_based(qtbot: Any, tmp_path: Path) -> None:
    from dataclasses import replace

    from tests.ui.test_v099c_tools_page import _audit, _Hub

    from beatneat.application.tool_states import ToolState

    hub = _Hub(qtbot, tmp_path)
    try:
        fresh = _audit(0)
        partial = replace(fresh, audit=replace(fresh.audit, whole=False))
        hub.show(
            credits=fresh,
            genres=partial,
            release_ids=_audit(0, stale=True),
            artist_names=ToolState("failed", "Failed"),
            comment_frames=ToolState("blocked", "Blocked"),
        )
        page = hub.page
        for state, keys in (
            ("done", {"credits"}),
            ("stale", {"release_ids"}),
            ("failed", {"artist_names"}),
            ("blocked", {"comment_frames"}),
        ):
            page.chips.buttons[state].click()
            assert set(hub.shown()) == keys
        blocked = page.checkup_panel.badges["comment_frames"]
        assert blocked.trouble and blocked.badge.style == "blocked"
        assert not page._row_facts("genres").clear
        page.show_states({}, ())
        assert not page._row_facts("credits").never
        assert page._rows["credits"].status.text().endswith("No history")
    finally:
        hub.tools.shutdown()
        hub.engine.dispose()


def test_compact_kind_and_result_filters_keep_scope(qtbot: Any) -> None:
    from PySide6.QtWidgets import QTableWidget

    from beatneat.ui.apply_summary_view import ChangeList
    from beatneat.ui.tool_chips import CountChip, CountChips

    kinds = [(f"Category {i}", 12345) for i in range(8)]
    chips = CountChips([CountChip(k, k) for k, n in kinds])
    chips.set_counts(dict(kinds))
    preview = ChangeList(QTableWidget(), (), kinds)
    for widget in (chips, preview):
        qtbot.addWidget(widget)
        widget.resize(360, 400)
        widget.show()
    QApplication.processEvents()
    for line in (chips, preview.filters):
        assert line.menu.isVisible() and line.menu.count() >= 8
        line.menu.setCurrentIndex(2)
        line.menu.activated.emit(2)
        assert line.menu.currentText().endswith("345")
    assert preview._kind == "Category 1" and preview._all == ()
    assert chips.value() == "Category 2"
    chips.resize(1600, 200)
    QApplication.processEvents()
    assert not chips.menu.isVisible() and chips.value() == "Category 2"


def test_state_and_kodi_single_line(qtbot: Any) -> None:
    from beatneat.ui.media_servers_page import KODI_CLEAN, ServerTabs
    from beatneat.ui.review_rail import ReviewStateSegment

    segment = ReviewStateSegment()
    segment.set_counts({k: 12345 for k in segment.buttons})
    segment.set_current("applied")
    tabs = ServerTabs(KODI_CLEAN)
    for widget in (segment, tabs):
        qtbot.addWidget(widget)
        widget.resize(260, 200)
        widget.show()
    QApplication.processEvents()
    assert tabs.tasks.menu.isVisible() and tabs.warning.isVisible()
    assert tabs.servers.isVisible() and tabs.tasks.menu.currentData() == KODI_CLEAN
    assert segment.menu.isVisible() and segment.menu.currentData() == "applied"
    segment.menu.activated.emit(0)
    assert segment.current() == "all"
    segment.resize(1500, 100)
    QApplication.processEvents()
    assert not segment.menu.isVisible()


def test_review_reserves_compact_state_and_draws_disclosures(qtbot: Any) -> None:
    from beatneat.ui.review_workspace import ReviewWorkspace

    page = ReviewWorkspace()
    qtbot.addWidget(page)
    segment = page.state_segment
    segment.set_counts({k: 12345 for k in segment.buttons})
    segment.set_current("approved")
    page.show()
    for width in range(520, 1151, 35):
        page.resize(width, 690)
        QApplication.processEvents()
        if segment.menu.isVisible():
            available = segment.menu.width()
            assert (
                available
                >= segment.menu.fontMetrics().horizontalAdvance(segment.menu.currentText()) + 20
            )
    heading = page.filters_rail.headings["queue"]
    assert not heading.arrow.text()  # draw the arrow even with fonts that lack the symbol
    page.resize(660, 700)
    page.set_evidence_visible(True)
    page.filters_button.click()
    heading.setFocus()
    page.resize(1150, 700)
    QApplication.processEvents()
    assert heading.isVisible() and heading.hasFocus()
    assert page.queue_panel.isVisible()


def test_only_pending_writes_paint_warning(qtbot: Any) -> None:
    from beatneat.ui.tool_steps import StepIndicator, StepRail

    for cls in (StepRail, StepIndicator):
        steps = cls(write_step="Apply")
        qtbot.addWidget(steps)
        assert steps._cards[3].pending_write
        steps.set_current(3)
        assert not steps._cards[3].pending_write
        steps.set_current(4)
        assert not steps._cards[3].pending_write
        if isinstance(steps, StepRail):
            steps.set_current(3, stopped=True)
            assert not steps._cards[3].pending_write


def test_warning_has_four_pixel_aligned_edges(qtbot: Any) -> None:
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QColor, QImage, QPainter

    from beatneat.ui.theme import THEME_TOKENS, stylesheet_for_theme
    from beatneat.ui.tool_steps import StepIndicator, StepRail

    for theme in ("midnight", "light"):
        ink = QColor(THEME_TOKENS[theme]["write_text"])
        for cls in (StepRail, StepIndicator):
            parts = cls(write_step="Apply")
            qtbot.addWidget(parts)
            parts.setStyleSheet(stylesheet_for_theme(theme, "medium"))
            if isinstance(parts, StepRail):
                parts.set_facts({3: "Changes Plex"})
            parts.resize(940, 100)
            parts.show()
            QApplication.processEvents()
            card = parts._cards[3]
            assert card.y() == parts._cards[0].y()
            for logical in (457, 458):
                if logical == 458:
                    parts.set_current(3)
                    if isinstance(parts, StepRail):
                        parts.resize(340, 280)
                        parts.set_facts({3: "Changes files"})
                        QApplication.processEvents()
                        assert card.y() > parts._cards[0].y()
                    parts.set_current(0)
                    QApplication.processEvents()
                card.resize(logical, 52)
                for scale in (1.0, 1.25, 1.5, 1.75, 2.0):
                    width, height = round(logical * scale), round(card.height() * scale)
                    frame = QImage(width + 4, height + 4, QImage.Format.Format_ARGB32_Premultiplied)
                    frame.fill(Qt.GlobalColor.transparent)
                    painter = QPainter(frame)
                    try:
                        painter.scale(scale, scale)
                        card.render(painter, QPoint(1, 1))
                    finally:
                        painter.end()
                    start = round(scale)
                    endx = round((logical + 1) * scale)
                    endy = round((card.height() + 1) * scale)
                    sides = (
                        [(x, start + 1) for x in range(30, width - 30)],
                        [(x, endy - 2) for x in range(30, width - 30)],
                        [(start + 1, y) for y in range(20, height - 15)],
                        [(endx - 2, y) for y in range(20, height - 15)],
                    )
                    for side in sides:
                        hits = sum(frame.pixelColor(x, y) == ink for x, y in side)
                        assert 0 < hits < len(side), (theme, cls, logical, scale, side[0], hits)
                    # The curved portion is antialiased. Look for a visible amber dash
                    # inside each radius, allowing the fill to show through the edges.
                    radius = round(10 * scale)
                    for left in (start, endx - radius):
                        for top in (start, endy - radius):
                            corner = (
                                frame.pixelColor(x, y)
                                for x in range(left, left + radius)
                                for y in range(top, top + radius)
                            )
                            assert any(
                                c.alpha() > 135 and c.red() - c.blue() > 75 for c in corner
                            ), (theme, cls, logical, scale, left, top)


def test_both_checks_offer_only_the_flagged_path(qtbot: Any, tmp_path: Path) -> None:
    from types import SimpleNamespace

    from beatneat.ui.decode_verify_dialog import DecodeVerifyPage, _can_replace, _with_repairs
    from beatneat.ui.integrity_check_page import CheckRow, IntegrityCheckPage

    path = tmp_path / "broken.flac"
    opened = []
    window = SimpleNamespace(
        tools_wiring=SimpleNamespace(open_for_files=lambda key, paths: opened.append((key, paths)))
    )
    quick = SimpleNamespace(_menus=lambda: None, window=lambda: window)
    actions = IntegrityCheckPage._row_actions(quick, CheckRow(str(path), "broken", "damaged", ""))
    assert actions and not opened
    actions[0].run()
    assert opened == [("decode_verify", (path,))]
    full = SimpleNamespace(_window=window)
    item = {"path": str(path), "status": "damaged"}
    actions = DecodeVerifyPage._row_actions(full, item)
    actions[0].run()
    assert opened[-1] == ("backup_compare", (path,))
    assert not DecodeVerifyPage._row_actions(full, {"status": "damaged"})
    assert not DecodeVerifyPage._row_actions(full, {"path": str(path), "status": "ok"})
    data = _with_repairs(
        {"items": [item]}, lambda paths: {str(p): ("flac_rebuild",) for p in paths}
    )
    assert not _can_replace(data["items"][0])
    actions = DecodeVerifyPage._row_actions(full, data["items"][0])
    assert actions[0].text == "Repair files"
    unavailable = _with_repairs({"items": [item]}, lambda paths: {str(path): ("unavailable",)})
    assert not _can_replace(unavailable["items"][0])


def _artists() -> tuple[Any, ...]:
    from beatneat.domain.artist_names import PlexArtistItem

    return (
        PlexArtistItem("1", "The Écho"),
        PlexArtistItem("2", "Écho"),
        PlexArtistItem("3", "Echo, The"),
        PlexArtistItem("4", "Écho"),
    )


def test_artist_picker_exact_cache_and_no_run(qtbot: Any) -> None:
    from types import SimpleNamespace

    import pytest
    from PySide6.QtWidgets import QLineEdit
    from tests.ui.test_v099e_plex_artists import Service, item
    from tests.ui.tool_pages import idle, open_page

    from beatneat.ui.plex_artists_tool import PlexArtistsTool
    from beatneat.ui.plex_details import ArtistChoice

    service = Service([item(a.rating_key, a.title, "ok") for a in _artists()])
    settings = SimpleNamespace(plex_enabled=True, plex_server_url="server", plex_library_key="east")
    reads = []

    def cached() -> Any:
        reads.append(1)
        return SimpleNamespace(plex_items=_artists()), {}

    service._settings = lambda: settings
    service._artist_names = lambda: SimpleNamespace(cached_model=cached)
    page, _ = open_page(qtbot, service, PlexArtistsTool())
    edit = page.findChild(QLineEdit, "toolRunFilter_artists")
    picker = edit.findChild(ArtistChoice)
    qtbot.waitUntil(lambda: bool(picker.items))
    edit.setFocus()
    qtbot.keyClicks(edit, "ech")
    assert len(picker.matches) == 4 and picker.matches[-1].value == "The Écho"
    assert picker.matches[0].label != picker.matches[2].label
    qtbot.keyClick(edit, Qt.Key.Key_Return)
    assert edit.text() == "Écho" and not page.busy and not service.calls
    qtbot.keyClicks(edit, "; echo,")
    qtbot.keyClick(edit, Qt.Key.Key_Escape)
    assert edit.text() == "Écho; echo,"
    qtbot.keyClicks(edit, " t")
    qtbot.keyClick(edit, Qt.Key.Key_Return)
    assert edit.text() == "Écho; Echo, The" and len(reads) == 1 and not service.calls
    query = page.query()
    assert [a.key for a in query["artist_choices"]] == ["2", "3"]
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    assert {row.key for row in page.rows} == {"2", "3"}
    settings.plex_library_key = "west"
    with pytest.raises(ValueError):
        PlexArtistsTool().audit(service, lambda *_: None, lambda: False, query=query)
    edit.setText("; ;")
    with pytest.raises(ValueError):
        PlexArtistsTool().audit(service, lambda *_: None, lambda: False, query=page.query())
    page.shutdown()


def test_plex_exact_id_cannot_expand_a_merge() -> None:
    from types import SimpleNamespace

    import pytest
    from tests.ui.test_v099e_plex_artists import Service, item

    from beatneat.ui.plex_artists_tool import PlexArtistsTool
    from beatneat.ui.plex_details import ChosenArtist

    service = Service(
        [
            item(
                "2",
                "Écho",
                "duplicate_items",
                merge={"mergeable": True, "identity_id": "same", "member_rating_keys": ["2", "4"]},
            )
        ]
    )
    service._settings = lambda: SimpleNamespace(
        plex_enabled=True, plex_server_url="server", plex_library_key="east"
    )
    query = {
        "artists": "Écho",
        "artist_choices": (ChosenArtist(0, "Écho", "2", ("server", "east")),),
    }
    with pytest.raises(ValueError):
        PlexArtistsTool().audit(service, lambda *_: None, lambda: False, query=query)


def test_album_picker_rechecks_artist_ids_and_rejects_wrong_rows(qtbot: Any) -> None:
    from types import SimpleNamespace

    import pytest
    from tests.ui.test_v099e_duplicate_albums import Service, group
    from tests.ui.tool_pages import open_page

    from beatneat.ui.album_duplicates_tool import AlbumDuplicatesTool

    service = Service([])
    artists = list(_artists())
    reads = []
    scope = SimpleNamespace(plex_enabled=True, plex_server_url="server", plex_library_key="east")
    service._settings = lambda: scope
    service._artist_names = lambda: SimpleNamespace(
        cached_model=lambda: (SimpleNamespace(plex_items=_artists()), {}),
        plex_artists=lambda _cancel: (artists, {"status": "read"}),
    )
    fetched = [{**group(1), "artist": {"rating_key": "4", "title": "Écho"}}]

    def audit(**options: Any) -> dict[str, Any]:
        reads.append(options)
        return {"items": fetched, "total": len(fetched), "albums_total": 2}

    service.audit_plex_album_duplicates = audit
    tool = AlbumDuplicatesTool()
    page, _ = open_page(qtbot, service, tool)
    picker = page._view.artist_picker
    assert picker is not None
    qtbot.waitUntil(lambda: bool(picker.items))
    picker.edit.setFocus()
    qtbot.keyClicks(picker.edit, "echo")
    qtbot.keyClick(picker.edit, Qt.Key.Key_Down)
    qtbot.keyClick(picker.edit, Qt.Key.Key_Down)
    qtbot.keyClick(picker.edit, Qt.Key.Key_Return)
    qtbot.keyClicks(picker.edit, "; echo,")
    qtbot.keyClick(picker.edit, Qt.Key.Key_Return)
    assert not page.busy and not reads
    query = page.query()
    result = tool.audit(service, lambda *_: None, lambda: False, query=query)
    assert reads[0]["artist_rating_keys"] == ["4", "3"]
    assert result.rows[0].key == "7:1" and result.rows[0].starts_unchecked
    fetched[0]["artist"]["rating_key"] = "2"
    with pytest.raises(ValueError):
        tool.audit(service, lambda *_: None, lambda: False, query=query)
    artists.pop()
    with pytest.raises(ValueError):
        tool.audit(service, lambda *_: None, lambda: False, query=query)
    assert len(reads) == 2
    page.shutdown()


def test_one_write_only_lists_eligible_receipts_and_keeps_folder_separate(qtbot: Any) -> None:
    from PySide6.QtWidgets import QPushButton
    from tests.ui.test_v099h_media_servers import _activity, _open, _Service

    from beatneat.ui.media_servers_page import REFRESH

    data = _activity({})
    first, second = data["entries"]
    first["tracks"] = [{"path": "demo/entry.flac", "title": "Day · The Échos", "detail": "Tags"}]
    first["outcome"] = "done"
    second["writes_files"] = False
    data["entries"].extend(
        [
            {**first, "operation_ids": ["a" * 32], "outcome": "undone"},
            {**first, "operation_ids": ["b" * 32], "outcome": "failed"},
            {k: v for k, v in second.items() if k != "outcome"}
            | {"writes_files": True, "operation_ids": ["c" * 32]},
        ]
    )
    service = _Service(**{"history.activity": data})
    page, _ = _open(qtbot, service, REFRESH)
    page.set_filter_values({"scope": "one"})
    picker = page._view.receipt_picker
    assert picker
    qtbot.waitUntil(lambda: bool(picker.items))
    field = picker.edit
    browse = page.findChild(QPushButton, "toolRunBrowse_scope_value")
    assert browse.isHidden() and len(picker.items) == 1
    calls = list(service.calls)
    field.setFocus()  # a person types here; the window keeps its focus while a page is built
    for term in ("echo", "entry", first["at"][:10]):
        field.clear()
        qtbot.keyClicks(field, term)
        assert len(picker.matches) == 1 and first["operation_ids"][0] in picker.matches[0].label
    qtbot.keyClick(field, Qt.Key.Key_Return)
    assert field.text() == first["operation_ids"][0]
    assert not page.busy and not service.jobs and service.calls == calls
    page.set_filter_values({"scope": "folder"})
    assert not browse.isHidden() and not field.text()
    field.setText("demo")
    page.set_filter_values({"scope": "one"})
    assert field.text() == first["operation_ids"][0]
    field.setText("f" * 32)
    assert page.query()["scope_value"] == "f" * 32
    page.shutdown()


def test_switch_library_while_picker_is_open(qtbot: Any) -> None:
    from types import SimpleNamespace

    from PySide6.QtWidgets import QLineEdit

    from beatneat.ui.plex_details import ArtistChoice
    from beatneat.ui.tool_suggestions import Suggestion

    edit = QLineEdit()
    qtbot.addWidget(edit)
    settings = SimpleNamespace(plex_enabled=True, plex_server_url="server", plex_library_key="east")
    edit._user_settings = settings
    picker = ArtistChoice(edit)
    picker.library = ("server", "east")
    choice = Suggestion("21", "Name", "Name · Plex 21", "name")
    picker.items = (choice,)
    edit.show()
    qtbot.keyClicks(edit, "na")
    assert picker.matches == [choice]
    settings.plex_library_key = "west"
    picker.accept(choice)
    assert not picker.chosen and edit.text() == "na"
    assert not picker.popup.isVisible() and not picker.items


def test_save_and_reopen_folded_combination(qtbot: Any, tmp_path: Path) -> None:
    from beatneat.ui.saved_views_dialog import SavedViewsDialog

    factory, _ = _library(tmp_path)
    window = _window(qtbot, factory)
    rail = window.review_workspace.filters_rail
    keys = {"change:title", "issue:low"}
    for key in keys:
        rail.entries[key].click()
    rail.headings["change"].click()
    count = window.review_page.review_model.rowCount()
    rail.save_button.click()
    dialog = window.findChild(SavedViewsDialog)
    qtbot.waitUntil(lambda: not dialog._runner.busy)
    assert set(dialog._current.facets) == keys
    dialog._name.setText("Sample queue")
    dialog._save.click()
    qtbot.waitUntil(lambda: not dialog._runner.busy and dialog._picker.count() == 2)
    window.review_queue_controller.clear_review_filters()
    dialog._picker.setCurrentIndex(1)
    dialog._open.click()
    qtbot.waitUntil(lambda: set(window.review_queue_controller.review_facets) == keys)
    assert len(window.review_page.review_filter_chip_row.chips) == 2
    assert window.review_page.review_model.rowCount() == count
    assert not rail.headings["change"].isChecked()
    assert "1 active" in rail.headings["change"].accessibleName()


@pytest.mark.parametrize("size", ["large", "medium"])
def test_evidence_with_help_leaves_the_proposal_readable(qtbot, qapp, tmp_path, monkeypatch, size):
    from PySide6.QtWidgets import QAbstractButton

    from beatneat.config import UserSettings
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.ui.app import build_main_window
    from beatneat.ui.fonts import register_bundled_fonts
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.navigation_map import Workspace
    from beatneat.ui.service_task import TaskRunner

    register_bundled_fonts()
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    settings = UserSettings(font_size=size)
    engine = create_database(tmp_path / "index.sqlite3")
    factory = create_session_factory(engine)
    old = qapp.styleSheet()
    window = build_main_window(
        qapp, settings, lambda: MainWindow(factory, user_settings=settings, defer_startup_work=True)
    )
    qtbot.addWidget(window)
    try:
        window.resize(1000, 700)
        window.show()
        window.navigation.setCurrentRow(Workspace.REVIEW)
        window.lazy_pages.ensure(Workspace.REVIEW)
        qapp.processEvents()
        # The empty queue shows a prompt until a song is selected.
        workspace = window.review_workspace
        assert workspace.choose_heading.isVisible()
        workspace.show_selection_summary(False)
        title = window.review_page.review_proposal_title
        assert title.height() >= title.heightForWidth(title.width())
        window.guidance.toggle_help()
        page = window.review_workspace
        qapp.processEvents()
        page.set_evidence_visible(True)
        qapp.processEvents()
        title = window.review_page.review_proposal_title
        assert page.filters_button.isVisible()
        assert page.evidence_drawer.isVisible() and window.help_panel.isVisible()
        for name in (
            "reviewerDecisionMenuButton",
            "revokeReviewerDecisionButton",
            "showAllDecisionsButton",
        ):
            button = page.evidence_drawer.findChild(QAbstractButton, name)
            assert button.width() >= button.minimumSizeHint().width(), name
        assert title.isVisible()
        assert page.proposal_content.width() <= page.proposal_scroll.viewport().width(), (
            page.workspace_splitter.sizes(),
            title.geometry(),
            page.proposal_content.minimumSizeHint(),
        )
        assert title.height() >= title.heightForWidth(title.width())
        page.workspace_splitter.setSizes((0, 151, 290))
        qapp.processEvents()
        guidance = window.review_page.review_operator_guidance
        assert guidance.height() >= guidance.heightForWidth(guidance.width())
        page.filters_button.click()
        assert page.filters_rail.isVisible()
        page.filters_button.click()
        window.resize(1540, 920)
        qapp.processEvents()
        page.set_evidence_visible(False)
        assert page.queue_panel.isVisible()
    finally:
        window.hide()
        qapp.setStyleSheet(old)
        engine.dispose()
