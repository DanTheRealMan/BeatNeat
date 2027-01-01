"""Enter in a field with suggestions never puts another name in place of the typed one."""

from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QModelIndex, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QLineEdit,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy import insert
from tests.ui.test_v08xl_library_refresh import _seed

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel as Track
from beatneat.ui.local_choices import Choice, SearchCombo, Suggestions

K = Qt.Key
# The shorter name has fewer songs. Each is a real trap: the longer one holds the typed text.
SONGS = (
    *(("Wrenfield Union", "Lanterns Ahead", "Harbour Lights", "Pop Rock"),) * 4,
    *(("Wrenfield", "Lanterns", "Harbour", "Pop"),) * 2,
    *(("WRENFIELD", "Lanterns", "Harbour", "pop"),) * 1,
    *(("Élan Vert", "Été", "Où", "Électro Pop"),) * 3,
    *(("Elan", "Ete", "Ou", "Electro"),) * 1,
    *(("Ночной Поезд", "Огни Города", "Мост", "Рок Опера"),) * 3,
    *(("Ночной", "Огни", "Мост Ночью", "Рок"),) * 1,
    *(
        (f"Mirelle {n:03}", f"Mirelle {n:03}", f"Mirelle {n:03}", f"Mirelle {n:03}")
        for n in range(100)
        for _ in (1, 2)
    ),
    ("Mirelle", "Mirelle", "Mirelle", "Mirelle"),
)


@pytest.fixture
def library(tmp_path: Path) -> Any:
    factory = create_session_factory(create_database(tmp_path / "index.sqlite3"))
    _seed(factory, tmp_path / "Music")
    with factory.begin() as session:
        columns = Track.__table__.c
        row = dict(session.execute(columns.id.table.select().limit(1)).mappings().one())
        row.pop("id")
        session.execute(Track.__table__.delete())
        session.execute(
            insert(Track.__table__),
            [
                {
                    **row,
                    "path": f"C:/Music/{number:03}.flac",
                    "normalized_path": f"c:/music/{number:03}.flac",
                    "filename": f"{number:03}.flac",
                    "artist": artist,
                    "album_artist": artist,
                    "composer": artist,
                    "album": album,
                    "title": title,
                    "genre": genre,
                    "genres": None,
                }
                for number, (artist, album, title, genre) in enumerate(SONGS)
            ],
        )
    return factory


@pytest.fixture
def host(qtbot: Any, library: Any) -> Any:
    """A dialog with a default button, so that it shows where Enter goes."""

    dialog = QDialog()
    qtbot.addWidget(dialog)
    dialog._session_factory = library  # type: ignore[attr-defined]
    dialog.enters = []  # type: ignore[attr-defined]
    QVBoxLayout(dialog)
    button = QPushButton("Save", dialog)
    button.setDefault(True)
    button.clicked.connect(lambda: dialog.enters.append("save"))  # type: ignore[attr-defined]
    dialog.layout().addWidget(button)
    return dialog


def field(host: Any) -> QLineEdit:
    edit = QLineEdit(host)
    host.layout().addWidget(edit)
    return edit


def begin(qtbot: Any, edit: QWidget) -> None:
    window = edit.window()
    window.show()
    window.activateWindow()
    edit.setFocus()
    qtbot.waitUntil(edit.hasFocus)


def press(edit: QWidget, *keys: Any) -> None:
    """A key as the window gets it, so an open list takes it first."""

    for key in keys:
        QTest.keyClick(edit.window().windowHandle(), key)


def type_text(edit: QWidget, text: str) -> None:
    for char in text:
        if char.isascii():
            QTest.keyClick(edit, char)
            continue
        # QTest types only ASCII; it ends the process at a Cyrillic letter.
        for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            event = QKeyEvent(kind, 0, Qt.KeyboardModifier.NoModifier, char)
            QApplication.sendEvent(edit, event)


def local_list(edit: QLineEdit) -> QListWidget:
    popup = edit.findChild(QListWidget, "localChoices")
    assert popup is not None
    return popup


def write(qtbot: Any, edit: QLineEdit, text: str) -> QListWidget:
    begin(qtbot, edit)
    edit.selectAll()
    type_text(edit, text)
    popup = local_list(edit)
    qtbot.waitUntil(popup.isVisible)
    return popup


def names(popup: Any) -> list[str]:
    return [popup.item(row).text() for row in range(popup.count())]


# ---- the tag editor, Review and the Library -----------------------------------------------------
@pytest.mark.parametrize("name", ["artist", "album_artist", "composer", "album", "genre"])
def test_a_tag_keeps_the_typed_name(qtbot: Any, host: Any, name: str) -> None:
    from beatneat.ui.local_suggestions import tag_pickers

    edits = {key: field(host) for key in ("artist", "album_artist", "composer", "album", "genre")}
    tag_pickers(edits)
    edit = edits[name]
    typed = {"album": "Lanterns", "genre": "Pop"}.get(name, "Wrenfield")
    unknown = {"album": "Lant", "genre": "Po"}.get(name, "Wren")
    for text in (typed, unknown, typed.lower(), typed.upper()):
        host.enters.clear()
        popup = write(qtbot, edit, text)
        assert popup.currentRow() == -1
        press(edit, K.Key_Return)
        assert edit.text() == text
        assert not popup.isVisible() and host.enters == ["save"]
        qtbot.wait(120)
        assert not popup.isVisible()


@pytest.mark.parametrize(
    ("typed", "first"),
    [
        ("Wrenfield", ["Wrenfield (2)", "WRENFIELD (1)", "Wrenfield Union (4)"]),
        ("WRENFIELD", ["WRENFIELD (1)", "Wrenfield (2)", "Wrenfield Union (4)"]),
        ("wrenfield", ["Wrenfield (2)", "WRENFIELD (1)", "Wrenfield Union (4)"]),
        ("elan", ["Elan (1)", "Élan Vert (3)"]),
        ("Élan", ["Elan (1)", "Élan Vert (3)"]),
        ("ночной", ["Ночной (1)", "Ночной Поезд (3)"]),
        ("Mirelle", ["Mirelle (1)", "Mirelle 000 (2)", "Mirelle 001 (2)"]),
    ],
)
def test_the_typed_name_comes_first_and_an_arrow_takes_it(
    qtbot: Any, host: Any, typed: str, first: list[str]
) -> None:
    from beatneat.ui.local_suggestions import tag_pickers

    edit = field(host)
    tag_pickers({"artist": edit})
    popup = write(qtbot, edit, typed)
    assert names(popup)[: len(first)] == first and popup.count() <= 10
    press(edit, K.Key_Down, K.Key_Down, K.Key_Return)
    assert edit.text() == first[1].rpartition(" (")[0] and not host.enters
    press(edit, K.Key_Return)
    assert host.enters == ["save"]


def test_only_the_part_at_the_cursor_changes(qtbot: Any, host: Any) -> None:
    from beatneat.ui.local_suggestions import tag_pickers

    edit = field(host)
    tag_pickers({"artist": edit})
    popup = local_list(edit)
    begin(qtbot, edit)
    edit.setText("First; ; Last")
    edit.setCursorPosition(len("First; "))
    type_text(edit, "Wrenfield")
    qtbot.waitUntil(popup.isVisible)
    press(edit, K.Key_Return)
    assert edit.text() == "First; Wrenfield; Last"
    type_text(edit, " ")
    qtbot.waitUntil(popup.isVisible)
    press(edit, K.Key_Down, K.Key_Down, K.Key_Down, K.Key_Return)
    assert edit.text() == "First; Wrenfield Union; Last"


def test_undo_brings_the_typed_text_back(qtbot: Any, host: Any) -> None:
    from beatneat.ui.local_suggestions import tag_pickers

    edit = field(host)
    tag_pickers({"artist": edit})
    write(qtbot, edit, "Wrenf")
    press(edit, K.Key_Down, K.Key_Return)
    assert edit.text() == "Wrenfield Union"
    edit.undo()
    assert edit.text() == "Wrenf"


@pytest.mark.parametrize("mode", ["search", "genre", "path"])
def test_a_search_keeps_the_typed_words(qtbot: Any, host: Any, mode: str) -> None:
    from beatneat.ui.local_suggestions import inventory_picker

    edit = field(host)
    inventory_picker(edit, mode)
    typed = "Pop" if mode == "genre" else "Wrenfield"
    popup = write(qtbot, edit, typed)
    assert popup.currentRow() == -1
    press(edit, K.Key_Enter)
    assert edit.text() == typed and host.enters == ["save"]


def test_the_search_puts_the_exact_names_of_every_kind_first(qtbot: Any, host: Any) -> None:
    from beatneat.ui.local_suggestions import inventory_picker

    edit = field(host)
    inventory_picker(edit, "search")
    assert "· Mirelle (1)" in names(write(qtbot, edit, "mirelle"))[2]
    shown = names(write(qtbot, edit, "wrenfield"))
    assert "· Wrenfield (3)" in shown[0] and "· Wrenfield Union (4)" in shown[1]


def test_review_search_keeps_the_typed_words(qtbot: Any, host: Any) -> None:
    from beatneat.ui.local_suggestions import review_picker
    from beatneat.ui.review_queue_index import review_cells
    from beatneat.ui.review_queue_model import ReviewQueueModel

    edit = field(host)
    host._review_items = [
        SimpleNamespace(
            current_artist=artist,
            proposed_artist=artist,
            current_title=title,
            proposed_title=title,
            current_album=album,
            proposed_album=album,
            path=f"Songs/{number}.flac",
        )
        for number, (artist, album, title, _genre) in enumerate(SONGS[:7])
    ]
    model = ReviewQueueModel(host)
    rows = list(range(7))
    model.reset_rows(rows, [review_cells(("a", "b", "c", "d"), None) for _ in rows])
    review_picker(edit, model)
    popup = write(qtbot, edit, "Wrenfield")
    assert "· Wrenfield (3)" in names(popup)[0]
    press(edit, K.Key_Return)
    assert edit.text() == "Wrenfield" and host.enters == ["save"]


# ---- a list that is late ------------------------------------------------------------------------
def test_enter_before_the_list_keeps_the_text_and_the_list_away(qtbot: Any, host: Any) -> None:
    release, started = Event(), Event()

    def late(_stop: Event) -> list[Choice]:
        started.set()
        release.wait(5)
        return [Choice("Wrenfield Union (4)", "Wrenfield Union")]

    edit = field(host)
    picker = Suggestions(edit, lambda _query: late, delay=30)
    begin(qtbot, edit)
    type_text(edit, "Wrenfield")
    press(edit, K.Key_Return)  # The timer still runs.
    qtbot.wait(80)
    assert not started.is_set() and host.enters == ["save"]
    type_text(edit, " U")
    qtbot.waitUntil(started.is_set)
    press(edit, K.Key_Return)  # The read still runs.
    release.set()
    qtbot.waitUntil(lambda: not picker.runner.busy)
    qtbot.wait(50)
    assert edit.text() == "Wrenfield U" and not picker.popup.isVisible()
    assert host.enters == ["save", "save"]


def test_a_late_index_of_names_does_not_open_after_enter(qtbot: Any, host: Any) -> None:
    from beatneat.ui.local_lookups import LibraryIndex
    from beatneat.ui.local_lookups import Suggestions as Names

    edit = field(host)
    picker = Names(edit, "artist", multiple=True)
    index = LibraryIndex()
    index.counts("artist", {"Wrenfield Union": 4, "Wrenfield": 2})
    begin(qtbot, edit)
    type_text(edit, "Wrenfield")
    press(edit, K.Key_Return)
    picker.use(index)
    qtbot.wait(20)
    assert not picker.popup().isVisible() and edit.text() == "Wrenfield"
    type_text(edit, " ")
    qtbot.waitUntil(picker.popup().isVisible)


# ---- names in the tools -------------------------------------------------------------------------
def tool_field(host: Any, kind: str, counts: dict[str, int], **options: Any) -> Any:
    from beatneat.ui.local_lookups import LibraryIndex
    from beatneat.ui.local_lookups import Suggestions as Names

    edit = field(host)
    picker = Names(edit, kind, **options)
    index = LibraryIndex()
    index.counts(kind, counts)
    picker.use(index)
    return edit, picker


@pytest.mark.parametrize(
    ("kind", "short", "long"),
    [
        ("artist", "Wrenfield", "Wrenfield Union"),
        ("folder", "C:\\Music\\Air", "C:\\Music\\Airfield"),
        ("title", "Мост", "Мост Ночью"),
    ],
)
def test_a_tool_filter_keeps_the_typed_name(
    qtbot: Any, host: Any, kind: str, short: str, long: str
) -> None:
    edit, picker = tool_field(host, kind, {long: 4, short: 2})
    entered: list[str] = []
    edit.returnPressed.connect(lambda: entered.append(edit.text()))
    for text in (short, short[:-1]):
        begin(qtbot, edit)
        edit.selectAll()
        type_text(edit, text)
        qtbot.waitUntil(picker.popup().isVisible)
        qtbot.wait(10)
        assert picker.row() == -1
        press(edit, K.Key_Return)
        assert edit.text() == text and entered.pop() == text and not entered
        assert not picker.popup().isVisible()
    assert host.enters == ["save", "save"]
    assert [hit.value for hit in picker.index_data.matches(kind, short)] == [short, long]


def test_arrows_and_escape_leave_the_typed_text_alone(qtbot: Any, host: Any) -> None:
    edit, picker = tool_field(host, "artist", {"Wrenfield Union": 4, "Wrenfield": 2, "Wren": 1})
    begin(qtbot, edit)
    type_text(edit, "wren")
    qtbot.waitUntil(picker.popup().isVisible)
    for key in (K.Key_Down, K.Key_Down, K.Key_Up, K.Key_PageDown, K.Key_Escape):
        press(edit, key)
        assert edit.text() == "wren"
    assert not picker.popup().isVisible() and not host.enters
    type_text(edit, "f")
    qtbot.waitUntil(picker.popup().isVisible)
    press(edit, K.Key_Down, K.Key_Return)
    assert edit.text() == "Wrenfield Union" and not host.enters


@pytest.mark.parametrize("arrow", [False, True])
def test_tab_moves_on_with_the_typed_text(qtbot: Any, host: Any, arrow: bool) -> None:
    edit, picker = tool_field(host, "artist", {"Wrenfield Union": 4, "Wrenfield": 2})
    after = field(host)
    begin(qtbot, edit)
    type_text(edit, "wrenf")
    qtbot.waitUntil(picker.popup().isVisible)
    press(edit, *([K.Key_Down] if arrow else []), K.Key_Tab)
    assert edit.text() == "wrenf" and after.hasFocus() and not picker.popup().isVisible()


def test_a_click_takes_the_row(qtbot: Any, host: Any) -> None:
    edit, picker = tool_field(host, "artist", {"Wrenfield Union": 4, "Wrenfield": 2}, multiple=True)
    begin(qtbot, edit)
    type_text(edit, "First; wren")
    popup = picker.popup()
    qtbot.waitUntil(popup.isVisible)
    place = popup.visualRect(popup.model().index(1, 0)).center()
    QTest.mousePress(popup.viewport(), Qt.MouseButton.LeftButton, pos=place)
    assert edit.text() == "First; wren"
    QTest.mouseRelease(popup.viewport(), Qt.MouseButton.LeftButton, pos=place)
    assert edit.text() == "First; Wrenfield"


def test_a_tool_field_changes_only_the_part_at_the_cursor(qtbot: Any, host: Any) -> None:
    edit, picker = tool_field(host, "artist", {"Wrenfield Union": 4, "Wrenfield": 2}, multiple=True)
    begin(qtbot, edit)
    edit.setText("First; ; Last")
    edit.setCursorPosition(len("First; "))
    type_text(edit, "wrenfield")
    qtbot.waitUntil(picker.popup().isVisible)
    assert [hit.value for hit in picker.hits] == ["Wrenfield", "Wrenfield Union"]
    press(edit, K.Key_Down, K.Key_Down, K.Key_Return)
    assert edit.text() == "First; Wrenfield Union; Last"
    assert edit.cursorPosition() == len("First; Wrenfield Union")


def test_names_keep_their_order_between_runs() -> None:
    from beatneat.ui.local_lookups import LibraryIndex

    orders = []
    for step in (1, -1):
        index = LibraryIndex()
        songs = [("Air", 1), ("AIR", 1), *((f"Airline {n:03}", 2) for n in range(100)), ("Hair", 9)]
        for name, count in songs[::step]:
            for number in range(count):
                index.add(f"C:/Music/{name}/{number}.flac", name, name, name, 1990)
        index.finish()
        orders.append(
            [
                [(hit.value, hit.count) for hit in index.matches(kind, "Air")]
                for kind in ("artist", "album", "album_artist")
            ]
        )
    assert orders[0] == orders[1]
    for found in orders[0]:
        assert len(found) == 80
        assert found[:3] == [("Air", 1), ("AIR", 1), ("Airline 000", 2)]


def test_a_spelling_with_a_preferred_one_still_leads_there() -> None:
    from beatneat.ui.local_lookups import LibraryIndex

    index = LibraryIndex()
    for name in ("Wrenfield, The", "Wrenfield, The", "Wrenfield, The Late"):
        index.add("C:/Music/a.flac", name, "", "", None)
    index.alias("Wrenfield, The", "The Wrenfield")
    index.finish()
    first = index.matches("artist", "wrenfield, the")[0]
    assert (first.value, first.alias) == ("The Wrenfield", "Wrenfield, The")
    assert index.matches("artist", "the wrenfield")[0].value == "The Wrenfield"


# ---- fields that must name an existing thing ----------------------------------------------------
def fixed_menu(qtbot: Any, *rows: tuple[str, Any]) -> SearchCombo:
    combo = SearchCombo()
    qtbot.addWidget(combo)
    for text, data in rows:
        combo.addItem(text, data)
    combo.show()
    combo.activateWindow()
    combo.setFocus()
    qtbot.waitUntil(combo.hasFocus)
    return combo


@pytest.mark.parametrize(
    ("typed", "chosen"),
    [("year", 3), ("Year", 3), ("ye", 3), ("rig", 2), ("same", None), ("Same", None), ("twin", 7)],
)
def test_a_fixed_menu_takes_the_exact_row(qtbot: Any, typed: str, chosen: int | None) -> None:
    combo = fixed_menu(
        qtbot, ("None", 1), ("Original year", 2), ("Year", 3), ("Yearly", 4), ("Same", 5),
        ("Same", 6), ("twin", 7), ("Twin", 8),
    )  # fmt: skip
    combo.showPopup()
    type_text(combo.filter_edit, typed)
    qtbot.waitUntil(lambda: combo.results.isVisible() and combo.results.count() < 5)
    assert (combo.results.currentRow() == -1) is (chosen is None)
    press(combo, K.Key_Return)
    if chosen is None:
        assert combo.currentData() == 1 and combo.results.isVisible()
        press(combo, K.Key_Down, K.Key_Down, K.Key_Return)
        assert combo.currentData() == 6
    else:
        assert combo.currentData() == chosen


def test_a_playlist_needs_a_choice_between_equal_names(qtbot: Any) -> None:
    from beatneat.ui.playlist_builder_parts import TO_EXISTING, PlaylistDestination

    panel = PlaylistDestination()
    qtbot.addWidget(panel)
    titles = ["Evening Walk", "Evening", "Morning Run", "Morning", "Morning"]
    panel.set_targets(
        [{"rating_key": str(n), "title": t, "leaf_count": 9 - n} for n, t in enumerate(titles)],
        file_available=False,
        default_folder="",
    )
    panel.buttons[TO_EXISTING].click()
    edit = panel.playlist.lineEdit()
    assert edit is not None
    begin(qtbot, panel.playlist)
    popup = panel.playlist.completer().popup()
    for typed, key in (("evening", "1"), ("eve", "0"), ("Morn", "2")):
        edit.selectAll()
        type_text(edit, typed)
        qtbot.waitUntil(lambda: bool(popup.selectionModel().selectedIndexes()))
        assert panel.playlist_key is None
        press(panel, K.Key_Return)
        assert panel.playlist_key == key
    edit.selectAll()
    type_text(edit, "Morning")
    qtbot.wait(20)
    press(panel, K.Key_Return)
    assert popup.isVisible() and panel.playlist_key is None
    press(panel, K.Key_Down, K.Key_Down, K.Key_Return)
    assert panel.playlist_key == "4"


def test_an_artist_of_the_server_is_the_typed_one(qtbot: Any, host: Any) -> None:
    from beatneat.ui.plex_details import ArtistChoice
    from beatneat.ui.tool_suggestions import Suggestion

    edit = field(host)
    picker = ArtistChoice(edit)
    names_by_key = [("1", "Wrenfield Union"), ("2", "Wrenfield"), ("3", "Élan"), ("4", "Élan")]
    picker.items = tuple(Suggestion(k, n, f"{n} · {k}", _fold(n)) for k, n in names_by_key)
    begin(qtbot, edit)
    type_text(edit, "First; ; Last")
    edit.setCursorPosition(len("First; "))
    type_text(edit, "wrenfield")
    press(edit, K.Key_Return)
    assert edit.text() == "First; Wrenfield; Last"
    assert picker.chosen[1].key == "2" and not host.enters
    edit.clear()
    type_text(edit, "elan")
    press(edit, K.Key_Return)
    assert edit.text() == "elan" and not picker.chosen and picker.popup.isVisible()
    press(edit, K.Key_Down, K.Key_Down, K.Key_Return)
    assert picker.chosen[0].key == "4" and edit.text() == "Élan"


def _fold(text: str) -> str:
    from beatneat.ui.local_choices import folded

    return folded(text)


def test_an_album_to_measure_is_the_typed_one(qtbot: Any, host: Any) -> None:
    from beatneat.ui.local_lookups import LibraryIndex
    from beatneat.ui.measuring_parts import MeasureScope

    index = LibraryIndex()
    for path, artist, album in (
        ("a/1", "Elan", "Lanterns Ahead"), ("a/2", "Elan", "Lanterns Ahead"),
        ("b/1", "Elan", "Lanterns"), ("c/1", "Elan", "Harbour"), ("d/1", "Wren", "Harbour"),
    ):  # fmt: skip
        index.add(path, artist, album, artist, 1990)
    index.finish()
    scope = MeasureScope()
    host.layout().addWidget(scope)
    scope.choose("album")
    begin(qtbot, scope.album)
    scope.install_index(index)
    type_text(scope.album, "lanterns")
    press(scope, K.Key_Return)
    assert scope.scope() == {"paths": ["b/1"]} and scope.album.text() == "Lanterns"
    scope.album_artist.clear()
    scope.album.selectAll()
    type_text(scope.album, "Harbour")
    press(scope, K.Key_Return)
    assert scope.scope() == {"album": "Harbour"} and not host.enters


# ---- the other fields ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "position", "typed", "keys", "result", "saved"),
    [
        ("", 0, "{album", [], "{album}", False),
        ("", 0, "{alb", [], "{album_artist}", False),
        ("", 0, "{alb", [K.Key_Down], "{album}", False),
        ("}", 0, "{album", [], "{album}", True),
        ("}", 0, "{album", [K.Key_Down, K.Key_Down], "{album_artist}", False),
        ("", 0, "{title} - {artist}", [], "{title} - {artist}", True),
    ],
)
def test_a_name_pattern(
    qtbot: Any, host: Any, text: str, position: int, typed: str, keys: Any, result: str, saved: bool
) -> None:
    from beatneat.ui.path_naming_settings import naming_suggestions

    edit = field(host)
    naming_suggestions(edit)
    begin(qtbot, edit)
    edit.setText(text)
    edit.setCursorPosition(position)
    type_text(edit, typed)
    qtbot.wait(30)
    press(edit, *keys, K.Key_Return)
    assert edit.text() == result and host.enters == (["save"] if saved else [])


def test_a_recovery_folder_is_the_typed_one(qtbot: Any, tmp_path: Path) -> None:
    from beatneat.ui.full_auto_setup import recovery_input

    for name in ("Songs", "Kept copies", "Kept"):
        (tmp_path / name).mkdir()
    page = QWidget()
    qtbot.addWidget(page)
    edit = recovery_input(page, [tmp_path / "Songs"], [tmp_path / "Kept copies", tmp_path / "Kept"])
    popup = write(qtbot, edit, str(tmp_path / "Kept"))
    assert names(popup) == [str(tmp_path / "Kept"), str(tmp_path / "Kept copies")]
    press(edit, K.Key_Return)
    assert edit.text() == str(tmp_path / "Kept")


def test_a_genre_in_the_network_is_the_typed_one(qtbot: Any) -> None:
    from tests.ui.test_genre_relations_views import _panel

    panel = _panel(qtbot, "network")
    plan = panel.network.network_plan()
    assert plan is not None
    labels = sorted((node.label for node in plan.nodes), key=len)
    pairs = [(a, b) for a in labels for b in labels if a != b and a.lower() in b.lower()]
    label = pairs[0][0] if pairs else labels[0]
    begin(qtbot, panel.find_edit)
    type_text(panel.find_edit, label.lower())
    qtbot.waitUntil(local_list(panel.find_edit).isVisible)
    assert local_list(panel.find_edit).currentRow() == 0
    press(panel.find_edit, K.Key_Return)
    assert panel.network.selected_key().split("|")[-1] == label


def test_a_column_search_takes_the_exact_column(qtbot: Any) -> None:
    from PySide6.QtWidgets import QMenu

    from beatneat.ui.local_choices import ColumnSearch

    menu = QMenu()
    qtbot.addWidget(menu)
    search = ColumnSearch(menu)
    toggled: list[str] = []
    for title in ("Original year", "Year", "Yearly plays"):
        action = menu.addAction(title)
        action.setCheckable(True)
        action.toggled.connect(lambda _on, title=title: toggled.append(title))
    menu.popup(menu.pos())
    qtbot.waitUntil(search.hasFocus)
    QTest.keyClick(search, K.Key_Return)
    assert not toggled and menu.isVisible()
    type_text(search, "year")
    active = menu.activeAction()
    assert active is not None and active.text() == "Year" and search.hasFocus()
    QTest.keyClick(search, K.Key_Return)
    assert toggled == ["Year"] and not menu.isVisible()


def test_an_accepted_row_is_told_once(qtbot: Any, host: Any) -> None:
    edit, picker = tool_field(host, "artist", {"Wrenfield Union": 4, "Wrenfield": 2})
    told: list[int] = []
    picker.activated[QModelIndex].connect(lambda index: told.append(index.row()))
    begin(qtbot, edit)
    type_text(edit, "wren")
    qtbot.waitUntil(picker.popup().isVisible)
    press(edit, K.Key_Down, K.Key_Return)
    assert edit.text() == "Wrenfield Union" and len(told) <= 1


# ---- the search behind the lists ----------------------------------------------------------------
def test_the_quick_search_finds_what_a_plain_one_does() -> None:
    from itertools import product

    from beatneat.ui.local_choices import Names, best_rows, folded, rank

    words = ["".join(letters) for size in (1, 2, 3) for letters in product("aÁb ", repeat=size)]
    rows = [(folded(word), word, number) for number, word in enumerate(words)]
    names = Names(rows)
    for typed in ("", "a", "á", "Á", "ab", "b a", "ba", "bb", "abab", "x"):
        plain = [(rank(typed, (row[1],)), row) for row in rows if folded(typed) in row[0]]
        plain.sort(key=lambda entry: entry[0])
        for limit in (1, 5, len(rows)):
            assert best_rows(names, typed, limit, lambda row: row[1]) == plain[:limit]
    assert best_rows(Names([]), "", 5, str) == best_rows(Names([]), "a", 5, str) == []


@pytest.mark.performance
def test_a_key_press_among_300000_titles_does_not_hold_the_window_up() -> None:
    from time import perf_counter

    from beatneat.ui.local_lookups import LibraryIndex

    index = LibraryIndex()
    songs = 300_000
    index.counts(
        "title", {f"Song of the river {n * 7919 % songs:06}": 1 + n % 5 for n in range(songs)}
    )
    for typed in ("s", "song", "river", "0", "song of the river 299999", "nothing like it"):
        waits = []
        for _round in range(5):
            began = perf_counter()
            found = index.matches("title", typed)
            waits.append(perf_counter() - began)
        assert min(waits) < 0.05, (typed, waits)
        assert len(found) == {"nothing like it": 0, "song of the river 299999": 1}.get(typed, 80)
