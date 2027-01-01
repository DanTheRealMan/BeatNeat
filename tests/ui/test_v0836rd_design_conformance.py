"""0.8.36 part RD: design conformance (V-01 to V-20).

The compact pipeline ribbon, icons in the button's text colour, neutral Review rows with a
StateBadge and a confidence bar, the Song match bar in Evidence, the EmptyState component
and Home's growing Recent changes panel. Synthetic widgets only.
"""

from __future__ import annotations

from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QTableView, QWidget

from beatneat.ui.design_system import EmptyState
from beatneat.ui.table_widgets import attach_empty_state


def test_empty_state_shows_only_while_the_view_has_no_rows(qtbot) -> None:  # type: ignore[no-untyped-def]
    host = QWidget()
    qtbot.addWidget(host)
    view = QTableView(host)
    model = QStandardItemModel(0, 2)
    view.setModel(model)
    cleared: list[bool] = []
    words = {"filter": "angel"}
    overlay = attach_empty_state(
        view,
        lambda: f"No tracks match '{words['filter']}'.",
        action_text="Clear filters",
        action=lambda: cleared.append(True),
    )
    host.resize(500, 300)
    host.show()
    assert overlay.showing()
    assert isinstance(overlay.state, EmptyState)
    assert overlay.state.message() == "No tracks match 'angel'."
    assert overlay.state.action.text() == "Clear filters"
    assert overlay.state.action.property("kind") == "quiet"
    overlay.state.action.click()
    assert cleared == [True]

    model.appendRow([QStandardItem("a"), QStandardItem("b")])
    assert not overlay.showing()
    model.removeRows(0, 1)
    assert overlay.showing()

    # An empty message (a list still loading) says nothing.
    words["filter"] = ""
    overlay.set_message(lambda: "")
    assert not overlay.showing()


def test_empty_state_follows_a_new_model_and_is_attached_once(qtbot) -> None:  # type: ignore[no-untyped-def]
    view = QTableView()
    qtbot.addWidget(view)
    first = QStandardItemModel(1, 1)
    view.setModel(first)
    overlay = attach_empty_state(view, "Nothing here yet.")
    assert not overlay.showing()
    second = QStandardItemModel(0, 1)
    view.setModel(second)
    overlay.refresh()
    assert overlay.showing()
    second.appendRow(QStandardItem("x"))
    assert not overlay.showing()
    assert attach_empty_state(view, "Other words.") is overlay
    second.removeRows(0, 1)
    assert overlay.state.message() == "Other words."
    # No action given: no button.
    assert overlay.state.action.isHidden()


def test_empty_state_survives_a_table_widget_deleting_its_own_model(qtbot) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QTableWidget

    table = QTableWidget(0, 2)
    overlay = attach_empty_state(table, "No results yet.")
    assert overlay.showing()
    table.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QCoreApplication.processEvents()  # the model's reset on the way out raised before 0.8.36


# -- V-02: the selection from the tokens ----------------------------------------------------


def test_the_selection_is_painted_from_the_tokens_with_one_leading_bar(qtbot) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QApplication

    from beatneat.ui.table_widgets import SelectionCheckBoxTableView
    from beatneat.ui.theme import THEME_TOKENS, stylesheet_for_theme

    application = QApplication.instance()
    assert isinstance(application, QApplication)
    table = SelectionCheckBoxTableView()
    qtbot.addWidget(table)
    table.setStyleSheet(stylesheet_for_theme("midnight"))
    model = QStandardItemModel(3, 3)
    for row in range(3):
        for column in range(3):
            model.setItem(row, column, QStandardItem(f"r{row}c{column}"))
    table.setModel(model)
    table.resize(420, 200)
    table.show()
    qtbot.waitExposed(table)
    table.selectRow(1)
    image = table.viewport().grab().toImage()
    ratio = image.devicePixelRatio()
    tokens = THEME_TOKENS["midnight"]
    y = int((table.rowViewportPosition(1) + table.rowHeight(1) // 2) * ratio)
    second = int((table.columnViewportPosition(1) + 1) * ratio)
    assert image.pixelColor(int(1 * ratio), y).name().upper() == tokens["accent"].upper()
    # Only the first visual column has the bar; the others are the solid accent-soft fill.
    assert image.pixelColor(second, y).name().upper() == QColor(tokens["accent_bg"]).name().upper()
    assert (
        image.pixelColor(int((table.columnViewportPosition(2) - 4) * ratio), y).name().upper()
        == QColor(tokens["accent_bg"]).name().upper()
    )


def test_every_type_style_in_the_code_has_a_rule() -> None:
    import re
    from pathlib import Path

    from beatneat.ui.theme import stylesheet_for_theme

    sheet = stylesheet_for_theme("midnight")
    ruled = set(re.findall(r'\[typeStyle="([a-zA-Z-]+)"\]', sheet))
    used: set[str] = set()
    for path in Path("src/beatneat/ui").rglob("*.py"):
        used |= set(re.findall(r'"typeStyle", "([a-zA-Z-]+)"', path.read_text(encoding="utf-8")))
    assert used, "no typeStyle found"
    assert used <= ruled, sorted(used - ruled)


def test_sub_controls_are_styled_from_the_tokens() -> None:
    from beatneat.ui.theme import stylesheet_for_theme

    for theme in ("midnight", "light"):
        sheet = stylesheet_for_theme(theme)
        assert "QScrollBar::add-page:vertical" in sheet
        assert "QSpinBox::up-arrow" in sheet and "chevron-up.svg" in sheet
        assert f"check-{theme}.svg" in sheet and f"radio-{theme}.svg" in sheet
        assert "QPushButton::menu-indicator" in sheet
        assert "QTableView::item:selected" in sheet


# -- 2A: an icon takes its control's text colour; no icon where none fits --------------------


def _ink(image) -> set[str]:  # type: ignore[no-untyped-def]
    """The opaque colours of an icon image (its strokes' cores)."""

    colours: set[str] = set()
    for y in range(image.height()):
        for x in range(image.width()):
            colour = image.pixelColor(x, y)
            if colour.alpha() == 255:
                colours.add(colour.name().upper())
    return colours


def test_undo_has_one_open_curve_without_a_crossbar(qapp: object) -> None:
    from PySide6.QtGui import QColor

    from beatneat.ui.action_icons import _icon_pixmap

    for size in (18, 23, 27, 36):
        undo = _icon_pixmap("undo", size, QColor("black")).toImage()
        back = _icon_pixmap("back", size, QColor("black")).toImage()
        mid = undo.width() // 2
        assert undo.pixelColor(mid, mid).alpha() == 0
        assert back.pixelColor(mid, mid).alpha() > 0
        assert any(undo.pixelColor(x, mid).alpha() for x in range(3 * mid // 2, undo.width()))


def test_action_icons_take_the_buttons_text_colour_and_follow_a_kind_change(qtbot) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QPalette
    from PySide6.QtWidgets import QPushButton

    from beatneat.ui.action_icons import decorate_action_buttons
    from beatneat.ui.theme import THEME_TOKENS, stylesheet_for_theme

    tokens = THEME_TOKENS["light"]
    host = QWidget()
    qtbot.addWidget(host)
    host.setStyleSheet(stylesheet_for_theme("light"))
    ordinary = QPushButton("Export", host)
    write = QPushButton("Undo latest batch…", host)
    write.setProperty("kind", "write")
    unmatched = QPushButton("Keep as is", host)
    decorate_action_buttons(host)

    def ink_of(button: QPushButton) -> set[str]:
        return _ink(button.icon().pixmap(QSize(18, 18)).toImage())

    assert ink_of(ordinary) == {tokens["text2"].upper()}
    assert ink_of(write) == {tokens["write_danger_text"].upper()}
    assert unmatched.icon().isNull()  # no icon fits "Keep as is": no plus-in-a-circle
    # A new kind repaints the icon in the new text colour.
    ordinary.setProperty("kind", "remove")
    ordinary.style().unpolish(ordinary)
    ordinary.style().polish(ordinary)
    assert (
        ordinary.palette().color(QPalette.ColorRole.ButtonText).name().upper()
        == tokens["danger"].upper()
    )
    assert ink_of(ordinary) == {tokens["danger"].upper()}


def test_write_menu_actions_are_marked_and_drawn_in_write_text(qtbot) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QMenu

    from beatneat.ui.action_icons import (
        WRITE_ACTION_PROPERTY,
        install_menu_painting,
        mark_write_action,
    )
    from beatneat.ui.theme import THEME_TOKENS, stylesheet_for_theme

    tokens = THEME_TOKENS["midnight"]
    menu = QMenu()
    qtbot.addWidget(menu)
    menu.setStyleSheet(stylesheet_for_theme("midnight"))
    menu.addAction("Approve")
    write = mark_write_action(menu.addAction("Approve and apply now…"))
    recycle = mark_write_action(menu.addAction("Move to the Recycle Bin…"), remove=True)
    install_menu_painting(menu)
    assert write.property(WRITE_ACTION_PROPERTY) is True
    assert recycle.property(WRITE_ACTION_PROPERTY) == "remove"
    menu.popup(QPoint(0, 0))
    qtbot.waitExposed(menu)
    image = menu.grab().toImage()
    ratio = image.devicePixelRatio()

    def colours_in(action) -> set[str]:  # type: ignore[no-untyped-def]
        rect = menu.actionGeometry(action)
        found: set[str] = set()
        for y in range(int(rect.top() * ratio), int(rect.bottom() * ratio)):
            for x in range(int(rect.left() * ratio), int(rect.right() * ratio)):
                found.add(image.pixelColor(x, y).name().upper())
        return found

    assert tokens["write_text"].upper() in colours_in(write)
    assert tokens["danger"].upper() in colours_in(recycle)
    menu.close()


# -- 3B: neutral Review rows, a StateBadge and the confidence bar -----------------------------


def test_review_state_texts_map_to_the_state_vocabulary() -> None:
    from beatneat.ui.design_system import percent_of, review_state_parts

    state, word, detail = review_state_parts("Ready · Metadata Changes")
    assert (state.key, word, detail) == ("ready", None, "Metadata changes")
    state, word, detail = review_state_parts("Applied · Undo available")
    assert (state.key, word, detail) == ("applied", None, "Undo available")
    assert review_state_parts("No Changes")[0].key == "up_to_date"
    assert review_state_parts("Approved")[0].key == "approved"
    state, word, detail = review_state_parts("Album Recheck Needed")
    assert (state.tone, state.emphasis, word, detail) == (
        "neutral",
        "outline",
        "Album recheck needed",
        "",
    )
    assert percent_of("87%") == 0.87
    assert percent_of("\N{EM DASH}") is None


def test_review_rows_are_neutral_and_keep_their_tone_data() -> None:
    from PySide6.QtCore import Qt

    from beatneat.ui.review_queue_index import review_cells
    from beatneat.ui.review_queue_model import ReviewQueueModel
    from beatneat.ui.table_widgets import PIPELINE_ROW_TONE_ROLE

    model = ReviewQueueModel()
    cells = review_cells(
        ("a.mp3", "Artist", "Title", "Album", "92%", "MusicBrainz", "Approved", "OK"), "success"
    )
    model.reset_rows([0], [cells])
    index = model.index(0, 2)
    assert model.data(index, Qt.ItemDataRole.BackgroundRole) is None
    assert model.data(index, PIPELINE_ROW_TONE_ROLE) == "success"


def test_the_match_score_is_the_song_match_bar(qtbot) -> None:  # type: ignore[no-untyped-def]
    from beatneat.ui.window_widgets import ConfidencePieChart, MatchScoreBar

    assert ConfidencePieChart is MatchScoreBar
    bar = MatchScoreBar("Recording confidence")
    qtbot.addWidget(bar)
    bar.set_score(0.5)
    assert bar.height() <= 12 and bar.width() == MatchScoreBar.BAR_WIDTH
    assert bar.toolTip() == "Recording confidence: 50%"
    image = bar.grab().toImage()
    ratio = image.devicePixelRatio()
    middle = int(bar.height() / 2 * ratio)
    left = image.pixelColor(int(10 * ratio), middle).name().upper()
    right = image.pixelColor(int((bar.width() - 10) * ratio), middle).name().upper()
    assert left != right  # the accent fill, then the track


# -- 1A: the compact pipeline ribbon ----------------------------------------------------------


def test_the_ribbon_is_compact_below_the_threshold_with_sentences_in_tool_tips(qtbot) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtWidgets import QLabel, QPushButton

    from beatneat.ui.pipeline_ribbon import (
        COMPACT_BELOW,
        FULL_FROM,
        PipelineCounts,
        PipelineRibbon,
    )

    ribbon = PipelineRibbon()
    qtbot.addWidget(ribbon)
    ribbon.update_counts(PipelineCounts(27, 0, 12, 14, 0, 1, attention=1))
    ribbon.resize(FULL_FROM + 100, 104)
    ribbon.show()
    qtbot.waitExposed(ribbon)
    assert not ribbon.compact and ribbon.height() == 104
    ribbon.resize(COMPACT_BELOW - 200, 104)
    qtbot.waitUntil(lambda: ribbon.compact)
    stage = ribbon.findChild(QPushButton, "pipelineStage3")
    assert ribbon.findChild(QLabel, "pipelineStage3Name").text() == "Identify"
    assert ribbon.findChild(QLabel, "pipelineStage3Count").text() == "12"
    assert ribbon.findChild(QLabel, "pipelineStage3Count").isVisibleTo(ribbon)
    assert not ribbon.findChild(QLabel, "pipelineStage3Detail").isVisibleTo(ribbon)
    assert "12 ready · 1 attention" in stage.toolTip()
    assert ribbon.findChild(QLabel, "pipelineStage4Name").text() == "Review"
    action = ribbon.findChild(QPushButton, "pipelineNextActionButton")
    assert action.text() == "Identify queue"
    assert "ready for provider lookup" in action.toolTip()
    assert not ribbon.action_context.isVisibleTo(ribbon)
    assert ribbon.height() < 104
    # Every stage keeps its state colours (the same states as the full ribbon).
    assert stage.property("stageState") == "current"
    ribbon.resize(FULL_FROM + 50, 104)
    qtbot.waitUntil(lambda: not ribbon.compact)
    assert ribbon.findChild(QLabel, "pipelineStage4Name").text() == "Review proposals"


# -- V-07 and 5A on the lists -----------------------------------------------------------------


def test_an_empty_background_reload_is_announced_after_it_stopped_reloading(
    qtbot,
    tmp_path,  # type: ignore[no-untyped-def]
) -> None:
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.domain.library import InventoryFilter
    from beatneat.ui.inventory_table_model import InventoryTableModel

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    model = InventoryTableModel(factory)
    model.set_background_reads(lambda: True)
    seen: list[bool] = []
    model.modelReset.connect(lambda: seen.append(model.reloading))
    with qtbot.waitSignal(model.rows_reloaded, timeout=10_000):
        model.set_filter(InventoryFilter(text="zqxj-no-match"))
    assert model.rowCount() == 0
    # The Library count read "Loading tracks…" forever: the reset came while still reloading.
    assert seen and seen[-1] is False


def test_the_damaged_sources_good_news_is_neutral(qtbot) -> None:  # type: ignore[no-untyped-def]
    from beatneat.ui.damaged_sources_panel import DamagedSourcesPanel

    panel = DamagedSourcesPanel()
    qtbot.addWidget(panel)
    panel.set_rows([])
    # 0.8.59: the good news is the list's EmptyState, neutral like every empty state.
    assert panel.empty_state.state.heading() == "No damaged files"
    assert panel.empty_state.state.objectName() == "emptyState"
    assert panel.detail.property("tone") == "neutral"


def test_journal_tables_say_when_they_are_empty(qtbot) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtGui import QStandardItemModel

    from beatneat.ui.history_workspace import HistoryWorkspace
    from beatneat.ui.table_widgets import EmptyStateOverlay

    table = HistoryWorkspace._table(
        "journalTest", "Test journal", QStandardItemModel(0, 2), (80, 80)
    )
    qtbot.addWidget(table)
    overlay = table.findChild(EmptyStateOverlay, "emptyStateOverlay")
    assert overlay is not None and overlay.showing()
    assert overlay.state.message() == "Nothing recorded here yet."


# -- V-17: one variant for both halves of the split button ------------------------------------


def test_the_split_button_menu_half_follows_its_face(qtbot) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtWidgets import QPushButton, QToolButton

    from beatneat.ui.design_system import link_split_button

    host = QWidget()
    qtbot.addWidget(host)
    face = QPushButton("Approve", host)
    menu_half = QToolButton(host)
    link_split_button(face, menu_half)
    assert menu_half.property("faceEnabled") is True
    face.setEnabled(False)
    assert menu_half.property("faceEnabled") is False
    face.setEnabled(True)
    assert menu_half.property("faceEnabled") is True


# -- 7A: Home shows a bounded recent activity list ----------------------------------------


def test_home_recent_activity_grows_with_the_viewport(qtbot) -> None:  # type: ignore[no-untyped-def]
    from datetime import UTC, datetime, timedelta

    from beatneat.application.home_overview import HomeOverview, RecentChange
    from beatneat.db.home_overview_repository import LibraryStatusCounts
    from beatneat.ui.home_workspace import CHANGE_ROWS_READ, HomeWorkspace

    home = HomeWorkspace()
    qtbot.addWidget(home)
    now = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
    changes = tuple(
        RecentChange(
            category="tags",
            is_undo=False,
            journal="file",
            operation_ids=(f"op-{index}",),
            count=1,
            moved=0,
            last_at=now - timedelta(minutes=index * 30),
            first_at=now - timedelta(minutes=index * 30),
            name=f"{index:02d}.mp3",
            path=f"C:/Music/{index:02d}.mp3",
        )
        for index in range(26)
    )
    status = LibraryStatusCounts(26, 1, 1, now)
    home.resize(900, 320)
    home.show()
    home.set_overview(HomeOverview(status, changes, now))
    assert len(home.change_rows()) == 6

    # 0.8.57: Recent activity sits under Your decisions. In one or two columns
    # the pair spans the page, so the window's height sets how many changes show.
    grid = home._dashboard
    home.resize(1366, 768)
    qtbot.waitUntil(lambda: len(home.change_rows()) > 6)
    pair = home._changes_panel.parentWidget()
    assert pair is not None and pair.objectName() == "homeDecisionsAndActivity"
    assert grid.getItemPosition(grid.indexOf(pair))[3] == 2  # across both columns
    compact_count = len(home.change_rows())
    home.resize(1366, 1080)
    qtbot.waitUntil(lambda: len(home.change_rows()) > compact_count)
    assert len(home.change_rows()) < 24
    assert all(row.isVisibleTo(home) for row in home.change_rows())

    home.resize(1366, 2200)
    qtbot.waitUntil(lambda: len(home.change_rows()) == 24)
    assert CHANGE_ROWS_READ == 24

    # The wide layout puts the pair beside Library quality and Configuration and health, and
    # the changes keep to those cards' height (short here: the six at least).
    home.resize(1920, 2200)
    qtbot.waitUntil(lambda: len(home.change_rows()) == 6)
    row = grid.getItemPosition(grid.indexOf(pair))[0]
    assert grid.getItemPosition(grid.indexOf(home._configuration))[0] == row
    home.resize(900, 320)
    qtbot.waitUntil(lambda: len(home.change_rows()) == 6)
    home.set_overview(HomeOverview(status, changes[:2], now))
    assert len(home.change_rows()) == 2


def test_home_recent_activity_fits_beside_actual_companion_cards(qtbot) -> None:  # type: ignore[no-untyped-def]
    from datetime import UTC, datetime

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QFrame, QVBoxLayout

    from beatneat.application.home_overview import HomeOverview, RecentChange
    from beatneat.db.home_overview_repository import LibraryStatusCounts
    from beatneat.ui.home_workspace import HomeWorkspace

    home = HomeWorkspace()
    qtbot.addWidget(home)
    home.resize(1920, 1080)
    home.show()
    qtbot.waitUntil(lambda: home._layout_ready)
    home.set_sections(())

    # Arrange the accepted T0923 shape independently of that topic's private widget names.
    dashboard = home._dashboard
    companion = QFrame()
    companion.setFixedHeight(700)
    decisions = QFrame()
    decisions.setFixedHeight(280)
    column = QWidget()
    stack = QVBoxLayout(column)
    stack.setContentsMargins(0, 0, 0, 0)
    stack.addWidget(decisions)
    stack.addWidget(home._changes_panel)
    dashboard.addWidget(companion, 0, 0, 1, 1, Qt.AlignmentFlag.AlignTop)
    dashboard.addWidget(column, 0, 1, 1, 1, Qt.AlignmentFlag.AlignTop)
    home._changes_panel.show()
    # The changes are fitted to the companion once it is laid out (a card not yet shown has no
    # height, and the six-row floor would answer instead of the fit).
    qtbot.waitUntil(
        lambda: (
            companion.isVisible()
            and column.isVisible()
            and column.x() > companion.geometry().right()
        )
    )
    now = datetime(2026, 11, 26, 0, 0, tzinfo=UTC)
    changes = tuple(
        RecentChange("tags", False, "file", (f"demo-{i}",), 1, 0, now, now) for i in range(24)
    )
    home.set_overview(HomeOverview(LibraryStatusCounts(24, 1, 1, now), changes, now))

    assert 6 <= len(home.change_rows()) < 12
    # The column's height at its laid-out width, what the grid gives it (its sizeHint measures
    # each wrapped row at Qt's narrower preferred width: taller than the rows are).
    assert column.heightForWidth(column.width()) <= companion.height()
    qtbot.waitUntil(lambda: column.height() == column.heightForWidth(column.width()))
    assert column.geometry().bottom() <= companion.geometry().bottom()
    assert all(row.isVisibleTo(home) for row in home.change_rows())


def test_home_trends_use_the_selected_period(qtbot) -> None:  # type: ignore[no-untyped-def]
    from datetime import UTC, datetime

    from PySide6.QtWidgets import QLabel, QPushButton

    from beatneat.application.library_analytics import HealthShare, HomeHealth
    from beatneat.ui.home_workspace import HomeWorkspace

    home = HomeWorkspace()
    qtbot.addWidget(home)
    home.resize(1366, 768)
    home.show()
    seven = home.findChild(QPushButton, "homeTrend7Button")
    thirty = home.findChild(QPushButton, "homeTrend30Button")
    assert seven is not None and thirty is not None
    assert seven.isChecked() and not thirty.isChecked()
    requested: list[int] = []
    home.trend_period_changed.connect(requested.append)
    thirty.click()
    assert requested == [30]
    assert not seven.isChecked() and thirty.isChecked()
    home.set_health(
        HomeHealth(
            datetime.now(UTC),
            20,
            (HealthShare("identified", "Identified", 9, 20, 1),),
            (),
            (),
            baseline_complete=True,
            baseline_tracks=18,
            recent_changes=17,
            trend_days=30,
        )
    )
    assert any("last 30 days" in label.text() for label in home.findChildren(QLabel))
    assert home.health_panel.table.horizontalHeaderItem(2).text() == "Change in 30 days"


def test_home_approval_pace_is_only_shown_with_facts_and_when_enabled(qtbot) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtWidgets import QLabel

    from beatneat.application.review_pace import BulkReviewPace, ReviewPace
    from beatneat.ui.home_workspace import HomeWorkspace

    home = HomeWorkspace()
    qtbot.addWidget(home)
    home.resize(1920, 1080)
    home.show()
    qtbot.waitUntil(lambda: home.decisions_panel is not None)
    pace = home.findChild(QLabel, "homeApprovalPace")
    bulk = home.findChild(QLabel, "homeBulkApprovalPace")
    assert pace is not None and pace.isHidden()
    assert bulk is not None and bulk.isHidden()
    home.set_decisions((), ReviewPace(6.2, 50))
    assert pace.isVisibleTo(home)
    # 0.8.59: the footer shows "One at a time 6 s each"; the sentence is its accessible name.
    assert pace.accessibleName() == "Approvals one at a time take you about 6 s each"
    assert "One at a time" in pace.text() and "6 s" in pace.text()
    assert "50 decisions" in pace.toolTip()
    # 0.8.58: the bulk figure is shown apart, once it has enough bulk actions of its own.
    assert bulk.isHidden()
    home.set_decisions((), ReviewPace(6.2, 50), BulkReviewPace(41.6, 25, 12))
    assert bulk.isVisibleTo(home)
    assert bulk.accessibleName() == "Bulk approvals take you about 42 s per batch of 25"
    assert "12 bulk actions" in bulk.toolTip()
    home.set_decisions((), None, BulkReviewPace(0.4, 2, 10))
    assert pace.isHidden()
    assert bulk.accessibleName() == "Bulk approvals take you about 1 s per batch of 2"
    home.set_decisions((), ReviewPace(6.2, 50), BulkReviewPace(41.6, 25, 12))
    home.set_approval_pace_enabled(False)
    assert pace.isHidden() and bulk.isHidden()
    home.set_approval_pace_enabled(True)
    assert pace.isVisibleTo(home) and bulk.isVisibleTo(home)


# -- V-01: every control that changes files is amber (a write) or a red outline (a removal) ---

WRITE_CONTROLS = (
    "undoLatestArtworkTransactionButton",
    "undoLatestFileTransactionButton",
    "undoLatestFilenameTransactionButton",
    "undoLatestBulkFileTransactionButton",
    "repairTruncatedFramesButton",
    "repairDurationHeaderButton",
    "repairFlacButton",
    # 0.8.64: Library > More's Repair MP4 containers… (it opens the Tools page).
    "repairMp4ContainersButton",
    "replaceFromBackupButton",
    "convertLosslessButton",
    "coverOnlyButton",
    # (Full Auto Process is a write while Full Auto is set up; disabled and plain until then.)
)
REMOVE_CONTROLS = ("clearAllBackupsButton",)


def test_every_file_changing_control_is_a_write_or_a_removal(qtbot, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtWidgets import QPushButton
    from tests.ui.lazy_pages import build_everything
    from tests.ui.look_alikes_pages import open_look_alikes

    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.ui.main_window import MainWindow

    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    try:
        build_everything(window)
        for name in WRITE_CONTROLS:
            button = window.findChild(QPushButton, name)
            assert button is not None, name
            assert button.property("kind") == "write" or button.property("writeAction"), name
        for name in REMOVE_CONTROLS:
            button = window.findChild(QPushButton, name)
            assert button is not None, name
            assert button.property("kind") == "remove", name
        # 0.9.10: Fingerprint look-alikes has the bar of the shared tool page.
        look_alikes = open_look_alikes(window)
        assert look_alikes.bar.apply_button.property("kind") == "remove"
        # The Approve menu's write is drawn in write-text.
        assert window.review_page.approve_and_apply_now_action.property("writeAction") is True
    finally:
        window.close()


def test_the_tool_windows_undo_buttons_are_writes(qtbot) -> None:  # type: ignore[no-untyped-def]
    # 0.8.37 (part RD2): the Credits windows retired onto the five-step page, whose Undo writes.
    from beatneat.ui.tool_run import ToolRunPage

    page = ToolRunPage(lambda: None)
    qtbot.addWidget(page)
    assert page.undo_button.property("kind") == "write"
    assert page.undo_button.property("writeAction") is True


def test_a_ribbon_sized_while_hidden_is_compact_when_first_shown(qtbot) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtWidgets import QStackedWidget

    from beatneat.ui.pipeline_ribbon import COMPACT_BELOW, PipelineRibbon

    stack = QStackedWidget()
    qtbot.addWidget(stack)
    first = QWidget()
    ribbon = PipelineRibbon()
    stack.addWidget(first)
    stack.addWidget(ribbon)
    stack.resize(COMPACT_BELOW - 300, 120)
    stack.show()
    qtbot.waitExposed(stack)
    assert not ribbon.compact  # its page was never shown
    stack.setCurrentWidget(ribbon)
    qtbot.waitUntil(lambda: ribbon.compact)
