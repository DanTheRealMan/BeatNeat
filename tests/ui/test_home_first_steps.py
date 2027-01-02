"""Home and Library use the same facts, including when a trend read arrives late.

0.9.11: the library figures start right under the title row. Only a new library has a next step,
in Running and next, which then leads Home."""

from datetime import UTC, datetime
from time import perf_counter

import pytest
from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QApplication, QScrollArea, QWidget

from beatneat.application.home_overview import HomeOverview
from beatneat.application.library_analytics import HealthShare, HomeHealth
from beatneat.config import HOME_SECTION_LABELS
from beatneat.db.home_overview_repository import LibraryStatusCounts
from beatneat.ui.appearance import appearance_stylesheet
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.home_workspace import HomeWorkspace, RunningJob, first_step_for
from beatneat.ui.pipeline_ribbon import PipelineCounts

NORMAL = PipelineCounts(4291, 115, 9, 148, 23, 2, identified=3868, fingerprint_ready=4176)
EMPTY = PipelineCounts(0, 0, 0, 0, 0, 0)
FOLDER = PipelineCounts(0, 0, 0, 0, 0, 1)
SCANNED = PipelineCounts(161, 161, 0, 0, 0, 1, identified=0, fingerprint_ready=0, preparing=161)


@pytest.mark.parametrize("size", [161, 300_000])
def test_late_snapshot_cannot_replace_current_pipeline_counts(qtbot, size):
    home = HomeWorkspace()
    qtbot.addWidget(home)
    then = HomeHealth(
        datetime.now(UTC),
        size,
        (
            HealthShare("identified", "Identified", 0, size),
            HealthShare("fingerprinted", "Fingerprinted", 2, size),
        ),
        (),
        (),
    )
    for total, ready, found, approved, applied in (
        (size, 0, 0, 0, 0),
        (size, size - 10, 0, 0, 0),
        (size, size - 10, size - 83, 1, 0),
        (size, size - 10, size - 83, 0, 1),
        (size, size - 10, size - 83, 1, 0),
        (size - 1, size - 11, size - 84, 0, 0),
    ):
        start = perf_counter()
        home.set_pipeline_counts(
            PipelineCounts(
                total,
                total - ready,
                ready - found,
                0,
                approved,
                1,
                applied=applied,
                fingerprint_ready=ready,
                identified=found,
            )
        )
        now = datetime.now(UTC)
        home.set_library_status(HomeOverview(LibraryStatusCounts(size, 2, 1, now), (), now))
        home._figures.set_health(then)
        assert home._figures._cards["library"].figure.text() == f"{total:,}"
        assert f"{total:,} tracks" in home.status_label.text()
        home.health_panel.set_health(then)
        table = home.health_panel.table
        rows = {table.item(i, 0).text(): table.item(i, 1).text() for i in range(table.rowCount())}
        assert f"({ready:,} of {total:,})" in rows["Fingerprinted"]
        assert f"({found:,} of {total:,})" in rows["Identified"]
        for name, n in (("fingerprinted", ready), ("identified", found)):
            card = home._figures._cards[name]
            assert card.bar.value() == round(n * 1000 / total)
            assert card.figure.text() == f"{n:,}"
            assert card.detail.text().startswith(f"of {total:,} · {total - n:,} left")
        assert perf_counter() - start < 2


def _shown(qtbot, width=1240, height=820, size="medium"):
    register_bundled_fonts()
    home = HomeWorkspace()
    qtbot.addWidget(home)
    home.setStyleSheet(appearance_stylesheet("light", size))
    home.resize(width, height)
    home.show()
    qtbot.waitUntil(lambda: home.decisions_panel is not None)
    return home


def _box(widget, origin):
    return QRect(widget.mapTo(origin, QPoint(0, 0)), widget.size())


def _overview(tracks):
    now = datetime.now(UTC)
    return HomeOverview(LibraryStatusCounts(tracks, 2, 1, now if tracks else None), (), now)


@pytest.mark.parametrize("size", ["medium", "large"])
@pytest.mark.parametrize("width", [560, 866, 1300, 1660])
def test_the_figures_start_right_under_the_title_row(qtbot, width, size):
    home = _shown(qtbot, width, size=size)
    content = home.findChild(QWidget, "homeContent")
    figures = home.findChild(QWidget, "homeLibraryFigures")
    quality = home.findChild(QWidget, "homeHealthPanel")
    for counts, tracks in (
        (NORMAL, 4291),
        (PipelineCounts(18, 0, 0, 0, 3, 1, identified=18), 18),  # approvals waiting
        (PipelineCounts(18, 0, 0, 0, 0, 1, applied=5, identified=18), 18),
        (PipelineCounts(18, 2, 3, 0, 0, 1, identified=13), 18),  # a few new songs
        (PipelineCounts(18, 0, 0, 0, 0, 1, identified=18), 18),  # nothing waiting
    ):
        home.set_library_status(_overview(tracks))
        home.set_pipeline_counts(counts)
        for jobs in ([], [RunningJob("Scanning", "5 of 161", key="scan")]):
            home.set_running_jobs(jobs)

            def gaps():
                top = _box(figures, content).top()
                under = home._header.geometry()
                return top - under.bottom() - 1, under.top()

            qtbot.waitUntil(lambda: 0 <= gaps()[0] <= 12 and gaps()[1] <= 12)
            assert home.findChild(QWidget, "homeNextStepCard") is None
            assert home.running_panel.step_card.isHidden()
    qtbot.waitUntil(lambda: _box(quality, content).top() - _box(figures, content).bottom() <= 13)


def test_the_figure_cards_share_their_lines(qtbot):
    home = _shown(qtbot, 1300)
    home.set_library_status(_overview(4291))
    home.set_pipeline_counts(NORMAL)
    home._figures.set_health(None)
    cards = home._figures._cards
    qtbot.waitUntil(lambda: all(card.isVisible() for card in cards.values()))
    for part in ("name", "figure"):
        qtbot.waitUntil(
            lambda part=part: len({getattr(card, part).y() for card in cards.values()}) == 1
        )
    # The two figures without a bar keep its line free, so the notes under them line up too.
    notes = {key: cards[key].detail.y() for key in ("library", "identified", "fingerprinted")}
    assert len(set(notes.values())) == 1, notes
    assert cards["library"].bar.isHidden() and not cards["identified"].bar.isHidden()


# The size Home has in a 1080 x 700 and a 1520 x 940 window.
@pytest.mark.parametrize("size", ["medium", "large"])
@pytest.mark.parametrize(("width", "height"), [(866, 592), (1300, 832)])
def test_a_new_library_sees_where_to_begin_without_scrolling(qtbot, width, height, size):
    home = _shown(qtbot, width, height, size)
    panel = home.running_panel
    figures = home.findChild(QWidget, "homeLibraryFigures")
    view = home.findChild(QScrollArea, "homeScrollArea").viewport()
    asked = []
    home.next_step_requested.connect(asked.append)
    assert panel.step_card.isHidden()  # nothing is suggested before the facts are read
    for counts, ready, tracks, action in (
        (EMPTY, True, 0, "add_folder"),
        (FOLDER, True, 0, "scan"),
        (SCANNED, False, 161, "setup_lookup"),
        (SCANNED, True, 161, "process"),
    ):
        home.set_lookup_ready(ready)
        home.set_library_status(_overview(tracks))
        home.set_pipeline_counts(counts)
        qtbot.waitUntil(lambda: panel.step_card.isVisible())
        qtbot.waitUntil(lambda: _box(panel, view).bottom() < _box(figures, view).top())
        qtbot.waitUntil(lambda: view.rect().contains(_box(panel.step_button, view)))
        for words in (panel.step_title, panel.step_detail):
            qtbot.waitUntil(
                lambda words=words: words.height() >= words.heightForWidth(words.width()) > 0
            )
            assert "…" not in words.text()
        assert panel.step_button.property("kind") == "primary"
        assert panel.step_button.accessibleName() == f"Next step: {panel.step_button.text()}"
        panel.step_button.click()
        assert asked.pop() == home.first_step.action == action
    # The first Tab after the title row reaches it.
    assert home.tour_button.nextInFocusChain() is panel.step_button

    # The songs were looked up: the cards are in their usual order, without a next step.
    home.set_pipeline_counts(NORMAL)
    assert home.first_step is None and panel.step_card.isHidden()
    qtbot.waitUntil(lambda: _box(figures, view).bottom() < _box(panel, view).top())


def test_a_first_step_shows_even_when_running_and_next_was_left_out(qtbot):
    home = _shown(qtbot)
    sections = tuple(key for key in HOME_SECTION_LABELS if key != "jobs")
    home.set_sections(sections)
    assert home.running_panel.isHidden()
    home.set_pipeline_counts(EMPTY)
    assert home.running_panel.isVisible() and home.running_panel.step_card.isVisible()
    home.set_pipeline_counts(NORMAL)
    assert home.running_panel.isHidden()


@pytest.mark.parametrize("counts", [EMPTY, FOLDER, SCANNED])
def test_a_new_folder_in_a_library_in_use_is_no_first_step(qtbot, counts):
    """The counts are those of the folders chosen in Library; the figures stay on top."""

    home = _shown(qtbot)
    content = home.findChild(QWidget, "homeContent")
    figures = home.findChild(QWidget, "homeLibraryFigures")
    now = datetime.now(UTC)
    status = LibraryStatusCounts(4291, 2, 1, now, identified=True)
    home.set_library_status(HomeOverview(status, (), now))

    home.set_pipeline_counts(counts)
    QApplication.processEvents()

    assert home.first_step is None and home.running_panel.step_card.isHidden()
    assert _box(figures, content).top() < _box(home.running_panel, content).top()


def test_home_keeps_one_action_while_busy_and_prioritises_review(qtbot):
    home = HomeWorkspace()
    qtbot.addWidget(home)
    panel = home.running_panel
    home.set_pipeline_counts(PipelineCounts(161, 10, 73, 69, 0, 1))
    assert home.first_step is None  # Your decisions has Start review
    assert panel.step_card.isHidden()
    home.set_running_jobs([RunningJob("Scanning", "5 of 161", key="scan")])
    assert "5 of 161" in panel.card("other:scan").step_label.full_text()
    home.set_running_jobs([RunningJob("Processing", key="library_processing")])
    home.set_processing_detail("Deep Research · 0:35 for this step")
    assert "0:35 for this step" in panel.card("other:library_processing").step_label.full_text()
    home.set_running_jobs([])
    assert home.first_step is None
    assert first_step_for(PipelineCounts(161, 0, 0, 0, 0, 1, attention=4)) is None


def test_the_first_scan_and_lookup_keep_their_progress_in_view(qtbot):
    home = _shown(qtbot, 866, 592)
    panel = home.running_panel
    figures = home.findChild(QWidget, "homeLibraryFigures")
    content = home.findChild(QWidget, "homeContent")

    def leads():
        return _box(panel, content).top() < _box(figures, content).top()

    home.set_pipeline_counts(FOLDER)
    qtbot.waitUntil(leads)
    assert home.first_step.action == "scan"
    home.set_running_jobs([RunningJob("Scanning", "5 of 161", key="scan")])
    assert home.first_step is None and panel.step_card.isHidden()  # the job itself is shown
    home.set_pipeline_counts(SCANNED)
    assert home.first_step is None
    home.set_running_jobs([])
    assert home.first_step.action == "process" and not panel.step_card.isHidden()
    home.set_running_jobs([RunningJob("Processing", key="library_processing")])
    # The first songs are found while the rest are still looked up: the progress stays put.
    home.set_pipeline_counts(NORMAL)
    QApplication.processEvents()
    assert leads()
    home.set_running_jobs([])
    qtbot.waitUntil(lambda: not leads())
    # A later scan of a library in use moves nothing.
    home.set_running_jobs([RunningJob("Scanning", "5 of 161", key="scan")])
    QApplication.processEvents()
    assert not leads()
