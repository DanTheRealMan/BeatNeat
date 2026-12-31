"""0.8.15: narrow windows; the columns shrink to fit.

At 1366 or 1024 px, or at Large text, Library's and Review's columns used to overflow into a
horizontal scroll bar. ``ui/table_fit.py`` fits them: elastic columns share the width (each at
least its minimum, eliding their text), compact columns keep their content width, a column the
user resized keeps the user's width (remembered as before), and a horizontal scroll bar appears
only when the minimums do not fit. A synthetic database only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import (
    QFontMetrics,
    QHelpEvent,
    QImage,
    QMouseEvent,
    QPainter,
    QStandardItem,
    QStandardItemModel,
)
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QHeaderView,
    QMenu,
    QStyleOptionViewItem,
    QTableView,
    QToolTip,
    QWidget,
)
from tests.albums_fixtures import seed_tracks

from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.ui_state_repository import (
    TableLayoutRepository,
    TableLayoutState,
)
from beatneat.ui import library_workspace
from beatneat.ui.design_system import STATE_KEY_ROLE
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.library_workspace import (
    INVENTORY_ALBUM_COLUMN,
    INVENTORY_ARTIST_COLUMN,
    INVENTORY_FORMAT_COLUMN,
    INVENTORY_LENGTH_COLUMN,
    INVENTORY_NEEDS_COLUMN,
    INVENTORY_SELECT_COLUMN,
    INVENTORY_STATE_COLUMN,
    INVENTORY_TITLE_COLUMN,
    INVENTORY_YEAR_COLUMN,
    LIBRARY_NEEDS_ROLE,
    LIBRARY_OUTSIDE_CHANGE_LABEL,
    TRACK_FIT,
    LibraryNeedsDelegate,
    fitted_column_widths,
)
from beatneat.ui.list_layout_store import layout_store
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.table_fit import (
    FIT_ACTION_TEXT,
    FitColumn,
    TableFit,
    add_fit_action,
    fit_table,
    fit_widths,
    fitter_for,
)
from beatneat.ui.table_widgets import PersistentTableBehavior, table_column_ids
from beatneat.ui.theme import stylesheet_for_theme

ELASTIC = (
    INVENTORY_TITLE_COLUMN,
    INVENTORY_ARTIST_COLUMN,
    INVENTORY_ALBUM_COLUMN,
)


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    seed_tracks(factory, tmp_path / "Music")
    return factory


def _settle(qtbot: Any, ms: int = 80) -> None:
    QApplication.processEvents()
    QCoreApplication.sendPostedEvents()
    qtbot.wait(ms)


@pytest.fixture
def styled() -> None:
    """The desktop's fonts and Midnight style sheet at Medium text, so the widths are real ones.

    (The UI conftest gives the next test its own style sheet back.)
    """

    application = QApplication.instance()
    assert isinstance(application, QApplication)
    register_bundled_fonts()
    application.setStyleSheet(stylesheet_for_theme("midnight", "medium"))


def _window(qtbot: Any, factory: SessionFactory, width: int, height: int = 768) -> MainWindow:
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.resize(width, height)
    window.show()
    qtbot.waitExposed(window)
    return window


def _no_horizontal_scroll(table: QTableView) -> bool:
    return table.horizontalHeader().length() <= table.viewport().width() + 1


def _fills(table: QTableView) -> bool:
    return abs(table.horizontalHeader().length() - table.viewport().width()) <= 2


def _assert_fits_or_scrolls_at_minimums(table: QTableView) -> None:
    fitter = fitter_for(table)
    assert fitter is not None
    needed = sum(
        column.minimum if column.role == "elastic" else column.width for column in fitter.plan()
    )
    if needed > table.viewport().width():
        assert table.horizontalScrollBar().maximum() > 0
        assert abs(table.horizontalHeader().length() - needed) <= 2
    else:
        assert _fills(table)


# -- the arithmetic -----------------------------------------------------------------------------


def test_elastic_columns_share_the_room_by_weight_and_fill_it() -> None:
    widths = fit_widths(
        1000,
        [
            FitColumn(0, "elastic", 10, minimum=80, weight=2),
            FitColumn(1, "compact", 100),
            FitColumn(2, "elastic", 10, minimum=80, weight=1),
            FitColumn(3, "fixed", 300),
        ],
    )
    assert widths[1] == 100 and widths[3] == 300  # compact and fixed keep theirs
    assert widths[0] + widths[2] == 600  # the room left over, all of it
    assert abs(widths[0] - 2 * widths[2]) <= 1


def test_a_column_whose_share_is_below_its_minimum_gets_the_minimum() -> None:
    widths = fit_widths(
        500,
        [
            FitColumn(0, "elastic", 10, minimum=60, weight=1),
            FitColumn(1, "elastic", 10, minimum=300, weight=1),
        ],
    )
    assert widths == {0: 200, 1: 300}


def test_when_the_minimums_do_not_fit_each_takes_its_minimum_and_the_table_scrolls() -> None:
    columns = [
        FitColumn(0, "elastic", 10, minimum=150),
        FitColumn(1, "compact", 120),
        FitColumn(2, "elastic", 10, minimum=150),
    ]
    widths = fit_widths(300, columns)
    assert widths == {0: 150, 1: 120, 2: 150}
    assert sum(widths.values()) > 300


def test_without_an_elastic_column_the_last_one_takes_the_rest() -> None:
    widths = fit_widths(500, [FitColumn(0, "fixed", 100), FitColumn(1, "compact", 100)])
    assert widths == {0: 100, 1: 400}
    assert fit_widths(150, [FitColumn(0, "fixed", 100), FitColumn(1, "fixed", 100)]) == {
        0: 100,
        1: 100,
    }


def test_a_column_cannot_be_both_elastic_and_compact() -> None:
    with pytest.raises(ValueError, match="cannot be elastic and compact"):
        TableFit(elastic={1: 5}, compact={1: "00"})


# -- Library and Review at 1366 px --------------------------------------------------------------


def test_identical_library_state_badges_reuse_painting(
    qtbot: Any, styled: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    table = QTableView()
    qtbot.addWidget(table)
    delegate = library_workspace.LibraryTrackStateDelegate(table)
    model = QStandardItemModel(2, 1)
    for row in range(2):
        index = model.index(row, 0)
        model.setData(index, "Read", Qt.ItemDataRole.DisplayRole)
        model.setData(index, "read", STATE_KEY_ROLE)

    paints = 0
    original = library_workspace.paint_state_badge

    def observe(*args: Any, **kwargs: Any) -> Any:
        nonlocal paints
        paints += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(library_workspace, "paint_state_badge", observe)
    canvas = QImage(144, 64, QImage.Format.Format_ARGB32_Premultiplied)
    canvas.fill(Qt.GlobalColor.transparent)
    option = QStyleOptionViewItem()
    option.initFrom(table)
    option.widget = table
    option.font = table.font()
    painter = QPainter(canvas)
    try:
        for row in range(2):
            option.rect = QRect(0, row * 32, 144, 32)
            delegate.paint(painter, option, model.index(row, 0))
    finally:
        painter.end()

    assert paints == 1
    assert canvas.pixelColor(17, 16).alpha() > 0
    assert canvas.pixelColor(17, 16) == canvas.pixelColor(17, 48)


def test_library_needs_chips_show_full_words_and_count_the_rest(qtbot: Any) -> None:
    table = QTableView()
    qtbot.addWidget(table)
    model = QStandardItemModel(1, 1)
    index = model.index(0, 0)
    model.setData(
        index,
        (("no_cover", "No cover"), ("incomplete_album", "Missing from album")),
        LIBRARY_NEEDS_ROLE,
    )
    font = table.font()
    metrics = QFontMetrics(font)
    width = metrics.horizontalAdvance("No cover") + metrics.horizontalAdvance("+1") + 36
    chips = LibraryNeedsDelegate.chips(QRect(0, 0, width, 30), font, index)
    assert [label for _, label, _ in chips] == ["No cover", "+1"]


def test_a_narrow_needs_cell_prioritizes_the_full_outside_change_label(qtbot: Any) -> None:
    table = QTableView()
    qtbot.addWidget(table)
    model = QStandardItemModel(1, 1)
    index = model.index(0, 0)
    label = LIBRARY_OUTSIDE_CHANGE_LABEL
    model.setData(
        index,
        (("outside", label), ("no_cover", "No cover"), ("no_genre", "No genre")),
        LIBRARY_NEEDS_ROLE,
    )
    font = table.font()
    metrics = QFontMetrics(font)
    narrow_width = metrics.horizontalAdvance(label) + 20
    narrow = LibraryNeedsDelegate.chips(QRect(0, 0, narrow_width, 30), font, index)
    assert [text for _, text, _ in narrow] == [label]

    fitted_width = fitted_column_widths(font)[INVENTORY_NEEDS_COLUMN]
    fitted = LibraryNeedsDelegate.chips(QRect(0, 0, fitted_width - 1, 30), font, index)
    assert [text for _, text, _ in fitted] == [label, "+2"]


@pytest.mark.parametrize("width", [1366, 1024])
def test_the_library_list_fits_until_its_columns_reach_their_minimums(
    qtbot: Any, session_factory: SessionFactory, styled: None, width: int
) -> None:
    window = _window(qtbot, session_factory, width)
    try:
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        window.library_workspace.show_library_view("tracks")
        _settle(qtbot)
        table = window.library_page.inventory_table
        _assert_fits_or_scrolls_at_minimums(table)

        fitter = fitter_for(table)
        assert fitter is not None
        plan = {column.logical: column for column in fitter.plan()}
        # The short columns keep their content width; the long ones share the rest. Some of the
        # short ones give their room to the names in a narrow window (0.9.10).
        short = (
            INVENTORY_YEAR_COLUMN,
            INVENTORY_LENGTH_COLUMN,
            INVENTORY_FORMAT_COLUMN,
            INVENTORY_STATE_COLUMN,
            INVENTORY_NEEDS_COLUMN,
        )
        for column in (column for column in short if column in plan):
            assert plan[column].role == "compact"
            assert table.columnWidth(column) == plan[column].width
        for column in ELASTIC:
            assert plan[column].role == "elastic"
            assert table.columnWidth(column) >= plan[column].minimum
    finally:
        window.close()


def test_the_review_queue_has_no_horizontal_scroll_bar_at_1366(
    qtbot: Any, session_factory: SessionFactory, styled: None
) -> None:
    window = _window(qtbot, session_factory, 1366)
    try:
        window.navigation.setCurrentRow(Workspace.REVIEW)
        _settle(qtbot)
        table = window.review_page.review_table
        assert table.isVisible()
        assert _no_horizontal_scroll(table) and _fills(table)
    finally:
        window.close()


def test_the_albums_list_fits_and_hidden_columns_take_no_width(
    qtbot: Any, session_factory: SessionFactory, styled: None
) -> None:
    window = _window(qtbot, session_factory, 1366)
    try:
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        window.library_workspace.albums_view_button.click()
        controller = window.albums_controller
        qtbot.waitUntil(
            lambda: controller.index is not None and not controller.reading, timeout=20_000
        )
        controller.set_filter("all")
        controller.set_layout("list")
        _settle(qtbot)
        table = window.albums_view.table
        assert _no_horizontal_scroll(table) and _fills(table)
        # Showing a column from the menu fits it in too.
        table.setColumnHidden(6, False)
        _settle(qtbot)
        assert _no_horizontal_scroll(table) and _fills(table)
        menu = table.column_menu()
        assert any(action.text() == FIT_ACTION_TEXT for action in menu.actions())
    finally:
        window.close()


# -- the user's widths ---------------------------------------------------------------------------


def _drag_edge(table: QTableView, column: int, dx: int) -> None:
    """Drag a column's right edge in the header, as the user does."""

    header = table.horizontalHeader()
    viewport = header.viewport()
    edge = header.sectionViewportPosition(column) + header.sectionSize(column) - 1
    y = header.height() // 2
    start = QPoint(edge, y)
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    for step in range(1, 6):
        point = QPointF(edge + dx * step / 5, y)
        move = QMouseEvent(
            QEvent.Type.MouseMove,
            point,
            viewport.mapToGlobal(point),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(viewport, move)
    QTest.mouseRelease(
        viewport,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        QPoint(edge + dx, y),
    )


def test_a_width_the_user_dragged_survives_a_resize_and_a_restart(
    qtbot: Any, session_factory: SessionFactory, styled: None
) -> None:
    window = _window(qtbot, session_factory, 1920, 1000)
    try:
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        window.library_workspace.show_library_view("tracks")
        _settle(qtbot)
        table = window.library_page.inventory_table
        before = table.columnWidth(INVENTORY_ARTIST_COLUMN)
        _drag_edge(table, INVENTORY_ARTIST_COLUMN, 60)
        _settle(qtbot, 300)
        dragged = table.columnWidth(INVENTORY_ARTIST_COLUMN)
        assert abs(dragged - (before + 60)) <= 3
        assert _fills(table)  # the other columns made room

        window.resize(1366, 768)
        _settle(qtbot, 300)
        assert table.columnWidth(INVENTORY_ARTIST_COLUMN) == dragged
        _assert_fits_or_scrolls_at_minimums(table)
        window.resize(1920, 1000)
        _settle(qtbot, 300)
        assert table.columnWidth(INVENTORY_ARTIST_COLUMN) == dragged

        columns = table_column_ids(window.inventory_model)
        saved = layout_store(session_factory).list_layout(
            session_factory, "library-tracks", columns
        )
        assert saved is not None
        assert saved.widths == {columns[INVENTORY_ARTIST_COLUMN]: dragged}
    finally:
        window.close()

    restarted = _window(qtbot, session_factory, 1366)
    try:
        restarted.navigation.setCurrentRow(Workspace.LIBRARY)
        restarted.library_workspace.show_library_view("tracks")
        _settle(qtbot)
        table = restarted.library_page.inventory_table
        assert table.columnWidth(INVENTORY_ARTIST_COLUMN) == dragged
        _assert_fits_or_scrolls_at_minimums(table)

        # Fit columns to the window gives it back to the fit, and forgets it.
        menu = restarted.library_workspace.column_menu()
        [action] = [action for action in menu.actions() if action.text() == FIT_ACTION_TEXT]
        assert action.isEnabled()
        action.trigger()
        _settle(qtbot, 400)
        fitter = fitter_for(table)
        assert fitter is not None and fitter.user_widths() == {}
        _assert_fits_or_scrolls_at_minimums(table)
        saved = layout_store(session_factory).list_layout(
            session_factory, "library-tracks", table_column_ids(restarted.inventory_model)
        )
        assert saved is not None and saved.widths == {}
    finally:
        restarted.close()


@pytest.mark.parametrize("font_size", ["medium", "large"])
def test_the_minimums_hold_and_only_then_the_table_scrolls(
    qtbot: Any, session_factory: SessionFactory, styled: None, font_size: str
) -> None:
    window = _window(qtbot, session_factory, 1366)
    try:
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        window.library_workspace.show_library_view("tracks")
        window.settings_form.apply_display_scale(font_size)
        table = window.library_page.inventory_table
        font = table.font()
        font.setPointSizeF(font.pointSizeF() * (1.2 if font_size == "large" else 1.0))
        table.setFont(font)
        # Details open at a narrow window: less room than the minimums need.
        window.resize(900, 700)
        window.library_workspace.track_details_toggle.setChecked(True)
        _settle(qtbot, 300)
        fitter = fitter_for(table)
        assert fitter is not None
        plan = {column.logical: column for column in fitter.plan()}
        for column in ELASTIC:
            assert table.columnWidth(column) >= plan[column].minimum
        needed = sum(
            plan[column].minimum if plan[column].role == "elastic" else plan[column].width
            for column in plan
        )
        if needed > table.viewport().width():
            assert table.horizontalHeader().length() > table.viewport().width()
            assert table.horizontalScrollBar().maximum() > 0
        else:
            assert _fills(table)
    finally:
        window.close()


def test_a_layout_saved_before_keeps_the_widths_the_user_had_changed(
    qtbot: Any, session_factory: SessionFactory, styled: None
) -> None:
    # Use an in-memory probe so the fixture's older database records exist before its first
    # layout import into the local application data.
    probe = MainWindow(create_session_factory(create_database("sqlite://")))
    qtbot.addWidget(probe)
    defaults = list(fitted_column_widths(probe.library_page.inventory_table.font()))
    columns = probe.inventory_model.columnCount()
    probe.close()
    saved = list(defaults[:INVENTORY_SELECT_COLUMN])
    saved[INVENTORY_ALBUM_COLUMN] = defaults[INVENTORY_ALBUM_COLUMN] + 90
    with session_factory() as session:
        # A 0.8.14 layout: widths and sort, no user_columns.
        TableLayoutRepository(session).save(
            "library-tracks",
            TableLayoutState(
                widths=tuple(saved), sort_column=INVENTORY_TITLE_COLUMN, descending=False
            ),
        )
        session.commit()
    window = _window(qtbot, session_factory, 1366)
    try:
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        window.library_workspace.show_library_view("tracks")
        _settle(qtbot)
        table = window.library_page.inventory_table
        fitter = fitter_for(table)
        assert fitter is not None
        assert fitter.user_widths() == {INVENTORY_ALBUM_COLUMN: saved[INVENTORY_ALBUM_COLUMN]}
        assert table.columnWidth(INVENTORY_ALBUM_COLUMN) == saved[INVENTORY_ALBUM_COLUMN]
        _assert_fits_or_scrolls_at_minimums(table)
        assert columns == len(defaults) == len(saved) + 3
    finally:
        window.close()


# -- a plain table: the helper on its own --------------------------------------------------------


def test_a_plain_table_fits_shows_the_full_text_and_offers_fit_in_its_menu(qtbot: Any) -> None:
    host = QWidget()
    qtbot.addWidget(host)
    table = QTableView(host)
    model = QStandardItemModel(1, 3, table)
    model.setHorizontalHeaderLabels(["Path", "Size", "Note"])
    model.setItem(0, 0, QStandardItem("C:/Music/A very long folder name/Another one/song.mp3"))
    model.setItem(0, 1, QStandardItem("4.2 MB"))
    model.setItem(0, 2, QStandardItem("kept"))
    table.setModel(model)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    fitter = fit_table(table, TableFit(elastic={0: 8, 2: 5}, compact={1: "000.0 MB"}))
    host.resize(500, 300)
    table.resize(500, 300)
    host.show()
    _settle(qtbot)
    assert _fills(table)
    assert table.textElideMode() == Qt.TextElideMode.ElideRight
    assert table.horizontalHeader().contextMenuPolicy() == Qt.ContextMenuPolicy.CustomContextMenu

    # The user's width wins (a width set by code counts as the user's too).
    table.setColumnWidth(2, 140)
    _settle(qtbot)
    assert table.columnWidth(2) == 140 and fitter.user_widths() == {2: 140}
    assert _fills(table)
    menu = QMenu()
    action = add_fit_action(menu, table)
    assert action is not None and action.isEnabled()
    action.trigger()
    assert fitter.user_widths() == {}

    # Hovering an elided cell shows its whole value.
    index = model.index(0, 0)
    position = table.visualRect(index).center()
    QApplication.sendEvent(
        table.viewport(),
        QHelpEvent(QEvent.Type.ToolTip, position, table.viewport().mapToGlobal(position)),
    )
    assert QToolTip.text() == model.item(0, 0).text()
    QToolTip.hideText()


@pytest.mark.parametrize(
    ("weights", "shares"),
    [({0: 2.0, 3: 2.0}, [2, 1, 1, 2]), ({}, [220, 160, 110, 110])],
    ids=["some have a share", "none has one"],
)
def test_a_column_without_a_share_never_weighs_its_pixels(
    qtbot: Any, weights: dict[int, float], shares: list[int]
) -> None:
    """0.9.9: a default width of 110 stood against shares of 2, and the columns that were to be
    the widest got their minimum."""

    table = QTableView()
    qtbot.addWidget(table)
    table.setModel(QStandardItemModel(1, 4, table))
    fit = TableFit(elastic=dict.fromkeys(range(4), 4), weights=weights)
    fitter = fit_table(table, fit, default_widths=(220, 160, 110, 110))
    table.resize(1000, 200)
    table.show()
    fitter.apply()
    widths = [table.columnWidth(column) for column in range(4)]
    room = sum(widths)
    # The pixels lost to rounding go to the last column.
    assert widths == pytest.approx([share * room / sum(shares) for share in shares], abs=4)


def test_persistent_behavior_with_a_fit_never_stretches_the_last_section(
    qtbot: Any, tmp_path: Path
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    host = QWidget()
    qtbot.addWidget(host)
    table = QTableView(host)
    model = QStandardItemModel(0, 3, table)
    model.setHorizontalHeaderLabels(["A", "B", "C"])
    table.setModel(model)
    behavior = PersistentTableBehavior(
        table,
        factory,
        table_id="fit-probe",
        default_widths=(100, 100, 100),
        stretch_last=True,
        fit=TableFit(elastic={0: 5, 1: 5}),
    )
    assert behavior.fitter is not None
    assert not table.horizontalHeader().stretchLastSection()
    assert TRACK_FIT.compact  # the Library's short columns keep their content width


def test_widths_a_table_sets_while_refilling_are_not_the_users(qtbot: Any) -> None:
    host = QWidget()
    qtbot.addWidget(host)
    table = QTableView(host)
    model = QStandardItemModel(0, 3, table)
    model.setHorizontalHeaderLabels(["Name", "Value", "Why"])
    table.setModel(model)
    fitter = fit_table(table, TableFit(elastic={0: 6, 1: 6, 2: 6}))
    table.resize(600, 200)
    host.resize(600, 200)
    host.show()
    _settle(qtbot)
    with fitter.setting_widths():
        table.setColumnWidth(0, 220)
        table.setColumnWidth(1, 110)
    _settle(qtbot)
    assert fitter.user_widths() == {}
    assert _fills(table)


# -- 0.8.37 part RD2 (V-04): columns that give way ----------------------------------------------


def _give_way_table(qtbot: Any, width: int) -> tuple[QTableView, Any, QWidget]:
    host = QWidget()
    qtbot.addWidget(host)
    table = QTableView(host)
    model = QStandardItemModel(1, 5, table)
    model.setHorizontalHeaderLabels(["File", "Artist", "Title", "Provider", "Integrity"])
    table.setModel(model)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    fitter = fit_table(
        table,
        TableFit(elastic={column: 4 for column in range(5)}, give_way=(4, 3, 1), comfort=12),
    )
    host.resize(width, 300)
    table.resize(width, 300)
    host.show()
    _settle(qtbot)
    return table, fitter, host


def test_a_narrow_table_hides_its_give_way_columns_in_order_and_shows_them_again(
    qtbot: Any,
) -> None:
    table, fitter, host = _give_way_table(qtbot, 1200)
    # One comfortable column: 12 characters and the cell's padding.
    character = int(12 * max(1, table.fontMetrics().averageCharWidth())) + 18
    # Wide: every column is comfortable, none gives way.
    assert fitter.given_way == frozenset()
    assert not any(table.isColumnHidden(column) for column in range(5))

    # Room for four comfortable columns: the first give-way column (Integrity) hides.
    for width, hidden in (
        (character * 4 + 30, {4}),
        (character * 3 + 30, {4, 3}),
        (character * 2 + 30, {4, 3, 1}),
    ):
        host.resize(width, 300)
        table.resize(width, 300)
        _settle(qtbot)
        assert fitter.given_way == frozenset(hidden), width
        assert {column for column in range(5) if table.isColumnHidden(column)} == hidden
        assert _fills(table)
    # File and Title never give way.
    assert not table.isColumnHidden(0) and not table.isColumnHidden(2)

    # Wider again: they come back in reverse order.
    host.resize(character * 4 + 30, 300)
    table.resize(character * 4 + 30, 300)
    _settle(qtbot)
    assert fitter.given_way == frozenset({4})
    host.resize(1200, 300)
    table.resize(1200, 300)
    _settle(qtbot)
    assert fitter.given_way == frozenset()
    assert not any(table.isColumnHidden(column) for column in range(5))
    assert fitter.user_widths() == {}  # the fitter's hiding is never the user's


def test_a_column_hidden_by_its_page_or_resized_by_the_user_never_gives_way(qtbot: Any) -> None:
    table, fitter, host = _give_way_table(qtbot, 1200)
    table.setColumnHidden(4, True)  # hidden by its page, not by the fitter
    table.setColumnWidth(3, 150)  # the user's width
    _settle(qtbot)
    assert fitter.user_widths() == {3: 150}
    host.resize(320, 300)
    table.resize(320, 300)
    _settle(qtbot)
    assert 4 not in fitter.given_way and 3 not in fitter.given_way
    assert not table.isColumnHidden(3)
    host.resize(1200, 300)
    table.resize(1200, 300)
    _settle(qtbot)
    assert table.isColumnHidden(4)  # the fitter never shows a column it did not hide


def test_columns_give_way_using_one_set_of_measurements(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    table, fitter, _host = _give_way_table(qtbot, 1200)
    measured: list[object] = []
    plan = fitter.plan

    def record_plan(**options: Any) -> object:
        result = plan(**options)
        measured.append(result)
        return result

    monkeypatch.setattr(fitter, "plan", record_plan)
    fitter._give_way(100)

    assert len(measured) == 1
    assert {column for column in range(5) if table.isColumnHidden(column)} == {1, 3, 4}


def test_the_review_queue_at_1366_keeps_title_artist_and_confidence(
    qtbot: Any, session_factory: SessionFactory, styled: None
) -> None:
    # 0.8.58 (Review option D): the list shows Title, Artist, Album, Changes, Confidence and
    # Integrity (the Columns menu shows Evidence, State, File and Provider); beside the filters
    # rail and the proposal, a 1366 px window keeps Title, Artist and Confidence.
    window = _window(qtbot, session_factory, 1366)
    try:
        window.navigation.setCurrentRow(Workspace.REVIEW)
        _settle(qtbot)
        table = window.review_page.review_table
        fitter = fitter_for(table)
        assert fitter is not None
        columns = range(table.model().columnCount())
        visible = {column for column in columns if not table.isColumnHidden(column)}
        assert {1, 2, 4} <= visible  # Artist, Title, Confidence
        assert 7 in fitter.given_way  # Duration integrity gives way first
        assert _no_horizontal_scroll(table) and _fills(table)
        window.resize(2400, 1080)
        _settle(qtbot, 200)
        assert fitter.given_way == frozenset()
        shown = {column for column in columns if not table.isColumnHidden(column)}
        assert shown == {1, 2, 3, 4, 7, 8}  # Artist, Title, Album, Confidence, Integrity, Changes
    finally:
        window.close()


def test_titles_stay_whole_while_there_is_room() -> None:
    """0.9.9: at 1280 pixels "What the check found" was cut although wider columns had room."""

    columns = (
        FitColumn(1, "elastic", 220, minimum=60, weight=220.0, title=80),
        FitColumn(2, "elastic", 480, minimum=60, weight=480.0, title=110),
        FitColumn(3, "elastic", 70, minimum=60, weight=70.0, title=170),
    )
    widths = fit_widths(700, columns)
    assert 170 <= widths[3] <= 172 and sum(widths.values()) == 700
    assert widths[1] >= 80 and widths[2] >= 110
    # Too little room for every title: those that need the least more stay whole.
    widths = fit_widths(280, columns)
    assert widths[1] >= 80 and widths[2] >= 110 and widths[3] >= 60
    assert sum(widths.values()) == 280


def test_adding_a_column_does_not_displace_a_visible_neighbour(qtbot: Any) -> None:
    table, fitter, _host = _give_way_table(qtbot, 1200)
    width = 4 * (12 * max(1, table.fontMetrics().averageCharWidth()) + 18) + 30
    fitter.apply(available=width)
    assert fitter.given_way == {4}
    fitter.show_column(4, True)
    fitter.apply(available=width)
    assert not any(table.isColumnHidden(i) for i in range(5))
