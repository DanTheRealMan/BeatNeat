"""The Why title stays available when its details are folded."""

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from sqlalchemy import event, update
from tests.ui.test_v08xw_review_why_panel import _library, _select

from beatneat.application.evidence_confidence import EvidenceConfidence
from beatneat.config import UserSettings
from beatneat.db.models import IdentificationCandidateModel
from beatneat.db.ui_state_repository import ReviewWhyStateRepository
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.theme import stylesheet_for_theme


def _window(qtbot: Any, factory: Any, **settings: Any) -> MainWindow:
    # 0.8.58: every state, so the approved proposals are listed beside the others.
    settings.setdefault("review_start_state", "all")
    window = MainWindow(factory, user_settings=UserSettings(**settings))
    qtbot.addWidget(window)
    window.resize(1366, 768)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    _select(window, "Afterglow")
    return window


@pytest.mark.parametrize(
    ("mode", "expanded"),
    [(None, False), ("collapsed", False), ("expanded", True), ("last", False)],
)
def test_why_pane_start_modes(qtbot: Any, tmp_path: Path, mode: str | None, expanded: bool) -> None:
    factory = _library(tmp_path)
    settings = {"review_why_pane_start": mode} if mode is not None else {}
    window = _window(qtbot, factory, **settings)
    panel = window.review_page.review_why_panel
    assert panel.is_expanded is expanded
    assert panel.body.isVisible() is expanded
    assert panel.heading_row.isVisible()
    window.close()


def test_title_keyboard_and_persisted_state(qtbot: Any, tmp_path: Path) -> None:
    factory = _library(tmp_path)
    window = _window(qtbot, factory, review_why_pane_start="last")
    workspace = window.review_workspace
    panel = workspace.why_panel
    panel.heading_row.setFocus()
    assert panel.heading_row.accessibleName() == "Show why this proposal"
    qtbot.keyClick(panel.heading_row, Qt.Key.Key_Space)
    assert panel.is_expanded
    assert panel.heading_row.accessibleDescription() == "Hide why this proposal"
    qtbot.keyClick(panel.heading_row, Qt.Key.Key_Return)
    assert not panel.is_expanded
    qtbot.mouseClick(panel.heading_row, Qt.MouseButton.LeftButton)
    assert panel.is_expanded
    window.close()
    with factory() as session:
        assert ReviewWhyStateRepository(session).load().expanded
    again = _window(qtbot, factory, review_why_pane_start="last")
    assert again.review_workspace.why_panel.is_expanded
    again.close()


def test_toggling_why_does_not_query_the_database(qtbot: Any, tmp_path: Path) -> None:
    factory = _library(tmp_path)
    window = _window(qtbot, factory)
    panel = window.review_workspace.why_panel
    statements: list[str] = []

    def remember(_connection: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        statements.append(statement)

    engine = factory.kw["bind"]
    event.listen(engine, "before_cursor_execute", remember)
    try:
        panel.heading_row.click()
        panel.heading_row.click()
        window.review_workspace.flush_split_save()
    finally:
        event.remove(engine, "before_cursor_execute", remember)
    assert not any(statement.lstrip().upper().startswith("SELECT") for statement in statements)
    window.close()


def test_calibrated_figures_use_the_same_threshold_as_the_meters(
    qtbot: Any, tmp_path: Path
) -> None:
    factory = _library(tmp_path)
    confidence = EvidenceConfidence(
        values={"song": 0.98, "album": 0.96, "date": 0.95},
        supports={"song": ("fingerprint", "musicbrainz"), "album": ("musicbrainz",), "date": ()},
        contradicts={"song": (), "album": (), "date": ()},
        model="test",
    )
    with factory.begin() as session:
        session.execute(
            update(IdentificationCandidateModel)
            .where(IdentificationCandidateModel.title == "Afterglow")
            .values(
                evidence_confidence_json=confidence.json(),
                evidence_confidence=confidence.overall,
            )
        )
    window = _window(
        qtbot,
        factory,
        research_confidence_routing="calibrated",
        research_confidence_threshold_percent=91,
    )
    panel = window.review_workspace.why_panel
    assert [figure.text() for figure in panel.compact_figures] == [
        "Match confidence 90%",
        "",
    ]
    assert panel.compact_figures[0].accessibleName().endswith("90%, Needs review")
    panel.heading_row.click()
    assert panel.song_meter.value.text() == "90%"
    assert panel.album_meter.isHidden()
    _select(window, "Pappy Check")
    panel.heading_row.click()
    assert all(not figure.text() for figure in panel.compact_figures)
    window.close()


@pytest.mark.parametrize("theme", ["midnight", "light"])
@pytest.mark.parametrize("size", [(1366, 768), (1920, 1080)])
def test_only_whole_figures_fit_in_the_title(
    qtbot: Any, qapp: QApplication, tmp_path: Path, theme: str, size: tuple[int, int]
) -> None:
    assert register_bundled_fonts().complete
    qapp.setStyleSheet(stylesheet_for_theme(theme))
    factory = _library(tmp_path)
    window = _window(qtbot, factory, theme=theme)
    window.resize(*size)
    workspace = window.review_workspace
    panel = workspace.why_panel
    splitter = workspace.workspace_splitter
    song, album = panel.compact_figures
    assert panel.shown is not None
    meter = panel.shown.overall_confidence
    assert meter is not None
    assert panel.shown.warning
    assert song.text() == f"Match confidence {meter.value}"
    assert song.accessibleName() == f"{meter.label} {meter.value}, {meter.word}"
    assert album.text() == ""
    QApplication.processEvents()
    widths = (720, 350, 245)
    for width, expected in zip(widths, [(True, False), (True, False), (False, False)], strict=True):
        available = splitter.width() - splitter.handleWidth()
        workspace.set_queue_share((available - width) / available)
        QApplication.processEvents()
        assert panel.heading.width() >= panel.heading.sizeHint().width()
        assert (song.isVisible(), album.isVisible()) == expected, (
            splitter.sizes(),
            panel.width(),
            panel.heading_row.width(),
            panel.heading.sizeHint().width(),
            song.sizeHint().width(),
            album.sizeHint().width(),
        )
        for label in panel.compact_figures:
            if label.isVisible():
                assert label.width() >= label.sizeHint().width()
    window.close()
