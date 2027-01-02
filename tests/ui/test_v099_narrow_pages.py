"""0.9.9: the tool pages at 800 px with Large text, in the languages with long words. What a
person needs in order to choose stands there whole: wrapped, on a second line or in a wider
column. What is still cut says the rest on hover."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, Protocol

import pytest
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QPushButton,
    QStyle,
    QStyleOptionViewItem,
    QTableWidget,
    QWidget,
)
from tests.ui import test_v099c_library_checkup as checkup
from tests.ui import test_v099i_artist_names as names
from tests.ui import test_v099i_genres as genres
from tests.ui import test_v099j_folder_artwork as folders
from tests.ui import test_v099j_write_cover as covers
from tests.ui.test_v099i_genres import confirmed  # noqa: F401
from tests.ui.tool_pages import apply

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.appearance import appearance_stylesheet
from beatneat.ui.apply_summary import row_kind
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.tool_adapters_folder_art import review_row
from beatneat.ui.tool_changes import CHANGE_ROLE, CellNote, badge_width
from beatneat.ui.tool_common import change_rows
from beatneat.ui.words_first_layout import WordsFirstLayout
from beatneat.ui.write_confirmation import (
    ChangeRow,
    StructuredWriteDialog,
    WriteConfirmationSpec,
)

make_folders, make_covers = folders.make, covers.make


class Show(Protocol):
    def __call__(self, page: QWidget, width: int = 800) -> None: ...


@pytest.fixture(params=["de", "fr", "es"])
def show(qtbot: Any, request: Any) -> Iterator[Show]:
    """Shows a page with Large text, in one language after the other."""

    register_bundled_fonts()
    holder = QWidget()
    qtbot.addWidget(holder)
    holder.setStyleSheet(appearance_stylesheet("midnight", "large"))
    held: list[QWidget] = []

    def shown(page: QWidget, width: int = 800) -> None:
        if page.parent() is not holder:
            page.setParent(holder)
            held.append(page)
        holder.resize(width, 900)
        page.setGeometry(0, 0, width, 900)
        holder.show()
        page.show()
        for _ in range(10):
            QApplication.processEvents()

    with using_catalog(load_catalog(request.param)):
        yield shown
        for page in held:
            page.hide()
            page.setParent(None)


def _whole(widget: QWidget) -> bool:
    """The widget has the room its words need, and so have the widgets around it."""

    inside = widget.parentWidget()
    assert inside is not None
    return (
        widget.width() >= widget.sizeHint().width()
        and widget.height() >= widget.minimumSizeHint().height()
        and inside.rect().contains(widget.geometry())
    )


# The Library check-up ---------------------------------------------------------------------------


def test_the_title_of_the_check_up_is_whole(qtbot: Any, show: Show) -> None:
    view = checkup._Page(qtbot)
    show(view.page)
    title = max(view.page.findChildren(QLabel), key=lambda label: label.fontMetrics().height())
    assert title.text() and title.isVisible() and _whole(title)


def test_what_stands_beside_the_words_goes_under_them_before_it_cuts_them(qtbot: Any) -> None:
    pane = QWidget()
    qtbot.addWidget(pane)
    layout = WordsFirstLayout(pane, letters=4)
    layout.setContentsMargins(0, 0, 0, 0)
    title, side = QLabel("A title that does not wrap"), QPushButton("Check again")
    layout.addWidget(title)
    layout.addWidget(side)
    needed = title.minimumSizeHint().width() + layout.spacing() + side.sizeHint().width()
    pane.show()
    for width, beside in ((needed, True), (needed - 1, False)):
        pane.resize(width, 200)
        QApplication.processEvents()
        assert _whole(title)
        assert (side.y() < title.geometry().bottom()) is beside


# Write a cover ----------------------------------------------------------------------------------


def test_every_source_of_a_cover_shows(show: Show, make_covers: Any) -> None:
    page, panel, _service = make_covers()
    show(page)
    found = covers.sources(panel, "Paper Moons")
    show(page)
    assert found.tabs.isVisible() and found.tabs.width() >= found.tabs.sizeHint().width()
    assert _whole(found.picker.search_button) and _whole(found.picker.representative_button)
    card = covers.card(panel, "Paper Moons")
    assert found.tabs.mapTo(card, found.tabs.rect().topLeft()).y() > card.now.geometry().bottom()
    # Another album's sources open: this card needs no more room than before.
    other = covers.card(panel, "Glass Orchard")
    other.choose.click()
    show(page)
    assert not found.isVisible() and card._beside


def test_every_cover_source_fits_or_opens_from_more(
    qtbot: Any, show: Show, make_covers: Any
) -> None:
    page, panel, _service = make_covers()
    show(page, 1080)
    found = covers.sources(panel, "Paper Moons")
    tabs, more = found.tabs, found.chooser.more
    for width in (1080, 800, 1080):
        show(page, width)
        for index in range(tabs.count()):
            if tabs.isTabVisible(index):
                tabs.setCurrentIndex(index)
            else:
                assert more.isVisible() and _whole(more)
                actions = [a for a in more.menu().actions() if a.isVisible()]
                action = next(a for a in actions if tabs.tabText(index).startswith(a.text()))
                action.trigger()
            covers.settle(qtbot, found)
            show(page, width)
            assert tabs.currentIndex() == index and tabs.isTabVisible(index)
            assert tabs.isVisible() and tabs.width() >= tabs.sizeHint().width()
            assert tabs.rect().contains(tabs.tabRect(index))


def test_the_buttons_of_the_cover_search_wrap(show: Show, make_covers: Any) -> None:
    page, panel, _service = make_covers()
    show(page)
    picker = covers.sources(panel, "Paper Moons").picker
    show(page)
    first, second = picker.search_button, picker.representative_button
    room = picker._search_row
    width = first.sizeHint().width() + room.spacing() + second.sizeHint().width()
    assert room.heightForWidth(width) < room.heightForWidth(width - 1)
    assert room.minimumSize().width() < width - 1


# Genres -----------------------------------------------------------------------------------------


def test_the_pane_under_the_genres_is_as_high_as_its_buttons(
    qtbot: Any,
    show: Show,
    confirmed: Any,  # noqa: F811
) -> None:
    page = genres.checked(qtbot, genres.Service())
    show(page)
    genres.opened(qtbot, page, next(iter(page.cards.cards)))
    show(page)
    pane = page.findChild(QWidget, "genrePane")
    order = pane.order
    assert order.isVisible() and pane.rect().contains(order.geometry())
    assert order.height() >= order.layout().minimumHeightForWidth(order.width())
    for button in order.findChildren(QPushButton):
        if button.isVisibleTo(order):
            assert button.height() >= button.minimumSizeHint().height()


# Artist names -----------------------------------------------------------------------------------


@pytest.fixture
def artists(qtbot: Any) -> Any:
    names.invalidate_artist_name_model_cache()
    page, specs = names._checked(qtbot, names._Service(names._ALL))
    return SimpleNamespace(page=page, specs=specs, qtbot=qtbot)


def _notes(table: QTableWidget) -> list[tuple[int, int, CellNote]]:
    return [
        (row, column, note)
        for row in range(table.rowCount())
        for column in range(table.columnCount())
        if (item := table.item(row, column)) is not None
        and isinstance(note := item.data(CHANGE_ROLE), CellNote)
    ]


def test_the_badges_of_the_artist_names_are_whole(show: Show, artists: Any) -> None:
    show(artists.page)
    table = artists.page.table
    notes = _notes(table)
    assert notes
    for _row, column, note in notes:
        assert table.columnWidth(column) >= badge_width(table.font(), note.badge())
    assert table.horizontalScrollBar().maximum() == 0

    apply(artists.qtbot, artists.page, [names._JUNO["identity_id"], names._MARA["identity_id"]])
    show(artists.page)
    left = [(row, column, note) for row, column, note in _notes(table) if note.kind == "left_out"]
    assert left
    for row, column, note in left:
        # The reason has a line of its own, and the cell says all of it on hover.
        assert table.rowHeight(row) >= 2 * QFontMetrics(table.font()).height() + 10
        tip = table.item(row, column).toolTip()
        assert note.badge() in tip and note.why in tip


def test_a_renamed_file_is_named_in_the_persons_language(show: Show) -> None:
    del show
    moved = {"path": "M:/Music/a/0.mp3", "target_path": "M:/Music/b/0.mp3"}
    renamed = {"path": "M:/Music/a/0.mp3", "target_path": "M:/Music/a/1.mp3"}
    rows = [*change_rows([renamed, moved]), *change_rows([renamed], keeps_paths=True)]
    assert not {row.field for row in rows} & {"File name", "Location", "Renamed to fit"}
    assert len({row.field for row in rows}) == 3
    # The summary of a large batch still counts them as names.
    assert {row_kind(row) for row in rows} == {"names"}


# The question before Apply ------------------------------------------------------------------------


def test_a_wrapped_value_in_the_question_keeps_its_last_word(qtbot: Any, show: Show) -> None:
    values = [f"mara quill {'n' * count} morceaux" for count in range(1, 24)]
    rows = tuple(ChangeRow("0.mp3", "Artiste dans Plex", value, "Mara Quill") for value in values)
    page = QWidget()
    show(page)
    spec = WriteConfirmationSpec(title="t", summary="s", rows=rows, steps=(), confirm_label="go")
    dialog = StructuredWriteDialog(spec, page)
    dialog.resize(800, 800)
    dialog.show()
    qtbot.wait(100)
    table = dialog.findChild(QTableWidget, "writeConfirmationTable")
    assert table is not None and table.rowCount() == len(values)
    lines = set()
    for row, value in enumerate(values):
        index = table.model().index(row, 2)
        option = QStyleOptionViewItem()
        option.initFrom(table)
        option.widget = table
        option.rect = table.visualRect(index)
        option.features |= QStyleOptionViewItem.ViewItemFeature.WrapText
        style = table.style()
        box = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, option, table)
        margin = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, option, table) + 1
        metrics = QFontMetrics(QFont(table.item(row, 2).font()).resolve(table.font()))
        room = QRect(0, 0, box.width() - 2 * margin, 10_000)
        needed = metrics.boundingRect(room, int(Qt.TextFlag.TextWordWrap), value).height()
        count = round(needed / metrics.lineSpacing())
        assert box.height() >= count * metrics.height(), (value, table.rowHeight(row))
        lines.add(count)
    assert {1, 2} <= lines  # values on one line, and values that wrap
    dialog.reject()


# Folder images ------------------------------------------------------------------------------------


def test_the_card_of_a_folder_says_its_whole_names_on_hover(make_folders: Any) -> None:
    page, _service = make_folders(folders.library())
    model = folders.drawer(page).sheet.model
    # Names that the folder's path doesn't hold, as in "Various" or after a rename.
    artist, album = "The Extremely Long Name of an Orchestra", "Its Complete Early Recordings"
    review = model.row(0).payload
    review = replace(
        review, facts={**review.facts, "albums": [{"album_artist": artist, "album": album}]}
    )
    assert (review.title, review.album_artist) == (album, artist)
    assert artist not in str(review.folder) and album not in str(review.folder)
    model.set_rows([review_row(review)])
    tip = model.index(0, 0).data(Qt.ItemDataRole.ToolTipRole)
    assert artist in tip and album in tip and str(review.folder) in tip
