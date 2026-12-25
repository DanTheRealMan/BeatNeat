"""Help, the guided tour and the first-run setup, wired to the main window (0.8.4).

``GuidanceController`` owns the Help panel (``ui/help_panel``), the tour (``ui/tour``) and the
first-run setup (``ui/first_run``) of one window, so the window only places the panel and passes
the few operations they need:

* F1 (everywhere) and ? (outside text fields) open Help on the focused control's topic, a
  setting's explanation for a Settings control, else the current workspace's topic; Ctrl+F1
  (0.8.58) opens the full guide at the page Help shows, or with Help closed at what F1 would
  show; the top-bar Help button (``TopBar.help_requested``, wired by the window to
  ``toggle_help``) toggles the panel and shows whether it is open; an open panel follows the
  workspace until the user picks a page;
* a Settings info button opens its setting's explanation in the panel;
* the tour reveals each stop's target (its workspace, its tab, its scroll position) before it is
  ringed, and starts from Help, from the end of the first-run setup or from the resume offer; the
  completion-messages stop shows an example message in the window's message corner (View and
  Undo disabled and connected to nothing) for as long as it is active;
* at start: the first-run setup on a first install, else the offer to resume a stopped tour.

0.8.59: Help reads the saved settings (a setting's value now, its starting profile's), tells the
panel what the workspace and the focused control are (the search's chips), hands "Ask the
Assistant" to the window with the topic, and remembers the width the user dragged Help to: read
when Help first shows and written when the edge is let go, both off the GUI thread
(``db/ui_state_repository.HelpPanelStateRepository``; interface state, not a setting).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

import shiboken6
from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTabWidget,
    QWidget,
)
from sqlalchemy.exc import SQLAlchemyError

from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.ui_state_repository import (
    FirstStartRepository,
    HelpPanelState,
    HelpPanelStateRepository,
)
from beatneat.db.writer_lease import WriterLeaseUnavailableError
from beatneat.ui.documentation_business_logic import SettingReference
from beatneat.ui.first_run import (
    FirstRunCallbacks,
    FirstRunDialog,
    FirstRunEnvironment,
    FirstRunPlan,
    FirstRunResult,
    choose_folder_dialog,
    choose_fpcalc_dialog,
    open_url,
)
from beatneat.ui.first_run_assistant import AssistantStepCallbacks
from beatneat.ui.help_panel import HelpPanel, full_guide_target
from beatneat.ui.help_topics import (
    CONTROL_TOPICS,
    FULL_GUIDE_KEY,
    STATE_BADGES_TOPIC_ID,
    TOOL_PAGE_TOPICS,
    WORKSPACE_TOPICS,
    setting_references_by_control,
)
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.setting_info import SettingInfoButton
from beatneat.ui.toast import ToastHost
from beatneat.ui.tour import DatabaseTourProgressStore, GuidedTour, TourProgressStore
from beatneat.ui.tour_steps import (
    SAMPLE_MESSAGE_DETAIL,
    SAMPLE_MESSAGE_TITLE,
    TOUR_STEPS,
    TourStep,
)

HELP_KEYS: tuple[str, ...] = ("F1", "?")


class GuidanceController(QObject):
    """Help panel, tour and first-run setup of one main window."""

    def __init__(
        self,
        window: QMainWindow,
        *,
        workspace_stack: QStackedWidget,
        help_button: QPushButton,
        session_factory: SessionFactory,
        open_workspace_page: Callable[[QWidget], None],
        show_full_guide: Callable[[str], None],
        open_setting: Callable[[str, str], None],
        first_run_environment: Callable[[], FirstRunEnvironment],
        apply_first_run: Callable[[FirstRunPlan], FirstRunResult],
        check_fpcalc: Callable[[str], tuple[bool, str]],
        assistant_step: Callable[[], AssistantStepCallbacks],
        start_scan: Callable[[], None],
        toast_host: ToastHost | None = None,
        steps: Sequence[TourStep] = TOUR_STEPS,
        tour_store: TourProgressStore | None = None,
        prepare_tour: Callable[[], None] | None = None,
        current_settings: Callable[[], UserSettings] | None = None,
        ask_assistant: Callable[[str, QWidget | None], object] | None = None,
        assistant_available: Callable[[], bool] | None = None,
        connect_account: Callable[[FirstRunDialog], str] | None = None,
    ) -> None:
        super().__init__(window)
        self._window = window
        self._stack = workspace_stack
        self._help_button = help_button
        self._open_workspace_page = open_workspace_page
        self._first_run_environment = first_run_environment
        self._apply_first_run = apply_first_run
        self._connect_account = connect_account
        self._check_fpcalc = check_fpcalc
        self._assistant_step = assistant_step
        self._start_scan = start_scan
        self._show_full_guide = show_full_guide
        self._toast_host = toast_host
        # Replaceable (tests): the folder and program pickers, and the browser.
        self.choose_folder: Callable[[QWidget, str], Path | None] = choose_folder_dialog
        self.choose_fpcalc: Callable[[QWidget, str], str | None] = choose_fpcalc_dialog
        self.open_url: Callable[[str], None] = open_url
        self.first_run_dialog: FirstRunDialog | None = None

        self._session_factory = session_factory
        self._ask_assistant = ask_assistant
        self.help_panel = HelpPanel(
            current_settings=current_settings, assistant_available=assistant_available
        )
        self.help_panel.closed.connect(self._sync_help_button)
        self.help_panel.assistant_requested.connect(self.ask_assistant_about)
        # 0.8.59: Help's width, read when Help first shows and written when the edge is let go.
        self._width_read = False
        self._width_load_runner = TaskRunner(self)
        self._width_load_runner.succeeded.connect(self._width_loaded)
        self._width_save_runner = TaskRunner(self)
        self.help_panel.shown.connect(self._load_width)
        self.help_panel.width_changed.connect(self.save_width)
        self.help_panel.tour_requested.connect(self.request_tour)
        self.help_panel.setup_requested.connect(self.show_first_run)
        self.help_panel.full_guide_requested.connect(show_full_guide)
        self.help_panel.setting_requested.connect(open_setting)

        self.tour = GuidedTour(
            window,
            steps,
            store=tour_store or DatabaseTourProgressStore(session_factory),
            reveal=self.reveal,
            stage=self.stage_step,
            prepare=prepare_tour,
        )
        self._shortcuts: list[QShortcut] = []
        # 0.8.5: the examples other stops show (``TourStep.sample``): name -> show, returning
        # what removes it.
        self._samples: dict[str, Callable[[], Callable[[], None] | None]] = {}

    # -- Help's width and the Assistant (0.8.59) -------------------------------------------------

    def _load_width(self) -> None:
        if self._width_read:
            return
        self._width_read = True
        factory = self._session_factory

        def read(_progress: object) -> int | None:
            with factory() as session:
                return HelpPanelStateRepository(session).load().width

        self._width_load_runner.start("help-width", read)

    def _width_loaded(self, _phase: str, width: object) -> None:
        # A width dragged meanwhile wins over the one read.
        if isinstance(width, int) and not self._width_save_runner.busy:
            self.help_panel.set_panel_width(width)

    def save_width(self, width: int) -> None:
        """Remember Help's width on this computer (interface state; a read-only window keeps
        it unsaved)."""

        self._width_read = True
        self._width_load_runner.discard()
        factory = self._session_factory

        def write(_progress: object) -> int:
            with factory.begin() as session:
                HelpPanelStateRepository(session).save(HelpPanelState(width=width))
            return width

        runner = self._width_save_runner

        def start() -> None:
            runner.start("help-width", write)

        runner.replace_when_idle(start)

    def settings_saved(self) -> None:
        """Settings were saved: Help's values now follow (a page showing one that changed is
        built again)."""

        self.help_panel.refresh_values()

    def ask_assistant_about(self, about: str) -> None:
        """Help's "Ask the Assistant": the Assistant opens in Help's place about ``about``;
        Escape there returns to where the user was before Help."""

        if self._ask_assistant is None:
            return
        self._ask_assistant(about, self.help_panel.return_focus_target)
        self._sync_help_button()

    def _set_help_context(self, focus: QWidget | None = None) -> None:
        """The workspace's topic, and what the focused control opens (the search's chips)."""

        references = self._setting_for(focus) if focus is not None else ()
        topic = self._topic_for(focus) if focus is not None else ""
        self.help_panel.set_context(
            self.workspace_topic(), focus_topic=topic, focus_references=references
        )

    # -- Help ---------------------------------------------------------------------------------

    def install_shortcuts(self) -> tuple[QShortcut, ...]:
        """F1 everywhere in the application; ? in this window outside text fields (a text field
        takes the character itself); Ctrl+F1 in this window: the full guide (0.8.58)."""

        if self._shortcuts:
            return tuple(self._shortcuts)
        for key, name, context, slot in (
            ("F1", "F1", Qt.ShortcutContext.ApplicationShortcut, self.open_help_for_focus),
            ("?", "Question", Qt.ShortcutContext.WindowShortcut, self.open_help_for_focus),
            (
                FULL_GUIDE_KEY.text,
                "FullGuide",
                Qt.ShortcutContext.WindowShortcut,
                self.open_full_guide_for_focus,
            ),
        ):
            shortcut = QShortcut(QKeySequence(key), self._window)
            shortcut.setObjectName(f"helpShortcut{name}")
            shortcut.setContext(context)
            shortcut.activated.connect(slot)
            self._shortcuts.append(shortcut)
        return tuple(self._shortcuts)

    def open_full_guide_for_focus(self) -> None:
        """Ctrl+F1: the full guide at the page Help shows; with Help closed, at what F1 would
        open (the focused setting's own entry, the control's or the workspace's topic)."""

        panel = self.help_panel
        if not panel.isHidden():
            panel.open_full_guide()
            return
        page = self._stack.currentWidget()
        if page is not None and page.objectName() == "documentationPage":
            return  # the full guide is open already: it stays where the reader is
        focus = QApplication.focusWidget()
        own_focus = focus if focus is not None and focus.window() is self._window else None
        self._show_full_guide(
            full_guide_target(self._topic_for(own_focus), self._setting_for(own_focus))
        )

    def open_help_for_focus(self) -> None:
        """Open Help on what the user looks at: the focused setting, control or workspace."""

        panel = self.help_panel
        focus = QApplication.focusWidget()
        if focus is not None and (focus is panel or panel.isAncestorOf(focus)):
            panel.open_panel(focus=False)
            self._sync_help_button()
            return
        own_focus = focus if focus is not None and focus.window() is self._window else None
        references = self._setting_for(own_focus)
        if references:
            panel.show_setting(references, contextual=True)
        else:
            panel.show_topic(self._topic_for(own_focus), contextual=True)
        self._set_help_context(own_focus)
        panel.open_panel(return_focus=own_focus)
        self._sync_help_button()

    def toggle_help(self) -> None:
        panel = self.help_panel
        if not panel.isHidden():
            panel.close_panel()
        else:
            panel.show_topic(self.workspace_topic(), contextual=True)
            self._set_help_context()
            panel.open_panel(focus=False)
        self._sync_help_button()

    def show_setting_help(self, references: tuple[SettingReference, ...], control: QWidget) -> None:
        """A setting without an info button (0.8.61): its explanation in Help, as F1 on its
        control opens it (Escape returns to the control)."""

        panel = self.help_panel
        panel.show_setting(references, contextual=True)
        self._set_help_context(control)
        panel.open_panel(return_focus=control)
        self._sync_help_button()

    def show_setting_details(self, button: SettingInfoButton) -> None:
        """A Settings info button: the setting's explanation in Help (Escape returns to it)."""

        self.help_panel.show_setting(button.references, topic=button.topic)
        self.help_panel.set_context(self.workspace_topic(), focus_references=button.references)
        self.help_panel.open_panel(return_focus=button)
        self._sync_help_button()

    def show_topic(self, topic_id: str) -> None:
        """Open Help on one topic (a tool's "More about this tool", 0.8.9)."""

        self.help_panel.show_topic(topic_id)
        self.help_panel.open_panel(focus=False)
        self._sync_help_button()

    def show_state_badges(self) -> None:
        self.help_panel.show_topic(STATE_BADGES_TOPIC_ID)
        self.help_panel.open_panel(focus=False)
        self._sync_help_button()

    def workspace_changed(self, _index: int = -1) -> None:
        if not self.help_panel.isHidden():
            self.help_panel.follow_workspace(self.workspace_topic())

    def workspace_topic(self) -> str:
        page = self._stack.currentWidget()
        return WORKSPACE_TOPICS.get(page.objectName() if page is not None else "", "overview")

    def _topic_for(self, widget: QWidget | None) -> str:
        node = widget
        while node is not None and node is not self._window:
            name = node.objectName()
            if name in CONTROL_TOPICS:
                return CONTROL_TOPICS[name]
            if name in TOOL_PAGE_TOPICS:
                return TOOL_PAGE_TOPICS[name]
            if name == "toolPage" and (topic := getattr(node, "help_topic", "")):
                return str(topic)  # 0.9.9: a redesigned tool page names its own help
            if name in WORKSPACE_TOPICS and node.parentWidget() is self._stack:
                return WORKSPACE_TOPICS[name]
            node = node.parentWidget()
        return self.workspace_topic()

    def _setting_for(self, widget: QWidget | None) -> tuple[SettingReference, ...]:
        if isinstance(widget, SettingInfoButton):
            return widget.references
        settings_page = self._settings_page()
        if widget is None or settings_page is None or not settings_page.isAncestorOf(widget):
            return ()
        by_control = setting_references_by_control()
        node: QWidget | None = widget
        while node is not None and node is not settings_page:
            references = by_control.get(node.objectName())
            if references:
                return references
            node = node.parentWidget()
        return ()

    def _settings_page(self) -> QWidget | None:
        for index in range(self._stack.count()):
            page = self._stack.widget(index)
            if page is not None and page.objectName() == "settingsPage":
                return page
        return None

    def _sync_help_button(self) -> None:
        if shiboken6.isValid(self._help_button):
            self._help_button.setChecked(not self.help_panel.isHidden())

    # -- the tour -----------------------------------------------------------------------------

    def request_tour(self) -> None:
        """Help > Take the tour again: resume a stopped tour (offered) or start it."""

        self.help_panel.close_panel()
        self._sync_help_button()
        self.tour.request()

    def start_tour(self) -> bool:
        self.help_panel.close_panel()
        self._sync_help_button()
        return self.tour.start()

    def register_sample(self, name: str, stage: Callable[[], Callable[[], None] | None]) -> None:
        """A stop's example (0.8.5: Review's apply bar and the write confirmation): ``stage``
        shows it and returns what removes it. An example never writes."""

        self._samples[name] = stage

    def stage_step(self, step: TourStep) -> Callable[[], None] | None:
        """Before a stop: show the example its target needs (the completion message, or a
        registered sample), and return what removes it. The examples' buttons are disabled and
        connected to nothing, so the stop never writes, undoes or reads a journal."""

        if step.sample:
            stage = self._samples.get(step.sample)
            return stage() if stage is not None else None
        host = self._toast_host
        if not step.sample_message or host is None or not shiboken6.isValid(host):
            return None
        host.show_sample(SAMPLE_MESSAGE_TITLE, SAMPLE_MESSAGE_DETAIL)

        def remove() -> None:
            if shiboken6.isValid(host):
                host.remove_sample()

        return remove

    def reveal(self, widget: QWidget) -> None:
        """Make ``widget`` visible: open its workspace, then its tabs, then scroll it in."""

        chain: list[QWidget] = []
        node: QWidget | None = widget
        while node is not None and node is not self._window:
            chain.append(node)
            node = node.parentWidget()
        for node in reversed(chain):
            parent = node.parentWidget()
            if parent is self._stack:
                if self._stack.currentWidget() is not node:
                    self._open_workspace_page(node)
            elif isinstance(parent, QStackedWidget):
                tabs = parent.parentWidget()
                if isinstance(tabs, QTabWidget):
                    tabs.setCurrentWidget(node)
                else:
                    parent.setCurrentWidget(node)
        for node in chain[1:]:
            if isinstance(node, QScrollArea):
                node.ensureWidgetVisible(widget, 24, 48)

    # -- start and the first-run setup --------------------------------------------------------

    def start_at_launch(self, *, first_install: bool) -> None:
        """A first install opens the setup; otherwise a stopped tour may be offered."""

        if first_install:
            QTimer.singleShot(0, self, self.show_first_run)
        else:
            QTimer.singleShot(0, self.tour.offer_resume_at_start)

    def stop_first_run(self) -> None:
        """Release the guide's workers and secrets even when its owner closes first."""
        dialog = self.first_run_dialog
        if dialog is not None and shiboken6.isValid(dialog):
            dialog.close_work()

    def show_first_run(self) -> FirstRunDialog | None:
        if getattr(self._window, "_components_shut_down", False):
            return None
        if getattr(self._window, "_safe_mode", False):
            # T1019b: the guide saves settings, and Safe Mode saves none: it is not offered.
            notice = getattr(self._window, "_show_notice_box", None)
            if callable(notice):
                notice(
                    "Setup guide not available in Safe Mode",
                    "Safe Mode saves no settings, so the setup guide is not offered. Start "
                    "BeatNeat normally to set it up.",
                    warning=False,
                    name="safeModeSetupGuideNotice",
                )
            return None
        if getattr(self._window, "database_writer_state", "ready") != "ready":
            notice = getattr(self._window, "_show_notice_box", None)
            if callable(notice):
                notice(
                    "Setup guide needs write access",
                    "Open the guide again when this window can save settings.",
                    warning=False,
                    name="readOnlySetupGuideNotice",
                )
            return None
        dialog = self.first_run_dialog
        if dialog is not None and shiboken6.isValid(dialog) and not dialog.isHidden():
            dialog.raise_()
            dialog.activateWindow()
            return dialog
        self.help_panel.close_panel()
        self._sync_help_button()
        dialog = FirstRunDialog(
            self._first_run_environment(),
            FirstRunCallbacks(
                apply=self._apply_first_run,
                check_fpcalc=self._check_fpcalc,
                choose_folder=lambda parent, start: self.choose_folder(parent, start),
                choose_fpcalc=lambda parent, start: self.choose_fpcalc(parent, start),
                open_url=lambda url: self.open_url(url),
                assistant=self._assistant_step(),
                connect_account=self._connect_account,
            ),
            self._window,
        )
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        dialog.completed.connect(self._after_first_run)
        # Finished or closed, it doesn't open by itself again.
        dialog.finished.connect(lambda _result: self._finish_first_start())
        self.first_run_dialog = dialog
        dialog.open()
        return dialog

    def _finish_first_start(self) -> None:
        try:
            with self._session_factory() as session:
                if FirstStartRepository(session).finish():
                    session.commit()
        except (WriterLeaseUnavailableError, SQLAlchemyError):
            # A window that may not write: the guide opens once more at the next start.
            return

    def _after_first_run(self, scan_now: bool, start_tour: bool) -> None:
        if scan_now:
            self._start_scan()
        if start_tour:
            QTimer.singleShot(0, self, self.start_tour)


__all__ = ["HELP_KEYS", "GuidanceController"]
