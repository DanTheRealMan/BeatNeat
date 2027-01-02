"""Moving between workspaces, Help, the first-run setup and the theme from the top bar.

``NavigationController`` follows the rail (``on_workspace_changed``: each workspace's keys, reads
and badges when it is shown), keeps the Back and Forward history (0.8.61: the places visited, like
a browser's: ``ui/navigation_history.py``, read and shown again by ``ui/navigation_places.py``;
``navigate_workspace_back`` / ``navigate_workspace_forward``: the top bar's buttons, Alt+Left and
Alt+Right, the mouse's buttons) and ``go_to_workspace``; it asks before leaving Settings, or
closing the window, with unsaved settings. It installs Help on the controls
(F1 and the ? buttons, ``show_documentation``), opens the legend and a workspace's page of the
in-app documentation, starts the guided tour (``start_guidance``), runs the first-run setup
(the environment card, the fpcalc check, applying the chosen setup and its first scan) and
switches Midnight and Daylight from the top bar. The window's public ``show_documentation``,
``current_workspace`` and ``start_guidance`` delegate here.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtCore import QItemSelectionModel, QModelIndex, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableView,
    QTabWidget,
    QWidget,
)
from sqlalchemy.exc import SQLAlchemyError

from beatneat.application import assistant_trial
from beatneat.application.assistant_setup import readiness
from beatneat.config import UserSettings
from beatneat.db.repositories import RootRepository
from beatneat.db.ui_state_repository import FirstStartRepository
from beatneat.db.writer_lease import WriterLeaseUnavailableError
from beatneat.providers import local_ai
from beatneat.providers.acoustid_keys import (
    application_key_configured,
    packaged_application_key_state,
)
from beatneat.providers.credentials import store_keyring_secret
from beatneat.ui.appearance import apply_window_appearance
from beatneat.ui.first_run import (
    ACOUSTID_REFERENCE,
    FirstRunDialog,
    FirstRunEnvironment,
    FirstRunPlan,
    FirstRunResult,
    apply_first_run_plan,
)
from beatneat.ui.first_run_assistant import (
    SERVICES,
    AssistantFound,
    AssistantStepCallbacks,
)
from beatneat.ui.messages_settings import SAVED_NOW
from beatneat.ui.navigation_history import SCOPE_WORKSPACES, NavigationHistory
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.navigation_places import (
    capture_place,
    journal_tabs,
    read_state,
    restore_place,
)
from beatneat.ui.notices import show_notice
from beatneat.ui.settings_credentials import writable_reference
from beatneat.ui.track_context_menu import plain_text
from beatneat.ui.window_controller import WindowController

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow


class NavigationController(WindowController):
    """Runs workspace navigation, Help, the first-run setup and the top bar's theme switch."""

    # 0.8.61: Back or Forward has somewhere else to go now (the top bar's buttons follow it).
    history_changed = Signal()

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        # 0.8.61: the places visited (at most 50; never saved), and the one shown.
        self.history = NavigationHistory()
        self._restoring = False
        self._switching_duplicates = False
        self._duplicates_revision: int | None = None
        self._setup_waiting = False
        # A place change is recorded on the next turn: the steps of one action (a tool page's
        # Back that opens the workspace it came from) make one entry, of where it ends.
        self._commit_timer = QTimer(self)
        self._commit_timer.setObjectName("navigationHistoryCommit")
        self._commit_timer.setSingleShot(True)
        self._commit_timer.setInterval(0)
        self._commit_timer.timeout.connect(self.commit_place)
        # Whether the change waiting to be recorded showed another workspace: the next
        # workspace change records it first, so no workspace visited is skipped.
        self._switch_pending = False

    def switch_duplicate_part(self, target: Workspace) -> None:
        """The two Duplicates tabs live on different workspaces."""
        self._switching_duplicates = True
        try:
            self._window.navigation.setCurrentRow(target)
        finally:
            self._switching_duplicates = False

    def show_moved_tool(self, target: Workspace, *, has_origin: bool) -> None:
        """File shortcuts pass through Tools on the same click. Back skips that unseen stop."""
        if has_origin and self.current_workspace() == Workspace.TOOLS:
            self._switch_pending = False
        self.go_to_workspace(target)
        self.note_place_changed()

    @Slot(int)
    def on_workspace_changed(self, index: int) -> None:
        if index < 0:
            return
        if self._settings_leave_blocked(index):
            return
        if index == Workspace.RESEARCH:
            self._window.tools_wiring.show_research_page()
            return
        if not self._restoring:
            if self._switch_pending and self._commit_timer.isActive():
                self.commit_place()
            self._remember_leaving()
            self.note_place_changed()
            self._switch_pending = True
        # 0.8.x (faster start-up): a page built on first open is built before it shows.
        self._window.lazy_pages.ensure(index)
        leaving = self._window.workspace_stack.currentIndex()
        self._window.workspace_stack.setCurrentIndex(index)
        if leaving == Workspace.ACTIVITY and index != leaving:
            activity = self._window.activity_workspace
            if (
                activity.earlier_changes is not None
                and activity.pages.currentWidget() is activity.earlier_changes
            ):
                activity.show_feed()
        if leaving == Workspace.REVIEW and index != leaving:
            self._window.review_workspace.pages.setCurrentIndex(0)
        self._window.tools_wiring.apply_duplicates_menu()
        if hasattr(self._window, "shell"):
            self._window.shell.on_workspace_changed(index)
        self._review_keys()
        moved = (
            index in (Workspace.REVIEW, Workspace.ACTIVITY)
            and self._window.lazy_pages.is_built(Workspace.TOOLS)
            and self._window.tools_workspace.current_moved_page() is not None
        )
        if index == Workspace.REVIEW and not moved:
            if self._window._defer_startup_work:
                # 0.7.74: the queue arrives from a background load; the rows shown stay
                # usable meanwhile (any action refreshes them on the GUI thread itself).
                self._window.review_queue_controller.reload_review_queue_in_background()
                # 0.8.20: an Apply's capacity check then finds recent recovery figures.
                # 0.8.33 (part RA): once per refresh period, not on every visit.
                self._window.backup_controls.warm_recovery_figures(once_per_period=True)
            else:
                self._window.review_queue_controller.reload_review_queue()
        elif index == Workspace.DUPLICATES:
            # The previous comparison is read off-thread without reading music files.
            revision = self._window.inventory_model.inventory_revision
            if not self._switching_duplicates or self._duplicates_revision != revision:
                self._duplicates_revision = revision
                self._window.duplicates_controller.load_saved()
        elif index == Workspace.ACTIVITY and not moved:
            # 0.8.9: Activity's journal is the former History; its banner needs the recovery
            # report, which History's read brings (off the GUI thread in the application).
            self._window.history_controller.reload_all_history()
        elif index == Workspace.TOOLS and not self._switching_duplicates:
            self._mark_tool_owner()
            self._window.tools_workspace.refresh_states()
            self._window.tools_wiring.queue_checkup_refresh()
            if self._window._defer_startup_work:
                self._window.lazy_pages.tools_opened()
        elif index == Workspace.ANALYTICS:
            self._window.analytics_workspace.workspace_shown()
        if index == Workspace.LIBRARY and hasattr(self._window, "library_page"):
            # 0.8.61: the Library view counts are read once Library is first shown.
            self._window.library_page.library_shown()
        if hasattr(self._window, "albums_controller"):
            if (
                index == Workspace.LIBRARY
                and self._window.library_workspace.library_view == "albums"
            ):
                self._window.albums_controller.on_shown()
            else:
                self._window.albums_controller.on_hidden()
        if not moved and hasattr(self._window, "activity_controller"):
            self._window.activity_controller.on_workspace_changed(index)

    def _settings_leave_blocked(self, target: int, then: Callable[[], None] | None = None) -> bool:
        """Leaving Settings with unsaved changes asks first (0.8.11).

        The question is window-modal and answered later, so nothing waits on it: the rail stays
        on Settings meanwhile, and Save (once it saved) or Discard then opens ``target`` (or
        runs ``then``: Back and Forward, 0.8.61, go on to their entry).
        """

        if (
            target == Workspace.SETTINGS
            or self._window.workspace_stack.currentIndex() != Workspace.SETTINGS
            or self._window._safe_mode
            or not hasattr(self._window, "settings_change_tracker")
            or not self._window.settings_form.has_unsaved_settings()
        ):
            return False
        self._mark_settings()
        # 0.9.10: a click marks its own row after this returns, so Settings is marked again then.
        QTimer.singleShot(0, self, self._mark_settings)
        prompt = self._window._settings_leave_prompt
        if prompt is None or not prompt.isVisible():
            self._window._settings_leave_prompt = self._ask_to_leave_settings(
                then or (lambda: self.go_to_workspace(Workspace(target)))
            )
        return True

    def _mark_settings(self) -> None:
        """The rail marks Settings while its page still shows, without opening a page."""

        if self._window.workspace_stack.currentIndex() != Workspace.SETTINGS:
            return
        navigation = self._window.navigation
        navigation.blockSignals(True)
        navigation.setCurrentRow(
            Workspace.SETTINGS, QItemSelectionModel.SelectionFlag.ClearAndSelect
        )
        navigation.blockSignals(False)

    def _unsaved_settings_question(self, title: str, informative: str) -> QMessageBox:
        """A question naming the unsaved changes, with Save, Discard and Keep editing."""

        tracker = self._window.settings_change_tracker
        changes = tracker.pending
        count = len(changes)
        box = show_notice("box", self._window)
        box.setObjectName("settingsUnsavedPrompt")
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(title)
        box.setText(
            f"{count:,} setting{'' if count == 1 else 's'} changed and not saved."
            if count
            else "A changed setting cannot be saved as it is."
        )
        box.setInformativeText(informative)
        details = [change.text for change in changes]
        if tracker.problem:
            details.insert(0, tracker.problem)
        box.setDetailedText("\n".join(details))
        save = box.addButton(
            f"Save {count:,} change{'' if count == 1 else 's'}", QMessageBox.ButtonRole.AcceptRole
        )
        save.setObjectName("settingsUnsavedSaveButton")
        discard = box.addButton("Discard", QMessageBox.ButtonRole.DestructiveRole)
        discard.setObjectName("settingsUnsavedDiscardButton")
        stay = box.addButton("Keep editing", QMessageBox.ButtonRole.RejectRole)
        stay.setObjectName("settingsUnsavedKeepButton")
        box.setDefaultButton(save)
        box.setEscapeButton(stay)
        return box

    def _ask_to_leave_settings(self, then: Callable[[], None]) -> QMessageBox:
        box = self._unsaved_settings_question(
            "Unsaved settings", "Save them before you leave Settings, or discard them."
        )
        box.setWindowModality(Qt.WindowModality.WindowModal)
        box.finished.connect(lambda _result: self._settings_leave_answered(box, then))
        box.open()
        return box

    def _settings_leave_answered(self, box: QMessageBox, then: Callable[[], None]) -> None:
        clicked = box.clickedButton()
        name = clicked.objectName() if clicked is not None else ""
        self._window._settings_leave_prompt = None
        box.deleteLater()
        if name == "settingsUnsavedSaveButton":
            self._window.settings_form.save_settings()
            if self._window.settings_form.has_unsaved_settings():
                # Not saved: the save bar says why, and Settings stays open.
                return
        elif name == "settingsUnsavedDiscardButton":
            self._window.settings_form.discard_settings_changes()
        else:
            return
        then()

    def confirm_close_with_unsaved_settings(self) -> bool:
        """Closing the window with unsaved settings asks (Save, Discard, Keep editing)."""

        if self._window._safe_mode or not hasattr(self._window, "settings_change_tracker"):
            return True
        if not self._window.settings_form.has_unsaved_settings():
            return True
        box = self._unsaved_settings_question(
            "Unsaved settings", "Save them before BeatNeat closes, or discard them."
        )
        box.exec()
        clicked = box.clickedButton()
        name = clicked.objectName() if clicked is not None else ""
        box.deleteLater()
        if name == "settingsUnsavedSaveButton":
            self._window.settings_form.save_settings()
            return not self._window.settings_form.has_unsaved_settings()
        return name == "settingsUnsavedDiscardButton"

    # Back and Forward (0.8.61) ---------------------------------------------------------------

    def _review_keys(self) -> None:
        window = self._window
        enabled = (
            window.workspace_stack.currentIndex() == Workspace.REVIEW
            and window.review_workspace.pages.currentIndex() == 0
        )
        if hasattr(window, "review_keyboard"):
            window.review_keyboard.set_enabled(enabled)
        surface = getattr(window, "job_surface_controller", None)
        if surface is not None:
            surface.show_review_keys(enabled)

    def watch_places(self) -> None:
        """Follow the places inside the workspaces (once the window is built): a Settings
        group, a part of the guide, Library's Tracks or Albums, Review's lists, Activity's
        journal tabs, and the pages built on first open (Tools' pages, Analytics' tabs)."""

        window = self._window
        window.settings_workspace.group_stack.currentChanged.connect(self.note_place_changed)
        window.documentation_workspace.section_opened.connect(self.note_place_changed)
        window.library_workspace.library_view_changed.connect(self.note_place_changed)
        window.review_page.review_queue_tabs.currentChanged.connect(self.note_place_changed)
        window.activity_workspace.pages.currentChanged.connect(self.note_place_changed)
        window.review_workspace.pages.currentChanged.connect(self.note_place_changed)
        window.review_workspace.pages.currentChanged.connect(self._review_keys)
        tabs = journal_tabs(window)
        if tabs is not None:
            tabs.currentChanged.connect(self.note_place_changed)
        window.lazy_pages.page_built.connect(self._watch_built_page)
        for workspace in (Workspace.TOOLS, Workspace.ANALYTICS):
            if window.lazy_pages.is_built(workspace):
                self._watch_built_page(int(workspace))
        self.history_changed.connect(self._show_history)
        self._show_history()

    def _show_history(self) -> None:
        """The top bar's Back and Forward: enabled when there is an entry, named after it."""

        top_bar = getattr(self._window, "top_bar", None)
        if top_bar is not None:
            top_bar.set_history(self.back_label(), self.forward_label())

    def _watch_built_page(self, index: int) -> None:
        if index == Workspace.TOOLS:
            self._window.tools_workspace.place_changed.connect(self.note_place_changed)
            self._window.tools_workspace.place_changed.connect(self._mark_tool_owner)
        elif index == Workspace.ANALYTICS:
            self._window.analytics_workspace.place_changed.connect(self.note_place_changed)

    @Slot()
    def _mark_tool_owner(self) -> None:
        """Keep the sidecar form and its history in Tools, but mark its Library entry point."""
        rail = self._window.navigation
        if rail.currentRow() != Workspace.TOOLS:
            return
        page = self._window.tools_workspace.pages.currentWidget()
        owner = Workspace.LIBRARY if page and page.property("fromLibrary") else Workspace.TOOLS
        if not rail.item(owner).isSelected():
            rail.selectionModel().select(
                rail.model().index(owner, 0), QItemSelectionModel.SelectionFlag.ClearAndSelect
            )

    @Slot()
    def note_place_changed(self, *_args: object) -> None:
        """The place shown may have changed: record it on the next turn (``commit_place``)."""

        if not self._restoring:
            self._commit_timer.start()

    @Slot()
    def commit_place(self) -> None:
        """Record the place shown: a new entry for a new place, the current one updated for the
        same place with another state (Settings > Appearance > Back and Forward decides whether
        a new place in the same workspace is a new entry)."""

        self._commit_timer.stop()
        self._switch_pending = False
        if self._restoring:
            return
        shown = capture_place(self._window)
        if shown is None:
            return
        history = self.history
        current = history.current
        if (
            current is not None
            and current.workspace == shown.workspace
            and not shown.same_place(current)
        ):
            # Another place in this workspace: the one left keeps its latest state.
            history.refresh(read_state(self._window, current))
        history.visit(shown, places=self._places_are_entries())
        self.history_changed.emit()

    def record_workspace_visit(self, index: int) -> None:
        """Record the place shown now (the window's first workspace at start-up)."""

        del index  # the place is read from the window
        self.commit_place()

    def _places_are_entries(self) -> bool:
        scope = getattr(self._window._user_settings, "navigation_history_scope", "places")
        return scope != SCOPE_WORKSPACES

    def _remember_leaving(self) -> None:
        """The workspace being left keeps its latest state in its entry (Library's filters,
        Review's state), read before the next workspace shows."""

        current = self.history.current
        if current is None:
            return
        shown = capture_place(self._window)
        if shown is not None and shown.same_place(current):
            self.history.refresh(shown)

    def back_label(self) -> str | None:
        target = self.history.back_target()
        return target.label if target is not None else None

    def forward_label(self) -> str | None:
        target = self.history.forward_target()
        return target.label if target is not None else None

    @Slot(int)
    def go_to_workspace(self, index: int) -> None:
        """Open a workspace page through its rail row (0.8.61: Documentation has one again, below
        Settings, so the rail marks it while the guide shows)."""

        self._window.navigation.setCurrentRow(index)

    def current_workspace(self) -> Workspace:
        """The workspace page shown."""

        return Workspace(self._window.workspace_stack.currentIndex())

    @Slot()
    def navigate_workspace_back(self) -> None:
        """Back: the place visited before this one, as it was left."""

        self._walk(-1)

    @Slot()
    def navigate_workspace_forward(self) -> None:
        """Forward: the place Back left (nothing when Back was not used since the last visit)."""

        self._walk(1)

    def _walk(self, delta: int) -> None:
        self.commit_place()  # a change still waiting belongs to the place shown
        history = self.history
        target = history.back_target() if delta < 0 else history.forward_target()
        if target is None:
            return
        if self._settings_leave_blocked(target.workspace, lambda: self._restore(delta)):
            return
        self._restore(delta)

    def _restore(self, delta: int) -> None:
        """Show the entry ``delta`` away again (``navigation_places.restore_place``): it only
        shows, never runs a job, writes or opens a dialog. The entry left keeps its latest
        state, and the entry shown records what could be shown."""

        history = self.history
        shown = capture_place(self._window)
        current = history.current
        if shown is not None and current is not None and shown.same_place(current):
            history.refresh(shown)
        place = history.step(delta)
        if place is None:
            return
        self._restoring = True
        try:
            restore_place(self._window, place, self.go_to_workspace)
        finally:
            self._restoring = False
        self._commit_timer.stop()
        self._switch_pending = False
        restored = capture_place(self._window)
        if restored is not None:
            history.refresh(restored)
        self.history_changed.emit()

    @Slot(str)
    def show_documentation(self, section_id: str) -> None:
        """Open the full guide on one section (Help, the book icons, documentation links; the
        rail's Documentation row opens it where it was left).

        0.8.x: the guide builds that section first (its sections are built on first open)."""

        self._window.documentation_workspace.prepare(section_id)
        self.go_to_workspace(Workspace.DOCUMENTATION)
        self._window.documentation_workspace.open_section(section_id)

    def activate_rail(self, target: Workspace) -> None:
        rail = self._window.navigation
        rail.setCurrentRow(target)
        self.rail_selected(rail.model().index(target, 0))

    @Slot(QModelIndex)
    def rail_selected(self, index: QModelIndex) -> None:
        """A deliberate Tools click or Enter can return from a tool even on the same row."""
        if (
            index.row() == Workspace.TOOLS
            and self._window.workspace_stack.currentIndex() == Workspace.TOOLS
        ):
            tools = self._window.tools_workspace
            if tools.pages.currentIndex() != 0:
                tools.show_list()

    def install_control_help(self, root: QWidget | None = None) -> None:
        """Keep authored help. In Tools, a spoken name alone is not hover help."""

        from beatneat.ui.tool_shell import ToolShell

        controls = (
            QPushButton,
            QCheckBox,
            QComboBox,
            QLineEdit,
            QSpinBox,
            QDoubleSpinBox,
            QListWidget,
            QTableView,
            QTabWidget,
        )
        top = self._window if root is None else root
        tools = top.window().findChild(QWidget, "toolsPage")
        for control in top.findChildren(QWidget):
            if not isinstance(control, controls) or control.toolTip().strip():
                continue
            parent = control.parentWidget()
            while parent is not None and not isinstance(parent, ToolShell):
                parent = parent.parentWidget()
            if parent is not None:
                # Keep the accessible name and any authored help. Do not cover the results
                # with a hover label repeating the control name.
                continue
            accessible = control.accessibleName().strip()
            if isinstance(control, (QPushButton, QCheckBox)) and control.text().strip():
                description = plain_text(control.text()).strip()
            elif accessible:
                description = accessible
            else:
                description = control.objectName().replace("_", " ").strip() or "This control"
            if (
                tools is not None and tools.isAncestorOf(control)
            ) or control is self._window.navigation:
                continue
            control.setToolTip(f"{description}. Press F1 for help.")

    @Slot()
    def show_legend(self) -> None:
        """0.8.4: the Legend is Help's "What each state badge means"."""

        self._window.guidance.show_state_badges()

    def open_workspace_page(self, page: QWidget) -> None:
        """Open the workspace whose stack page is ``page`` (Help and the tour, 0.8.4).

        A page's stack index is its ``Workspace``; every page opens through ``go_to_workspace``.
        """

        index = self._window.workspace_stack.indexOf(page)
        if index >= 0:
            self.go_to_workspace(Workspace(index))

    def start_guidance(self, *, first_install: bool) -> None:
        """0.8.4 (part D, ui/app.py): the first-run setup on a first install, else the offer to
        resume a stopped tour. Never in Safe Mode, whose settings are not saved."""

        if self._window._safe_mode:
            return
        if first_install:
            # The initial lease is held before recovery makes settings writable. A
            # progress notification cannot open setup, and a failed start leaves
            # the first-run marker for a later launch.
            if not self._setup_waiting:
                self._setup_waiting = True
                self._window._database_writer_changed.connect(self._start_setup_when_ready)
            self._start_setup_when_ready()
        else:
            self._window.guidance.start_at_launch(first_install=False)

    @Slot()
    def _start_setup_when_ready(self) -> None:
        window = self._window
        state = window.database_writer_state
        if not self._setup_waiting or state == "recovering":
            return
        self._setup_waiting = False
        window._database_writer_changed.disconnect(self._start_setup_when_ready)
        if (
            state == "ready"
            and not getattr(window, "_components_shut_down", False)
            and not window._safe_mode
        ):
            window.guidance.start_at_launch(first_install=True)

    @Slot(str)
    def change_theme_from_top_bar(self, theme: str) -> None:
        if theme not in {"midnight", "light", "system"}:
            return
        if self._window._safe_mode:
            # T1019: Safe Mode saves nothing (the window's settings hold its session-only
            # values, such as online lookups turned off); the theme applies for this session.
            self._window._user_settings = self._window._user_settings.model_copy(
                update={"theme": theme}
            )
        else:
            try:
                # 0.8.64: only the theme is saved; settings saved elsewhere meanwhile are kept.
                self._window.settings_form.save_setting_changes({"theme": theme})
            except Exception as exc:
                # 0.7.80: refused, such as read-only (the writer lease): the switch shows the
                # saved theme again.
                self._window.top_bar.theme_switch.blockSignals(True)
                self._window.top_bar.theme_switch.setCurrentIndex(
                    self._window.top_bar.theme_switch.findData(self._window._user_settings.theme)
                )
                self._window.top_bar.theme_switch.blockSignals(False)
                if not isinstance(exc, WriterLeaseUnavailableError):
                    raise
                self._window.writer_lease_controller.show_database_write_refused(str(exc))
                return
        # 0.8.35 (part QA): the window's theme keys, restyled a turn at a time (the shown part
        # first); the whole application sheet only for a window without the keyed sheet.
        apply_window_appearance(self._window, theme, self._window._user_settings.font_size)
        self._window._theme_follower.note_applied(theme)
        if hasattr(self._window.settings_controls, "theme_setting"):
            self._window.settings_controls.theme_setting.blockSignals(True)
            self._window.settings_controls.theme_setting.setCurrentIndex(
                self._window.settings_controls.theme_setting.findData(theme)
            )
            self._window.settings_controls.theme_setting.blockSignals(False)
        if hasattr(self._window, "settings_change_tracker"):
            self._window.settings_change_tracker.schedule()

    def _fpcalc_is_available(self) -> bool:
        executable = self._window._user_settings.fingerprint_executable.strip() or "fpcalc"
        try:
            return self._window._fingerprint_adapter_factory(executable).availability().available
        except Exception:
            return False

    def refresh_environment_card(self) -> None:
        self._window.settings_controls.environment_card.update_status(
            fpcalc=self._fpcalc_is_available(),
            key_reference=bool(self._window._user_settings.acoustid_credential_ref),
            built_in=packaged_application_key_state() == "built_in",
            online=self._window._user_settings.online_lookup_enabled,
        )

    @Slot()
    def show_setup_checklist(self) -> FirstRunDialog | None:
        """Settings > Library > Open setup guide and Help > Set up BeatNeat (0.8.4: the
        guided first-run setup replaced the checklist, ui/first_run.py)."""

        return self._window.guidance.show_first_run()

    def check_fpcalc(self, executable: str) -> tuple[bool, str]:
        """Whether ``executable`` runs as fpcalc, and its path or the reason (first-run setup)."""

        try:
            availability = self._window._fingerprint_adapter_factory(
                executable or "fpcalc"
            ).availability()
        except Exception:
            return False, "fpcalc availability could not be determined safely."
        if availability.available:
            found = availability.executable
            return True, str(found) if found is not None else executable
        return False, availability.reason or "fpcalc is not installed or not configured."

    def first_run_environment(self) -> FirstRunEnvironment:
        with self._window._session_factory() as session:
            roots = tuple(root.path for root in RootRepository(session).list_roots())
            fresh = FirstStartRepository(session).waiting()
        settings = self._window._user_settings
        return FirstRunEnvironment.from_settings(
            settings,
            roots=roots,
            fresh=fresh,
            data_dir=self._window._data_dir,
            account_connected=self._window.settings_controls.acoustid_user_key_status.test_available,
            fpcalc=self.check_fpcalc(settings.fingerprint_executable),
            assistant_ready=readiness(
                settings,
                safe_mode=False,
                has_key=self._window.assistant.key_store.has_key,
                consent=self._window.assistant.consent_store.load(),
            ).ready,
        )

    def assistant_step(self) -> AssistantStepCallbacks:
        """The first start's Assistant step (0.8.67): what it looks for and its one question."""

        keys = self._window.assistant.key_store
        settings = self._window._user_settings
        return AssistantStepCallbacks(
            look=lambda: AssistantFound(
                local_ai.find_local_ai(),
                frozenset(provider for provider in SERVICES if keys.has_key(provider)),
            ),
            test=lambda choice, stopped: assistant_trial.try_assistant(
                settings, choice, stored_key=keys.key, is_cancelled=stopped
            ),
        )

    def connect_first_run_account(self, setup: FirstRunDialog) -> str:
        """Save just the disclosed permission and optional override before opening the link."""
        maintenance = self._window.maintenance_controller
        key = setup.acoustid_key_edit.text().strip()
        if problem := maintenance.setup_connection_problem(key):
            return problem
        current = self._window._user_settings
        if not setup.online_checkbox.isChecked() or not setup.acoustid_checkbox.isChecked():
            return "Allow online lookups and select AcoustID first."
        reference = current.acoustid_credential_ref
        if key:
            reference = writable_reference(reference or "", ACOUSTID_REFERENCE)
        elif not application_key_configured(reference):
            return "Enter your AcoustID application API key first."
        try:
            candidate = UserSettings.model_validate(
                {
                    **current.model_dump(),
                    "online_lookup_enabled": True,
                    "acoustid_credential_ref": reference,
                }
            )
        except ValueError:
            return "Check your settings before connecting."
        if key and reference:
            try:
                store_keyring_secret(reference, key)
            except Exception:
                return "The application key was not stored. Check Windows Credential Manager."
        try:
            saved = self._persist_setup(candidate)
        except (OSError, RuntimeError, ValueError, SQLAlchemyError):
            saved = False
        if not saved:
            return (
                "The key was stored. " if key else ""
            ) + "Permission could not be saved. Try again."
        if key:
            setup.application_key_saved()
        fields = (
            ("online_lookup_enabled", "acoustid_credential_ref")
            if key
            else ("online_lookup_enabled",)
        )
        self._window.settings_form.show_saved_setup(current, fields)
        self.refresh_environment_card()
        maintenance.refresh_acoustid_credential_status()
        return maintenance.begin_acoustid_connection(setup)

    def _persist_setup(self, settings: UserSettings) -> bool:
        if self._window._safe_mode:
            return False
        return self._window.settings_form.persist_and_activate_settings(
            settings,
            previous_cache_ttl=self._window._user_settings.cache_ttl_days,
            status=SAVED_NOW(),
        )

    def apply_first_run(self, plan: FirstRunPlan) -> FirstRunResult:
        """Save the first-run choices: settings, secrets and folders; never a music file."""

        previous = self._window._user_settings
        result = apply_first_run_plan(
            plan,
            settings=previous,
            persist=self._persist_setup,
            add_root=lambda path, recursive: self._window.scan_controller.add_scope_root(
                path, recursive=recursive
            ),
            store_secret=store_keyring_secret,
            assistant_keys=self._window.assistant.key_store,
            confirm_assistant=self._window.assistant.consent_store.save,
        )
        self._window.settings_form.show_saved_setup(previous, result.changed)
        if result.changed:
            self.refresh_environment_card()
            self._window.settings_controls.refresh_fingerprint_availability()
            self._window.maintenance_controller.refresh_acoustid_credential_status()
        if plan.assistant is not None:
            self._window.assistant.refresh()
        return result

    def start_first_run_scan(self) -> None:
        """The first-run summary's "Scan the music folders now": a read-only scan of them all."""

        self.open_workspace_page(self._window.library_workspace)
        self._window.library_page.scope_view.clearSelection()
        self._window.scan_controller.start_scan()

    def setup_open_settings(self, field: str) -> None:
        """Open Settings on the group of setting ``field`` and focus it (a setup step)."""

        workspace = self._window.settings_workspace
        if self._window.navigation.currentRow() != Workspace.SETTINGS:
            workspace.open_field(field)
            self._window.navigation.setCurrentRow(Workspace.SETTINGS)
        workspace.open_field(field)
