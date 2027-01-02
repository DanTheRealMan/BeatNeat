"""Exercise the landing card in its own small window, without a library or a server."""

from dataclasses import replace
from time import perf_counter

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLineEdit, QScrollArea, QVBoxLayout, QWidget
from tests.ui.test_v0913_tool_findings import DONE, saved
from tests.ui.test_v099c_library_checkup import _Job

from beatneat.application.library_checkup import CHECKUP_TOOLS, WHOLE_CHECKUP_TOOLS
from beatneat.db.ui_state_repository import ToolsView
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.tools_checkup import LibraryCheckup
from beatneat.ui.tools_findings_card import ToolsFindingsCard

KEY = Qt.Key
NINE = {
    "integrity": saved(3),
    "backup_compare": saved(2),
    "folder_art": saved(12),
    "artist_names": saved(8),
    "genres": saved(31),
    "look_alikes": saved(6),
    "content_mismatch": saved(2),
    "plex_artists": saved(5),
    "release_ids": saved(40),
}


class Window(QWidget):
    def __init__(self, qtbot, *, width=1080, theme="light", **options):
        super().__init__()
        qtbot.addWidget(self)
        register_bundled_fonts()
        self.setStyleSheet(stylesheet_for_theme(theme))
        self.setFixedWidth(width)
        self.opened = []
        self.job = _Job(self)
        self.page = LibraryCheckup(lambda: None, self.opened.append, job=self.job, later=True)
        self.page.setParent(self)
        self.page.hide()
        column = QVBoxLayout(self)
        column.setContentsMargins(228, 12, 24, 12)
        self.search = QLineEdit()
        column.addWidget(self.search)
        self.card = ToolsFindingsCard(
            self.page,
            show_checks=lambda: self.opened.append("checks"),
            open_duplicates=lambda: self.opened.append("duplicates"),
            search=self.search,
            **options,
        )
        column.addWidget(self.card)
        column.addStretch()
        self.show()
        self.activateWindow()
        self.refresh({})

    def refresh(self, states, *, plex=True):
        self.page.show_results(states, plex_enabled=plex, overview=DONE)
        self.adjustSize()
        QApplication.processEvents()

    def visible(self):
        return [key for key, row in self.card.rows.items() if row.isVisible()]


@pytest.mark.parametrize("count", [0, 1, 5, 6, 9])
def test_count_toggle_expansion_and_every_visible_destination(qtbot, count):
    window = Window(qtbot)
    page, card = window.page, window.card
    window.refresh(dict(list(NINE.items())[:count]))
    width = card.toggle.width()
    assert not window.visible() and card.toggle.text() == f"Show findings {count}"
    assert not card.findChildren(QScrollArea)
    card.toggle.click()
    assert card.toggle.text() == f"Hide findings {count}"
    assert card.toggle.width() == width
    assert len(window.visible()) == (4 if count > 5 else count)
    assert card.more.isVisible() == (count > 5)
    if count > 5:
        assert card.more.text() == f"Show all {count} findings"
        card.more.click()
    assert len(window.visible()) == page.findings.summary().findings == len(card.badges) == count
    for row in card.rows.values():
        row.action.click()
    assert window.opened == [line.lead.key for line in page.findings.lines]
    if count == 9:
        assert "Activity" in card.rows["release_ids"].source.text()
    if count > 5:
        card.more.click()
        assert len(window.visible()) == 4
    card.toggle.click()
    assert not window.visible() and card.toggle.width() == width


def test_all_destinations_and_delayed_counts_share_the_badges_and_home(qtbot):
    window = Window(qtbot)
    card = window.card
    card.toggle.click()
    for key in CHECKUP_TOOLS:
        window.refresh({key: saved(unread=1)})
        (row,) = card.rows.values()
        assert "0 " not in row.title.text()
        row.action.click()
        assert window.opened[-1] == key
    window.refresh({"look_alikes": saved(4), "plex_artists": saved(2)}, plex=False)
    width = card.toggle.width()
    window.page.set_duplicates(6)
    window.page.set_approvals(2)
    assert len(card.badges) == window.page.findings.summary().findings == 2
    assert card.toggle.text() == "Hide findings 2" and width == card.toggle.width()
    assert "4" in card.rows["duplicates"].note.text()
    for key in ("duplicates", "rolled_back_approvals"):
        card.rows[key].action.click()
        assert window.opened[-1] == key
    window.page.set_approvals(0)
    window.page.set_duplicates(0)
    assert len(card.badges) == 1


def test_no_false_success_after_a_failure_or_unknown_coverage(qtbot):
    window = Window(qtbot)
    card = window.card
    card.toggle.click()
    assert card.empty.isVisible() and "Nothing needs you" not in card.empty.text()
    assert "Integrity" in card.empty.text()
    complete = {key: saved() for key in WHOLE_CHECKUP_TOOLS}
    window.refresh(complete)
    assert "Nothing needs you" in card.empty.text()
    window.page.read_failed()
    assert "Nothing needs you" not in card.empty.text()
    window.refresh(complete | {"genres": saved(never=10)})
    assert "Nothing needs you" not in card.empty.text() and "Genres" in card.empty.text()
    window.refresh(complete | {"genres": saved(unread=10)})
    assert "genres" in window.visible()
    window.job.error = "Could not finish."
    window.job.changed.emit()
    assert window.job.error in card.status.text()


def test_keyboard_escape_order_and_read_only_memory(qtbot):
    saved_views = []
    window = Window(qtbot, save_view=saved_views.append, writable=lambda: False)
    window.refresh(NINE)
    card = window.card
    window.search.setText("cover")
    card.toggle.setFocus()
    qtbot.keyClick(card.toggle, KEY.Key_Space)
    qtbot.keyClick(card.toggle, KEY.Key_Tab)
    assert QApplication.focusWidget() == card.rows["integrity"].action
    qtbot.keyClick(QApplication.focusWidget(), KEY.Key_Return)
    assert window.opened == ["integrity"]
    card.menu.popup(card.mapToGlobal(card.rect().center()))
    qtbot.keyClick(card.menu, KEY.Key_Escape)
    assert window.search.text() and card.view.open and not card.menu.isVisible()
    qtbot.keyClick(QApplication.focusWidget(), KEY.Key_Escape)
    assert not window.search.text() and card.view.open
    qtbot.keyClick(QApplication.focusWidget(), KEY.Key_Escape)
    assert card.toggle.hasFocus() and not card.view.open
    card.set_folded(("audio",))
    card.toggle.click()
    window.refresh({})
    assert card.view == ToolsView(True, ("audio",)) and not saved_views
    other = Window(qtbot, view=card.view, save_view=saved_views.append, writable=lambda: True)
    assert other.card.toggle.isChecked()
    other.card.toggle.click()
    assert saved_views == [ToolsView(False, ("audio",))]


def test_running_holds_order_and_focus_until_the_check_finishes(qtbot):
    window = Window(qtbot)
    card, job = window.card, window.job
    window.refresh({"genres": saved(1), "artist_names": saved(3)})
    card.toggle.click()
    before = card.rows["genres"].action
    before.setFocus()
    job.run = {
        "status": "running",
        "arguments": {},
        "progress": {"done": 3, "total": 8},
        "controls": {"pause": True, "cancel": True},
    }
    job.changed.emit()
    window.refresh({"integrity": saved(1), "genres": saved(15)})
    assert window.visible() == ["artist_names", "genres", "integrity"]
    assert card.rows["genres"].action is before and before.hasFocus()
    assert "15" in card.rows["genres"].title.text()
    assert card.rows["artist_names"].source.text().count("\n") == 1
    assert card.pause.isVisible() and card.cancel.isVisible()
    assert "%" in card.status.text() and "3" in card.status.text()
    job.run = {"status": "completed"}
    job.changed.emit()
    assert window.visible() == ["integrity", "genres"]
    assert not card.pause.isVisible() and not card.cancel.isVisible()


@pytest.mark.parametrize(
    "width,theme,language",
    [
        (1080, "light", "en"),
        (1080, "midnight", "de"),
        (1520, "light", "de"),
        (1520, "midnight", "en"),
    ],
)
def test_the_saved_view_fits_and_takes_under_a_quarter_second(qtbot, width, theme, language):
    with using_catalog(load_catalog(language)):
        window = Window(qtbot, width=width, theme=theme)
        card = window.card
        start = perf_counter()
        window.refresh(NINE)
        card.toggle.click()
        card.more.click()
        window.adjustSize()
        QApplication.processEvents()
        elapsed = perf_counter() - start
        assert elapsed < 0.25
        assert window.page.tracks == 300_000
        assert card.minimumSizeHint().width() <= width - 252
        for row in card.rows.values():
            assert row.action.width() >= row.action.sizeHint().width()
            assert row.action.height() >= 24
            assert row.action.accessibleName()
            assert row.geometry().right() <= card.width()
        assert card.toggle.width() >= card.toggle.sizeHint().width()
        window.refresh({"artist_names": replace(saved(8), audit_stale=True)})
        assert card.rows["artist_names"].source.text()


def test_menu_on_a_lazy_page_keeps_the_existing_confirmation_and_links(qtbot):
    window = Window(qtbot)
    page, job = window.page, window.job
    actions = window.card.menu.actions()
    assert [a.text() for a in actions] == [
        "What changed",
        "Everything",
        "Deep check",
        "See all checks",
    ]
    actions[3].trigger()
    assert window.opened == ["checks"]
    window.refresh({"genres": saved(), "integrity": saved(3)})
    asked = []
    job.start = lambda **kwargs: asked.append(kwargs)
    page.ask_deep_check = lambda _owner: False
    actions[2].trigger()
    assert not asked
    page.ask_deep_check = lambda _owner: True
    actions[2].trigger()
    assert asked == [{"deep": True}]
    actions[0].trigger()
    assert "integrity" in asked[-1]["checks"] and "genres" not in asked[-1]["checks"]
    actions[1].trigger()
    assert job.asked == ["check"]
    page._write_blocker = lambda action, retry: "Read only"
    for action in actions[:3]:
        action.trigger()
    assert len(asked) == 2 and job.asked == ["check"]


def test_shutdown_waits_for_the_view_reader(qtbot, monkeypatch):
    import threading
    from contextlib import nullcontext

    from beatneat.db.ui_state_repository import ToolsViewRepository

    entered = threading.Event()
    release = threading.Event()
    done = threading.Event()

    def load(_repository):
        entered.set()
        release.wait(5)
        done.set()
        return ToolsView(True, ())

    monkeypatch.setattr(ToolsViewRepository, "load", load)
    window = Window(qtbot)
    card = window.card
    card.bind_view(nullcontext)
    assert entered.wait(5)
    timer = threading.Timer(0.1, release.set)
    timer.start()
    try:
        card.shutdown()
        assert done.is_set()
    finally:
        release.set()
        timer.join()
        qtbot.waitUntil(lambda: not card.saving)
    assert not card.view.open


def test_view_survives_a_new_window_and_read_only_never_writes(qtbot, tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from beatneat.db.models import AppSettingModel
    from beatneat.db.ui_state_repository import ToolsViewRepository

    engine = create_engine("sqlite:///" + (tmp_path / "views.db").as_posix())
    AppSettingModel.__table__.create(engine)
    factory = sessionmaker(engine)
    with factory.begin() as session:
        ToolsViewRepository(session).save(ToolsView(True, ("audio",)))
    writable = Window(qtbot, writable=lambda: True)
    card = writable.card
    card.bind_view(factory)
    qtbot.waitUntil(lambda: card.view.open)
    assert card.view.folded == ("audio",)
    card.toggle.click()
    card.set_folded(("covers", "review"))
    qtbot.waitUntil(lambda: not card.saving)
    reader = Window(qtbot)
    reader.card.bind_view(factory)
    qtbot.waitUntil(lambda: reader.card.view.folded == ("covers", "review"))
    assert not reader.card.view.open
    reader.card.toggle.click()
    assert reader.card.view.open and not reader.card.saving
    with factory() as session:
        assert ToolsViewRepository(session).load() == ToolsView(False, ("covers", "review"))
    engine.dispose()


def test_only_known_counts_certify_a_clean_card(qtbot):
    window = Window(qtbot)
    window.page.set_approvals(None)
    window.page.set_duplicates(None)
    window.refresh({key: saved() for key in WHOLE_CHECKUP_TOOLS})
    window.card.toggle.click()
    assert "Nothing needs you" not in window.card.empty.text()
    window.page.set_approvals(0)
    assert "Nothing needs you" not in window.card.empty.text()
    window.page.set_duplicates(0)
    assert "Nothing needs you" in window.card.empty.text()


def test_song_progress_when_supplied_pause_and_cancel_keep_existing_question(qtbot, monkeypatch):
    from beatneat.ui import job_choices

    window = Window(qtbot)
    job, card = window.job, window.card
    calls = []
    monkeypatch.setattr(job, "cancel", lambda: calls.append("cancel"))
    monkeypatch.setattr(job_choices, "confirm_run_cancel", lambda *_a, **_k: False)
    monkeypatch.setattr(type(job.job.progress), "eta_seconds", lambda _self: 360)
    job.job.unit = "songs"
    job.run = {
        "status": "running",
        "arguments": {"deep": True},
        "progress": {
            "done": 84_200,
            "total": 300_000,
            "message": "Comparing covers",
            "tool": "folder_art",
        },
        "controls": {"pause": True, "cancel": True},
    }
    window.refresh({"folder_art": saved(2)})
    card.toggle.click()
    assert card.heading.text() == "Comparing covers"
    assert "84,200 of 300,000 songs" in card.status.text()
    assert "28 %" in card.status.text() and "6 min" in card.status.text()
    assert "Being checked now" in card.rows["folder_art"].source.text()
    assert card.pause.isVisible()
    card.cancel.click()
    assert not calls
    monkeypatch.setattr(job_choices, "confirm_run_cancel", lambda *_a, **_k: True)
    card.cancel.click()
    assert calls == ["cancel"]
