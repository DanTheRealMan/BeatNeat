"""0.8.4 part D: the guided tour.

Every stop names its target by objectName (``ui/tour_steps.py``); this test fails when a target
is missing from the main window. The tour reveals each target, rings it, anchors a popover with
"Step n of N", Back, Next (Finish on the last) and Skip tour, skips a missing or hidden target,
remembers where it stopped, offers to resume and stores "Don't show again".
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QMainWindow, QPushButton, QWidget
from tests.ui.lazy_pages import build_everything

from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.ui_state_repository import TourProgressRepository, TourProgressState
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.toast import CompletionMessage
from beatneat.ui.tour import (
    DatabaseTourProgressStore,
    GuidedTour,
    MemoryTourProgressStore,
    TourResumeOffer,
    TourStepPopover,
)
from beatneat.ui.tour_steps import SAMPLE_MESSAGE_TITLE, TOUR_STEP_KEYS, TOUR_STEPS, TourStep

# The stops in order: 0.8.4's (part D's seven and the three that Home and the completion
# messages added), with 0.8.5's Review stops (Approve, the apply bar and the confirmation) in
# place of review-decide's old text and amber-writes.
EXPECTED_STOPS = (
    ("navigation", "navigationRail"),
    ("home", "homeWorkspace"),
    # 0.8.59: Your decisions.
    ("home-next-step", "homeDecisions"),
    # 0.8.10: the refreshed Library (folders, counts, selection bar) and Duplicates.
    ("library-basics", "libraryFolderButton"),
    ("library-counts", "libraryPipelineCounts"),
    ("library-selection", "librarySelectionBar"),
    # The Albums view: the Tracks | Albums switch, the filters with their badges.
    ("library-albums", "libraryViewSwitch"),
    ("albums-filters", "albumsCoverFilter"),
    ("review-decide", "approveProposalButton"),
    # 0.8.25 (part W): the proposal's Why area.
    ("review-why", "reviewWhyPanel"),
    # 0.8.59: Review's filters rail and bulk bar (option D).
    ("review-filters", "reviewFiltersRail"),
    ("review-bulk", "reviewBulkBar"),
    ("review-apply-bar", "reviewApplyBar"),
    ("review-confirmation", "reviewConfirmationSample"),
    ("duplicates-compare", "duplicatesCompareAgainButton"),
    ("duplicates-remove", "duplicatesRemoveButton"),
    ("completion-messages", "toastHost"),
    # 0.8.9: Tools (the list, the steps) and Activity (an example row with Undo, the filters),
    # in the rail's order.
    ("tools-list", "toolsCheckupHeader"),
    ("tools-steps", "toolRunSteps"),
    ("activity-undo", "activityRowSample"),
    ("activity-filters", "activityFilters"),
    # 0.8.6: Analytics, in the rail's order.
    ("analytics", "analyticsTabBar"),
    ("settings", "settingsSearchEdit"),
    # 0.8.11: the group index, the changes from the profile, the save bar.
    ("settings-groups", "settingsGroupIndex"),
    ("settings-profile", "settingsStartingProfileComboBox"),
    ("settings-save-bar", "settingsSaveBar"),
    ("help", "helpButton"),
    # The Assistant side panel's button.
    ("assistant", "assistantButton"),
)
# A stop whose target is a whole workspace page: the step sits inside it.
_PAGE_TARGETS = frozenset({"homeWorkspace"})


def _owner_of(window: MainWindow, name: str) -> object:
    """The window, or the controller of the main window split, that has the method ``name``."""

    return next(
        holder for holder in (window, *window.window_controllers()) if hasattr(holder, name)
    )


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


@pytest.fixture
def window(qtbot: Any, session_factory: SessionFactory) -> MainWindow:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.resize(1440, 900)
    window.show()
    qtbot.waitExposed(window)
    return window


def _rect_in(widget: QWidget, window: QWidget) -> QRect:
    return QRect(widget.mapTo(window, QPoint(0, 0)), widget.size())


def test_every_tour_stop_targets_a_widget_of_the_main_window(
    qtbot: Any, window: MainWindow
) -> None:
    """A stop whose objectName disappears from the window fails here."""

    # 0.8.x: the pages built on first open hold stops too (the tour builds them first).
    build_everything(window)
    qtbot.waitUntil(lambda: window.home_workspace.decisions_panel is not None)
    assert len(TOUR_STEP_KEYS) == len(TOUR_STEPS)
    for step in TOUR_STEPS:
        target = window.findChild(QWidget, step.target)
        assert target is not None, f"{step.key}: no widget named {step.target}"
        assert target.window() is window, step.target
        assert step.title.strip() and step.body.strip(), step.key
        sentences = [part for part in step.body.split(". ") if part.strip()]
        assert 1 <= len(sentences) <= 2, step.key
    assert tuple((step.key, step.target) for step in TOUR_STEPS) == EXPECTED_STOPS
    # No internal rule codes and no unfinished words in a stop.
    for step in TOUR_STEPS:
        assert "(" not in step.title and "(" not in step.body, step.key
    # Only the completion-messages stop shows the example message; Review's apply bar and
    # confirmation stops show their own examples.
    assert [step.key for step in TOUR_STEPS if step.sample_message] == ["completion-messages"]
    assert {step.key: step.sample for step in TOUR_STEPS if step.sample} == {
        "review-apply-bar": "review-apply-bar",
        "review-confirmation": "write-confirmation",
        # 0.8.59: Review's bulk bar with an example selection.
        "review-bulk": "review-bulk-bar",
        # 0.8.9: Activity's example row and a tool's five steps before its audit.
        "activity-undo": "activity-row",
        "tools-steps": "tool-run",
        "settings-save-bar": "settings-save-bar",
    }


def test_back_next_and_finish_walk_every_stop(qtbot: Any, window: MainWindow) -> None:
    tour = window.guidance.tour

    assert tour.start()

    popover = window.findChild(TourStepPopover, "tourStep")
    assert popover is not None and popover.isVisible()
    total = tour.total
    assert total == len(TOUR_STEPS)
    count = popover.findChild(QLabel, "tourStepCount")
    back = popover.findChild(QPushButton, "tourBackButton")
    next_button = popover.findChild(QPushButton, "tourNextButton")
    skip = popover.findChild(QPushButton, "tourSkipButton")
    assert count is not None and back is not None and next_button is not None
    assert skip is not None and skip.text() == "Skip tour"
    assert count.text() == f"Step 1 of {total}"
    assert not back.isEnabled() and next_button.text() == "Next"
    assert next_button.property("kind") == "primary"
    assert back.property("kind") == "quiet" and skip.property("kind") == "quiet"

    next_button.click()

    assert tour.current_step is not None and tour.current_step.key == "home"
    assert window.workspace_stack.currentWidget() is window.home_workspace
    assert count.text() == f"Step 2 of {total}" and back.isEnabled()
    back.click()
    assert tour.current_step is not None and tour.current_step.key == "navigation"

    seen: list[str] = []
    for _position in range(total):
        QApplication.processEvents()
        step = tour.current_step
        assert step is not None, "Skipped stops: " + ", ".join(
            item.key for item in TOUR_STEPS if item.key not in seen
        )
        seen.append(step.key)
        target = window.findChild(QWidget, step.target)
        if (target is None or not target.isVisible()) and step.fallback:
            target = window.findChild(QWidget, step.fallback)
        assert target is not None and target.isVisible(), step.key
        ring = tour.ring
        # The target is ringed and the step sits beside it, never over it.
        assert ring.isVisible()
        assert ring.geometry().contains(_rect_in(target, window).center())
        if step.target not in _PAGE_TARGETS:
            # A target that grows once it is laid out is followed at the next turn of the loop.
            qtbot.waitUntil(
                lambda there=target: not popover.geometry().intersects(_rect_in(there, window))
            )
        assert window.rect().contains(popover.geometry()), step.key
        if step.key in {"activity-undo", "activity-filters"}:
            assert window.workspace_stack.currentWidget() is window.activity_workspace
        if step.key in {"tools-list", "tools-steps"}:
            assert window.workspace_stack.currentWidget() is window.tools_workspace
        # Activity's example row shows only while its stop is active.
        assert window.activity_workspace.sample_row.isVisible() == (step.key == "activity-undo")
        if step.key in {"home", "home-next-step"}:
            assert window.workspace_stack.currentWidget() is window.home_workspace
        if step.key == "settings-save-bar":
            assert target.objectName() == "settingsSaveBarSample"
            assert not window.settings_workspace.pending_changes
            assert all(not button.isEnabled() for button in target.findChildren(QPushButton))
        if step.key.startswith("review-"):
            assert window.workspace_stack.currentWidget() is window.review_workspace
        # Review's examples show only while their stop is active.
        assert window.review_workspace.apply_bar.sample == (step.key == "review-apply-bar")
        assert window.review_page.review_bulk_bar.sample == (step.key == "review-bulk")
        assert window.review_page.review_bulk_bar.isVisible() == (step.key == "review-bulk")
        assert window.review_page.review_confirmation_sample.isVisible() == (
            step.key == "review-confirmation"
        )
        # The example message shows only while its stop is active.
        assert (window.toast_host.sample is not None) == step.sample_message, step.key
        if tour.position + 1 == total:
            assert next_button.text() == "Finish"
        next_button.click()

    assert seen == [step.key for step in TOUR_STEPS]
    assert not tour.running and popover.isHidden() and tour.ring.isHidden()
    assert tour.progress() == TourProgressState(status="finished")


def test_the_rest_of_the_window_stays_usable(qtbot: Any, window: MainWindow) -> None:
    tour = window.guidance.tour
    tour.start()

    ring = tour.ring
    assert ring.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    assert ring.focusPolicy() == Qt.FocusPolicy.NoFocus
    # Nothing is modal and nothing dims the window: the popover and the ring are plain children.
    assert QApplication.activeModalWidget() is None
    assert tour.popover.parentWidget() is window and ring.parentWidget() is window
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    assert window.workspace_stack.currentWidget() is window.settings_workspace
    assert tour.running


def test_skip_remembers_the_stop_and_help_offers_to_resume(
    qtbot: Any, window: MainWindow, session_factory: SessionFactory
) -> None:
    tour = window.guidance.tour
    tour.start()
    # 0.8.10: Library has three stops now (folders, counts, selection bar); the Albums view
    # two more (the switch, the filters).
    for _stop in range(8):
        tour.next()
    assert tour.current_step is not None and tour.current_step.key == "review-decide"

    tour.popover.findChild(QPushButton, "tourSkipButton").click()

    assert not tour.running
    stored = TourProgressState(status="stopped", step="review-decide")
    assert tour.progress() == stored
    with session_factory() as session:
        assert TourProgressRepository(session).load() == stored

    # Help > Take the tour again offers to resume there.
    window.top_bar.help_button.click()
    qtbot.waitUntil(lambda: window.help_panel.findChild(QPushButton, "helpTourLink") is not None)
    window.help_panel.findChild(QPushButton, "helpTourLink").click()

    offer = window.findChild(TourResumeOffer, "tourResumeOffer")
    assert offer is not None and offer.isVisible()
    assert not tour.running and window.help_panel.isHidden()
    assert "step 9 of" in offer.body.text() and "Approve what you agree with" in offer.body.text()

    offer.findChild(QPushButton, "tourResumeButton").click()

    assert offer.isHidden()
    assert tour.current_step is not None and tour.current_step.key == "review-decide"
    assert tour.popover.count.text() == f"Step 9 of {tour.total}"

    # Start over from the offer.
    tour.skip()
    tour.request()
    offer.findChild(QPushButton, "tourStartOverButton").click()
    assert tour.current_step is not None and tour.current_step.key == "navigation"


def test_escape_skips_the_tour(qtbot: Any, window: MainWindow) -> None:
    tour = window.guidance.tour
    tour.start()
    tour.next()

    qtbot.keyClick(tour.popover.next_button, Qt.Key.Key_Escape)

    assert not tour.running
    assert tour.progress() == TourProgressState(status="stopped", step="home")


def test_dont_show_again_stops_the_offer_at_start_but_not_from_help(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    with session_factory() as session:
        TourProgressRepository(session).save(
            TourProgressState(status="stopped", step="review-apply-bar")
        )
        session.commit()
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.show()
    tour = window.guidance.tour

    window.start_guidance(first_install=False)
    qtbot.waitUntil(lambda: tour.offer_visible)

    offer = tour.offer
    # 0.8.59: the filters rail and the bulk bar come before the apply bar.
    assert offer.body.text().startswith("You stopped at step 13 of")
    dont_show = offer.findChild(QCheckBox, "tourDontShowAgainCheckBox")
    assert dont_show is not None and not dont_show.isChecked()
    dont_show.setChecked(True)
    offer.findChild(QPushButton, "tourNotNowButton").click()

    assert offer.isHidden() and not tour.running
    assert tour.progress() == TourProgressState(
        status="stopped", step="review-apply-bar", dont_show_again=True
    )
    # The next start offers nothing ...
    assert not tour.offer_resume_at_start()
    second = MainWindow(session_factory)
    qtbot.addWidget(second)
    assert not second.guidance.tour.offer_resume_at_start()
    # ... and Help still offers to resume.
    tour.request()
    assert tour.offer_visible
    assert offer.findChild(QCheckBox, "tourDontShowAgainCheckBox").isChecked()


def test_a_finished_or_new_tour_offers_nothing_at_start(
    qtbot: Any, window: MainWindow, session_factory: SessionFactory
) -> None:
    tour = window.guidance.tour

    assert not tour.offer_resume_at_start()
    with session_factory() as session:
        TourProgressRepository(session).save(TourProgressState(status="finished"))
        session.commit()
    assert not tour.offer_resume_at_start()
    # A finished tour starts again from Help at its first stop, without an offer.
    tour.request()
    assert not tour.offer_visible
    assert tour.current_step is not None and tour.current_step.key == "navigation"


def test_a_missing_or_hidden_target_is_skipped_gracefully(qtbot: Any) -> None:
    host = QMainWindow()
    qtbot.addWidget(host)
    central = QWidget()
    host.setCentralWidget(central)
    first = QPushButton("First", central)
    first.setObjectName("firstTarget")
    first.setGeometry(20, 20, 120, 32)
    hidden = QPushButton("Hidden", central)
    hidden.setObjectName("hiddenTarget")
    hidden.setGeometry(20, 80, 120, 32)
    last = QPushButton("Last", central)
    last.setObjectName("lastTarget")
    last.setGeometry(20, 140, 120, 32)
    host.resize(900, 600)
    host.show()
    qtbot.waitExposed(host)
    steps = (
        TourStep("one", "firstTarget", "One", "The first."),
        TourStep("gone", "noSuchWidget", "Gone", "Never shown."),
        TourStep("hidden", "hiddenTarget", "Hidden", "Hidden when reached."),
        TourStep("two", "lastTarget", "Two", "The last."),
    )
    store = MemoryTourProgressStore()
    tour = GuidedTour(host, steps, store=store, reveal=lambda _widget: None)

    assert tour.start()

    # The missing target is left out of the count.
    assert tour.total == 3
    assert tour.popover.count.text() == "Step 1 of 3"
    hidden.hide()
    tour.next()
    assert tour.current_step is not None and tour.current_step.key == "two"
    assert tour.popover.count.text() == "Step 3 of 3"
    assert tour.popover.next_button.text() == "Finish"
    tour.back()
    assert tour.current_step is not None and tour.current_step.key == "one"
    # A target deleted while the tour runs is skipped too.
    last.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    tour.next()
    assert not tour.running
    assert store.state.status == "finished"

    # No stop at all: the tour does not start.
    empty = GuidedTour(
        host,
        (TourStep("none", "noSuchWidget", "None", "Never."),),
        store=MemoryTourProgressStore(),
        reveal=lambda _widget: None,
    )
    assert not empty.start() and not empty.running


def test_progress_survives_a_read_only_window(qtbot: Any, tmp_path: Path) -> None:
    """A refused write keeps the progress for the session (interface state, no error)."""

    from beatneat.db.writer_lease import WriterLeaseUnavailableError

    class _RefusingSession:
        def __enter__(self) -> _RefusingSession:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def scalar(self, *_args: object) -> None:
            return None

        def add(self, _model: object) -> None:
            return None

        def commit(self) -> None:
            raise WriterLeaseUnavailableError("another process writes")

    store = DatabaseTourProgressStore(lambda: _RefusingSession())  # type: ignore[arg-type,return-value]
    state = TourProgressState(status="stopped", step="settings")

    store.save(state)

    assert store.load() == state


def test_starting_again_while_it_runs_restarts_it(qtbot: Any) -> None:
    host = QMainWindow()
    qtbot.addWidget(host)
    central = QWidget()
    host.setCentralWidget(central)
    for index, name in enumerate(("aTarget", "bTarget")):
        button = QPushButton(name, central)
        button.setObjectName(name)
        button.setGeometry(20, 20 + 60 * index, 120, 32)
    host.resize(800, 500)
    host.show()
    qtbot.waitExposed(host)
    ended: list[str] = []
    tour = GuidedTour(
        host,
        (TourStep("a", "aTarget", "A", "First."), TourStep("b", "bTarget", "B", "Second.")),
        store=MemoryTourProgressStore(),
        reveal=lambda _widget: None,
    )
    tour.ended.connect(ended.append)
    tour.start()
    tour.next()

    assert tour.start()

    assert ended == ["stopped"]
    assert tour.current_step is not None and tour.current_step.key == "a"
    assert len(host.findChildren(TourStepPopover)) == 1


def test_the_completion_messages_stop_shows_an_inert_example_message(
    qtbot: Any, window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """toastHost is hidden while no message shows: the stop shows an example whose View and
    Undo are disabled and connected to nothing, and removes it when the stop ends or the tour
    closes. It never writes, undoes or reads a journal."""

    calls: list[str] = []
    for name in (
        "undo_last_file_changes",
        "undo_last_bulk_file_changes",
        "undo_last_artwork_change",
        "undo_last_filename_change",
        "undo_last_duplicate_recovery",
        "reload_all_history",
        "reload_file_transaction_history",
    ):
        monkeypatch.setattr(
            _owner_of(window, name), name, lambda *_args, _name=name: calls.append(_name)
        )
    host = window.toast_host
    tour = window.guidance.tour
    assert host.isHidden() and host.sample is None

    keys = [step.key for step in TOUR_STEPS]
    assert tour.start(keys[keys.index("completion-messages") - 1])
    tour.next()

    assert tour.current_step is not None and tour.current_step.key == "completion-messages"
    sample = host.sample
    assert sample is not None and sample.isVisible() and host.isVisible()
    assert sample.sample and host.toasts == ()
    assert sample.title_label.text() == SAMPLE_MESSAGE_TITLE
    assert sample.title_label.text().startswith("Example:")
    view, undo = sample.view_button, sample.undo_button
    assert view is not None and undo is not None
    assert view.text() == "View" and undo.text() == "Undo…"
    assert not view.isEnabled() and not undo.isEnabled()
    assert not sample.dismiss_button.isEnabled()
    assert sample.message.view is None and sample.message.undo is None
    # The ring is on the message corner and the step sits beside it.
    assert tour.ring.geometry().contains(_rect_in(host, window).center())
    assert not tour.popover.geometry().intersects(_rect_in(host, window))
    # Inert even if forced: nothing is connected to the buttons, and no clock runs.
    for button in (view, undo, sample.dismiss_button):
        button.setEnabled(True)
        button.click()
    QApplication.processEvents()
    assert calls == []
    assert host.sample is sample and sample.paused and tour.running

    # The next stop removes it.
    tour.next()
    assert tour.current_step is not None and tour.current_step.key == "tools-list"
    assert tour.current_step.target == "toolsCheckupHeader"
    assert host.sample is None
    qtbot.waitUntil(host.isHidden)
    # Back shows a fresh one; closing the tour removes it.
    tour.back()
    assert host.sample is not None
    tour.skip()
    assert not tour.running and host.sample is None and host.isHidden()
    tour.start("completion-messages")
    assert host.sample is not None
    tour.finish()
    assert host.sample is None
    # (The Activity stop reads the journal when it opens that workspace; the examples never
    # undid anything.)
    assert [call for call in calls if "undo" in call] == []


def test_a_real_message_during_the_example_keeps_its_own_clock(
    qtbot: Any, window: MainWindow
) -> None:
    host = window.toast_host
    tour = window.guidance.tour
    assert tour.start("completion-messages")
    assert host.sample is not None

    real = host.show_message(CompletionMessage("Wrote 1 track.", "song.mp3 · verified backup kept"))

    assert host.toasts == (real,) and host.sample is not None
    assert not real.paused or real.remaining_ms > 0
    # The example's close button is inert even when forced: it removes nothing, least of all
    # the real message.
    sample = host.sample
    assert not sample.dismiss_button.isEnabled()
    sample.dismiss_button.setEnabled(True)
    sample.dismiss_button.click()
    QApplication.processEvents()
    assert host.sample is sample and host.toasts == (real,) and real.isVisible()
    tour.skip()
    assert host.sample is None
    # The real message stays until its own clock or the user dismisses it.
    assert host.toasts == (real,) and host.isVisible()
    real.dismiss()
    qtbot.waitUntil(host.isHidden)


def test_the_review_stops_show_inert_examples_of_the_apply_bar_and_the_confirmation(
    qtbot: Any, window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.5: an empty library has no approved change and no confirmation open, so the apply
    bar's stop shows an example count and the confirmation's stop an example confirmation.
    Their buttons are disabled and connected to nothing; both go when the stop ends."""

    calls: list[str] = []
    for name in ("apply_approved_from_bar", "start_bulk_apply", "apply_selected_file_changes"):
        monkeypatch.setattr(
            _owner_of(window, name), name, lambda *_args, _name=name, **_kw: calls.append(_name)
        )
    bar = window.review_workspace.apply_bar
    sample = window.review_page.review_confirmation_sample
    tour = window.guidance.tour
    assert bar.isHidden() and not bar.sample and sample.isHidden()

    assert tour.start("review-apply-bar")
    assert window.workspace_stack.currentWidget() is window.review_workspace
    assert bar.isVisible() and bar.sample
    assert bar.summary_label.text().startswith("Example:")
    assert not bar.apply_button.isEnabled()
    bar.apply_button.click()

    tour.next()
    assert tour.current_step is not None and tour.current_step.key == "review-confirmation"
    assert not bar.sample and bar.isHidden()
    assert sample.isVisible()
    panel = sample.findChild(QWidget, "writeConfirmationPanel")
    assert panel is not None
    title = panel.findChild(QLabel, "writeConfirmationTitle")
    assert title is not None and title.text().startswith("Example:")
    confirm = panel.findChild(QPushButton, "confirmWriteButton")
    cancel = panel.findChild(QPushButton, "cancelWriteButton")
    assert confirm is not None and not confirm.isEnabled()
    assert cancel is not None and not cancel.isEnabled()
    assert confirm.property("kind") == "write"
    confirm.click()

    tour.skip()
    assert sample.isHidden() and not bar.sample
    assert calls == []
