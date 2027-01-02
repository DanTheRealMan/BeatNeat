"""Build Tools and route each maintenance or research workflow to its page.

Library, Review, Albums and Duplicates can open Tools with a specific selection or folder.
Back returns to that workspace. A completed write or Undo refreshes Library, Review, Home,
Activity and the window's Undo receipts.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Collection, Mapping, Sequence
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QTimer, Slot
from PySide6.QtWidgets import QWidget

from beatneat.application.gui_yield import desktop_quiet_for
from beatneat.ui import tools_open_audio, tools_open_plex, tools_open_tags
from beatneat.ui.action_availability import ReadOnlyReason
from beatneat.ui.checkup_job import CheckupJob
from beatneat.ui.navigation_history import Place
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.navigation_places import restore_place
from beatneat.ui.plugin_run_dialog import PluginRunWiring
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.tool_adapters_folder_art import FolderArtworkTool
from beatneat.ui.tool_catalog import ADAPTERS, resolve_tool
from beatneat.ui.tool_defaults import folder_recursive
from beatneat.ui.tool_server_service import ToolWriteRoute
from beatneat.ui.tools_open_audio import AUDIO_OPENERS, SCOPED_AUDIO_TOOLS
from beatneat.ui.tools_open_plex import PLEX_OPENERS
from beatneat.ui.tools_open_tags import TAG_OPENERS
from beatneat.ui.tools_workspace import ToolsCallbacks, ToolsWorkspace
from beatneat.ui.window_controller import WindowController
from beatneat.ui.window_jobs import WindowJob
from beatneat.ui.write_access_question import SameClick

# The idle refresh starts an automatic check-up at most this often; opening Tools and a finished
# scan still ask for one.
IDLE_CHECKUP_SPACING_SECONDS: Final = 600
# 0.9.13: an automatic check-up starts once the window was left alone for this long, and its
# readers are done. It reads the settings and the library, and its job strip lays the window out
# again: 25 ms after a tool opened, both stood in front of the tool's own rows. A window that is
# never quiet waits no longer than CHECKUP_WAIT_SECONDS.
CHECKUP_QUIET_SECONDS: Final = 1.5
CHECKUP_WAIT_SECONDS: Final = 60.0
CHECKUP_LOOK_MS: Final = 500

if TYPE_CHECKING:
    from beatneat.config import UserSettings
    from beatneat.ui.genres_page import GenresPage
    from beatneat.ui.loudness_dialog import LoudnessDialog
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.musicbrainz_recheck_dialog import MusicBrainzRecheckDialog
    from beatneat.ui.operation_run_job import OperationRunJob
    from beatneat.ui.playlists_page import PlaylistsPage
    from beatneat.ui.plex_playlists_dialog import PlexPlaylistsDialog
    from beatneat.ui.plex_sync_form import PlexSyncForm
    from beatneat.ui.tool_form_page import ToolFormPage
    from beatneat.ui.tool_run import ToolRunPage
    from beatneat.ui.tool_server_service import ToolService
    from beatneat.ui.tool_shell import ToolShell
    from beatneat.ui.writer_lease_controller import WriterLeaseController


# 0.9.7: Fingerprint look-alikes, Read cover facts, Loudness tags, Check matched tracks against
# MusicBrainz and Research used to refuse to open while another program wrote (a status-bar line
# only). They open read-only now (their results show); only a button that writes waits, and asks
# whether to switch this window to writing (``WriterLeaseController.ask_to_write``).


# What each key of Tools opens when it is not on the shared tool page (0.9.9: one file a group).
# 0.9.10: a tool that a retired key opens with filters (``TOOL_ALIASES``) takes ``filters``, and
# one that Library > More opens takes ``origin`` (the workspace Back returns to).
OPENERS: Final[dict[str, Callable[..., object]]] = {
    **PLEX_OPENERS,
    **TAG_OPENERS,
    **AUDIO_OPENERS,
}


def _is_click(retry: object) -> bool:
    return isinstance(retry, SameClick)


class _ScopedRoute:
    """The writer an integrity audit or a repair page uses (0.9.8): taken again at each Check,
    so a window that switched to writing (or a server that took writing over) is used from the
    next Check on; that Check's preview and Apply keep it."""

    def __init__(self, lease: WriterLeaseController) -> None:
        self._lease = lease
        self.current = ToolWriteRoute(lease, lease.tool_server_holder())

    def restart(self) -> None:
        self.current = ToolWriteRoute(self._lease, self._lease.tool_server_holder())


class ToolsWiring(WindowController):
    """Builds Tools and opens each tool's page, window or action."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self._closed = False
        self._research_revision: int | None = None
        self._plex_sync_form: PlexSyncForm | None = None
        self._playlists_dialog: PlexPlaylistsDialog | None = None
        self._playlists_page: PlaylistsPage | None = None
        self._duplicate_menu_runner = TaskRunner(self)
        self._duplicate_menu_runner.succeeded.connect(self._on_duplicate_menu_read)
        self._duplicate_counts: tuple[int, int] | None = None
        self._groups_updated = False
        self._past_updated = False
        self._checkup_job: CheckupJob | None = None
        self._checkup_timer = QTimer(self)
        self._checkup_timer.setInterval(60_000)
        self._checkup_timer.timeout.connect(self._idle_checkup)
        self._checkup_after_change = QTimer(self)
        self._checkup_after_change.setSingleShot(True)
        self._checkup_after_change.timeout.connect(self._run_requested_checkup)
        self._checkup_asked: float | None = None  # when it was asked for (monotonic seconds)
        # When the last automatic check-up started (monotonic seconds); idle refreshes wait
        # IDLE_CHECKUP_SPACING_SECONDS after it, so a long job that keeps changing files (a server
        # restore, say) does not start a check-up every minute.
        self._last_automatic_checkup: float | None = None
        # 0.8.61: a check of matched tracks an earlier session left paused or interrupted is
        # found after the start (one small read off the GUI thread), so Home lists it.
        self._recheck_probe = TaskRunner(self)
        self._recheck_probe.succeeded.connect(self._on_recheck_probe)
        # 0.8.62 (plugins that propose, phase 5 part 2): the window's plugin run and its
        # dialog (Settings > Plugins > Installed plugins > Run…), on the shared job controls.
        self.plugin_runs = PluginRunWiring(
            self,
            service_factory=lambda: window._create_ui_automation_service(),
            server_factory=lambda: window.writer_lease_controller.connect_tool_server(),
            register_job=lambda job: window.register_tool_job(job),
            session_factory=lambda: window._session_factory(),
            settings=lambda: window._user_settings,
            selected_paths=lambda: window.library_actions_controller.selected_inventory_paths(),
            dialog_parent=lambda: window,
            proposals_changed=self._musicbrainz_proposals,
            open_review=lambda: window.navigation.setCurrentRow(Workspace.REVIEW),
        )
        if window._defer_startup_work:
            self._checkup_timer.start()
            QTimer.singleShot(2500, self, self.refresh_duplicates_menu)
            QTimer.singleShot(5000, self, self.follow_paused_musicbrainz_check)
            QTimer.singleShot(5500, self, self.plugin_runs.follow_paused)

    def refresh_duplicates_menu(self) -> None:
        if self._closed:
            return
        self.apply_duplicates_menu()
        window = self._window
        factory = window._session_factory
        saved_comparison = window._cache_dir is not None
        if self._duplicate_menu_runner.busy:
            return

        def read(_progress: Any) -> tuple[int, int]:
            from beatneat.application.duplicate_service import DuplicateAnalysisService
            from beatneat.db.duplicate_swap_repository import SwapProposalStore

            comparison = (
                window._create_ui_automation_service().audit_duplicate_copies(
                    patterns="saved", limit=1
                )
                if saved_comparison
                else {}
            )
            groups = (
                int(comparison.get("summary", {}).get("removable_groups", comparison["matching"]))
                if comparison.get("compared")
                else DuplicateAnalysisService.for_settings(
                    factory, window._user_settings
                ).count_groups()
            )
            counts = SwapProposalStore(factory).counts()
            pending = sum(
                count
                for state in ("proposed", "approved", "failed")
                for count in counts.get(state, {}).values()
            )
            return groups, pending

        self._groups_updated = self._past_updated = False
        self._duplicate_menu_runner.start("duplicates menu", read)

    @Slot(str, object)
    def _on_duplicate_menu_read(self, _phase: str, result: object) -> None:
        if isinstance(result, tuple) and len(result) == 2:
            # A comparison or Past removals may have finished after this read began.
            groups, past = self._duplicate_counts or (0, 0)
            self._duplicate_counts = (
                groups if self._groups_updated else result[0],
                past if self._past_updated else result[1],
            )
            self.apply_duplicates_menu()

    def update_duplicate_group_count(self, count: int) -> None:
        self._groups_updated = True
        _, past = self._duplicate_counts or (0, 0)
        self._duplicate_counts = (count, past)
        self.apply_duplicates_menu()

    def update_duplicate_past_count(self, count: int) -> None:
        self._past_updated = True
        groups, _ = self._duplicate_counts or (0, 0)
        self._duplicate_counts = (groups, count)
        self.apply_duplicates_menu()

    def apply_duplicates_menu(self) -> None:
        window = self._window
        if not hasattr(window, "navigation") or not hasattr(window, "workspace_stack"):
            return
        counts = self._duplicate_counts
        tools = getattr(window, "tools_workspace", None)
        if counts is not None and tools is not None:
            tools.show_duplicate_checkup_counts(*counts)
        item = window.navigation.item(Workspace.DUPLICATES)
        if counts is not None and item is not None:
            groups, past = counts
            window.navigation_rail.set_duplicate_counts(groups, past)
            if window.lazy_pages.is_built(Workspace.DUPLICATES):
                window.duplicates_workspace.set_tab_count(0, groups)
                window.duplicates_workspace.set_tab_count(1, past)
        if window.workspace_stack.currentIndex() == Workspace.DUPLICATES:
            return
        if item is not None:
            visible = (
                window._user_settings.duplicates_menu_visibility == "always"
                or counts is None
                or any(counts)
            )
            if item.isHidden() == visible:  # said again, Qt places every row anew (0.9.13)
                item.setHidden(not visible)

    def _library_checkup(self) -> CheckupJob:
        if self._checkup_job is None:
            window = self._window
            self._checkup_job = CheckupJob(
                self,
                window._create_ui_automation_service,
                server_factory=window.writer_lease_controller.connect_tool_server,
            )
            window.register_tool_job(self._checkup_job.job)
            self._checkup_job.results_changed.connect(lambda: window.shell.mark_home_stale())
            self._checkup_job.results_changed.connect(self._offer_plex_facts_after_deep_check)
        return self._checkup_job

    def _automatic_checkup_enabled(self) -> bool:
        window = self._window
        return (
            not self._closed
            and window._defer_startup_work
            and window._cache_dir is not None
            and window._user_settings.library_checkup == "idle_changes"
            and not window._safe_mode
        )

    def queue_checkup_refresh(self) -> None:
        """Consider saved-state refresh after Tools opens or a scan finishes."""

        if self._automatic_checkup_enabled() and not self._checkup_after_change.isActive():
            self._checkup_asked = time.monotonic()
            self._checkup_after_change.start(25)

    def _run_requested_checkup(self) -> None:
        if not self._automatic_checkup_enabled():
            return
        if self._window._has_active_job():
            # A scan may have handed off to automatic identification. Try when it is idle.
            self._checkup_after_change.start(1_000)
            return
        asked = self._checkup_asked
        if (
            asked is not None
            and time.monotonic() - asked < CHECKUP_WAIT_SECONDS
            and not desktop_quiet_for(CHECKUP_QUIET_SECONDS)
        ):
            self._checkup_after_change.start(CHECKUP_LOOK_MS)
            return
        self._checkup_asked = None
        self._last_automatic_checkup = time.monotonic()
        self._library_checkup().start(automatic=True)

    def _desktop_deep_settings(self) -> UserSettings | None:
        window = self._window
        settings = window._user_settings
        if (
            self._closed
            or window._safe_mode
            or window.database_writer_state != "ready"
            or settings.library_checkup_deep_schedule == "off"
        ):
            return None
        return settings

    def _offer_plex_facts_after_deep_check(self) -> None:
        checkup = self._checkup_job
        if checkup is None or checkup.run.get("status") != "completed":
            return
        arguments = checkup.run.get("arguments")
        run_id = checkup.run.get("run_id")
        if (
            isinstance(run_id, str)
            and isinstance(arguments, dict)
            and arguments.get("deep") is True
            and isinstance(arguments.get("scheduled_for"), str)
        ):
            self._window.shell.offer_duplicate_plex_refresh(
                "Weekly deep check-up finished", run_id=run_id
            )

    def _idle_checkup(self) -> None:
        window = self._window
        if window._has_active_job():
            return
        self.refresh_duplicates_menu()
        last = self._last_automatic_checkup
        if last is None or time.monotonic() - last >= IDLE_CHECKUP_SPACING_SECONDS:
            self.queue_checkup_refresh()
        if (
            window.workspace_stack.currentIndex() == Workspace.TOOLS
            and window.lazy_pages.is_built(Workspace.TOOLS)
            and self._desktop_deep_settings() is not None
        ):
            window.tools_workspace.refresh_states()

    def _cover_read_line(self) -> QWidget:
        from beatneat.ui.cover_read_line import CoverReadLine

        window = self._window
        return CoverReadLine(
            window.cover_facts_read().run_job,
            lambda: window.open_cover_facts_dialog(remaining=True),
        )

    def open_folder_art(self) -> None:
        window = self._window
        if window.library_actions_controller.first_selected_inventory_record() is not None:
            tools_open_tags.open_folder_art(self)
            return
        folder = window._user_settings.default_library_location
        self.open_folder_art_for(
            Path(folder) if folder else None, recursive=folder_recursive(window._user_settings)
        )

    def open_folder_art_for(
        self, folder: Path | None, *, origin: str = "Library", recursive: bool = False
    ) -> None:
        tools_open_tags.open_folder_art_for(self, folder, origin=origin, recursive=recursive)

    _loudness_dialog: LoudnessDialog | None = None

    def find_tool(self) -> None:
        """Ctrl+K from anywhere in the window: the Tools list with the keys in its search."""

        navigation = self._window.navigation
        navigation.setCurrentRow(Workspace.TOOLS)
        if navigation.currentRow() == Workspace.TOOLS:  # else Settings kept its page
            self._window.tools_workspace.find_tool()

    def show_genres_page(self) -> GenresPage:
        return tools_open_tags.show_genres_page(self)

    def show_research_page(self, origin: Workspace = Workspace.TOOLS) -> None:
        tools_open_tags.show_research_page(self, origin)

    _musicbrainz_recheck_dialog: MusicBrainzRecheckDialog | None = None
    _musicbrainz_recheck_job: OperationRunJob | None = None

    def musicbrainz_recheck_job(self) -> OperationRunJob:
        """The window's check of matched tracks against MusicBrainz (0.8.61): an operation run
        that outlives its window, in this window's service while it holds the writer, else on
        the automation server; Home and the activity strip list it with its controls."""

        job = self._musicbrainz_recheck_job
        if job is None:
            from beatneat.automation.musicbrainz_recheck_runs import RECHECK_START
            from beatneat.ui.operation_run_job import OperationRunJob

            window = self._window
            job = OperationRunJob(
                self,
                window._create_ui_automation_service,
                RECHECK_START,
                key="musicbrainz_recheck",
                label="Checking matched tracks against MusicBrainz",
                unit="tracks",
                server_factory=window.writer_lease_controller.connect_tool_server,
                poll_milliseconds=1_000,
            )
            window.register_tool_job(job.job)
            self._musicbrainz_recheck_job = job
        return job

    def follow_paused_musicbrainz_check(self) -> None:
        """Look for the newest check of matched tracks against MusicBrainz (one row, off the
        GUI thread); one left paused, stopped or interrupted, or running elsewhere, is
        followed by the window's job, so Home and the activity strip offer its Continue."""

        if self._closed or self._recheck_probe.busy:
            return
        if self._musicbrainz_recheck_job is not None and self._musicbrainz_recheck_job.run:
            return
        factory = self._window._session_factory

        def read(_progress: Any) -> tuple[str, str] | None:
            from sqlalchemy import text

            with factory() as session:
                row = session.execute(
                    text(
                        "SELECT run_id, status FROM operation_runs WHERE operation = :operation "
                        "ORDER BY submitted_at DESC LIMIT 1"
                    ),
                    {"operation": "library.musicbrainz_recheck.start"},
                ).first()
            return None if row is None else (str(row[0]), str(row[1]))

        self._recheck_probe.start("musicbrainz_recheck", read)

    @Slot(str, object)
    def _on_recheck_probe(self, _phase: str, result: object) -> None:
        if self._closed or not isinstance(result, tuple):
            return
        run_id, status = result
        if status in {"queued", "running", "paused", "cancelled", "interrupted"}:
            self.musicbrainz_recheck_job().attach(run_id)

    def switch_research_part(self) -> None:
        """A tab switch keeps each form's scope, results and the original Back target."""
        window = self._window
        workspace = window.tools_workspace
        origin = workspace._origin
        revision = window.inventory_model.inventory_revision
        unchanged = self._research_revision == revision
        self._research_revision = revision
        if workspace.pages.currentWidget() is self._musicbrainz_recheck_dialog:
            first = not window.identification_controller.research_page_opened
            lookup = window.research_workspace
            if not first and unchanged:
                lookup.resume_part(lambda: workspace.show_tool_form(lookup, origin))
            else:
                workspace.show_tool_form(lookup, origin)
            if first:
                window.identification_controller.research_page_shown()
            workspace._note_recent("research")
        else:
            page = self._musicbrainz_recheck_dialog
            if page is None:
                page = tools_open_tags._musicbrainz_recheck_page(self)
                self._musicbrainz_recheck_dialog = page
                page.open_selection(window.library_actions_controller.selected_inventory_paths())
                workspace.show_tool_form(page, origin)
            elif unchanged:
                page.resume_part(lambda: workspace.show_tool_form(page, origin))
            else:
                workspace.show_tool_form(page, origin)
            workspace._note_recent("musicbrainz_recheck")

    def open_musicbrainz_recheck(self) -> None:
        tools_open_tags.open_musicbrainz_recheck(self)

    def _musicbrainz_proposals(self, paths: object) -> None:
        window = self._window
        changed = (
            [path for path in paths if isinstance(path, Path)] if isinstance(paths, tuple) else []
        )
        window.review_queue_controller.reload_review_queue(changed_paths=changed or None)
        window.shell.mark_home_stale()

    def open_loudness_dialog(self) -> None:
        tools_open_audio.open_loudness_dialog(self)

    def shutdown(self) -> None:
        """Stop these tools at their next safe boundary when the window closes."""
        self._closed = True
        self._recheck_probe.discard()
        self._checkup_timer.stop()
        self._checkup_after_change.stop()
        self._duplicate_menu_runner.discard()
        if self._checkup_job is not None:
            self._checkup_job.shutdown()
        if self._loudness_dialog is not None:
            self._loudness_dialog.shutdown()
        if self._playlists_page is not None:
            self._playlists_page.shutdown()  # with the recipe builder inside it
        if self._musicbrainz_recheck_dialog is not None:
            self._musicbrainz_recheck_dialog.shutdown()
        if self._musicbrainz_recheck_job is not None:
            # A check running in this window's service pauses before the next track and is
            # waited for (a few seconds) before the window releases its writer lease; the
            # window's derived-writes gate already refuses its chunks, so nothing it stores
            # lands after this. One that does not end in time is recorded interrupted by the
            # next start, and Continue goes on from its saved tracks.
            self._musicbrainz_recheck_job.pause_for_close(5.0)
            self._musicbrainz_recheck_job.shutdown()
        # 0.8.62: a plugin run in this window's process pauses durably before its next batch;
        # one on the automation server follows ui/server_job_on_close (kept running by default).
        self.plugin_runs.shutdown()

        super().shutdown()

    def _search_help(self, text: str) -> None:
        """Tools found no tool for these words: look for them in Help."""

        panel = self._window.guidance.help_panel
        panel.search_box.setText(text)
        panel.open_panel()

    def open_place(self, place: Place) -> None:
        """Show a view of the window, as Back and Forward do: it starts and changes nothing."""

        restore_place(self._window, place, self._window.navigation.setCurrentRow)
        paths = place.value("paths")
        if place.workspace == Workspace.REVIEW and isinstance(paths, tuple) and paths:
            queue = self._window.review_queue_controller
            queue.show_research(
                tuple(Path(path) for path in paths), state=str(place.value("state"))
            )
            queue.reload_review_queue_in_background()

    def tool_origin(self) -> tuple[str, Callable[[], None]] | None:
        navigation = self._window.navigation
        current = navigation.currentRow()
        if current < 0 or current == Workspace.TOOLS:
            return None
        return navigation.item(current).text(), lambda: navigation.setCurrentRow(current)

    def open_for_files(self, key: str, paths: tuple[Path, ...]) -> None:
        """0.9.10: a tool's detail pane leads on to another tool for these files."""

        from beatneat.ui.selection_tools import FILE_AUDITS, for_tracks

        if not paths:
            return
        window = self._window
        origin = Workspace(window.navigation.currentRow())
        back = self.tool_origin()
        if key in FILE_AUDITS:
            window.navigation.setCurrentRow(Workspace.TOOLS)
            window.lazy_pages.ensure(Workspace.TOOLS)
            window.tools_workspace.open_tool(
                key,
                adapter=for_tracks(ADAPTERS[key], paths),
                origin=back,
                filters={"target": "selected"},
            )
        elif key == "plex_sync":
            tools_open_plex.open_plex_sync_scope(self, paths=paths)
        elif key in {"playlists", "plex_playlists"}:
            self.open_plex_playlists(paths=paths)
        elif key == "sound_workshop":
            tools_open_audio.open_sound_workshop(self, origin, named=paths)
        elif key == "split_album":
            tools_open_audio.open_split_album(self, origin, named=paths)
        elif key == "plex_sidecars" and len(paths) == 1:
            self.open_plex_sidecars_for_track(paths[0], origin=origin)
        elif key == "research":
            window.identification_controller.open_research_for_paths(paths, start=False)
        elif key == "cover_only":
            window.reviewer_decisions_controller.open_cover_tool(paths=paths, origin=origin)
        elif key == "cover_facts":
            window.open_cover_facts_dialog(named=paths)
        elif key == "genres":
            window.lazy_pages.ensure(Workspace.TOOLS)
            window.navigation.setCurrentRow(Workspace.TOOLS)
            window.tools_workspace.show_genres(origin=back).open_selection(paths)
        elif key == "musicbrainz_recheck":
            tools_open_tags.open_musicbrainz_recheck(self, named=paths)
        elif key == "changed_files":
            window.open_changed_files(named=paths)
        elif key == "look_alikes":
            window.look_alikes_controller.open_tool(named=paths)
        elif key == "integrity":
            window.open_integrity_check(named=paths)
        elif key == "decode_verify":
            window.shell.open_decode_verify(named=paths)
        elif key == "audio_leveling":
            tools_open_audio.open_audio_leveling(self, named=paths)
        elif key == "audio_trim":
            tools_open_audio.open_audio_trim(self, named=paths)
        elif key == "tempo_key":
            tools_open_audio.open_tempo_key(self, named=paths)
        elif key == "mood":
            tools_open_audio.open_mood(self, named=paths)
        elif key == "repair_files":
            self._open_scoped_audio_tool(
                key, origin=back, filters={"scope": "selected", "integrity_paths": paths}
            )
        elif key == "lossless":
            tools_open_audio.open_format_conversion(self, origin, named=paths)

    def open_duplicate_copies_tool(self) -> None:
        """Open Duplicates from the Library shortcut or Tools."""

        self._window.shell.open_workspace(Workspace.DUPLICATES)

    def _refuse_specialized_tool(
        self, action: str = "run this tool", *, retry: Callable[[], None] | None = None
    ) -> bool:
        """A tool that only this window can run: refused while it may not write, with the
        reason and (0.9.7) the question whether to switch this window to writing."""

        return self._window.writer_lease_controller.refuse_unrouted(action, retry=retry)

    def _refuse_routed_tool(
        self, action: str = "run this tool", *, retry: Callable[[], None] | None = None
    ) -> bool:
        return self._window.writer_lease_controller.refuse_without_server(action, retry=retry)

    def _tool_page_write_blocker(self, action: str, retry: Callable[[], None]) -> str | None:
        """0.9.8 (owner ruling of 0.9.7): why a step of the five-step page that writes can't
        run now. None while this window writes, or while the automation server writes (the
        step is routed there, ``_tool_workflow_service``). In a read-only window the reason
        asks, at the click, whether to switch to writing; once it writes, ``retry`` runs."""

        lease = self._window.writer_lease_controller
        if lease.tool_server_holder() is not None:
            # 0.9.13: at a click (``SameClick``) the person says who makes the change. The page's
            # own notice reads the same rule, and says nothing while the server can make it.
            return lease.server_click_reason(action, retry) if _is_click(retry) else None
        reason = lease.unrouted_tool_reason(action)
        if isinstance(reason, ReadOnlyReason):
            reason.ask = partial(lease.ask_to_write, action, retry=retry)
        return reason

    def _specialized_tool_service(self) -> Any:
        # A page may already be open when an automation server takes the writer.
        reason = self._window.writer_lease_controller.unrouted_tool_reason()
        if reason is not None:
            raise RuntimeError(reason)
        return self._window._create_ui_automation_service()

    def _page_service(self) -> ToolService:
        """0.9.8 (owner ruling): the service of the audio pages, which open in a read-only
        window: the background server's while it writes, else this window's. This window's
        reads work while it is read-only and refuses every write; each click that writes asks
        first (``_page_write_blocked``)."""

        window = self._window
        local = window._create_ui_automation_service()
        server = window.writer_lease_controller.connect_tool_server()
        if server is None:
            return local
        from beatneat.ui.tool_server_service import ToolServerService

        return ToolServerService(local, server)

    def _page_write_blocked(self, action: str, retry: Callable[[], None] | None) -> bool:
        return self._refuse_routed_tool(action, retry=retry)

    def _tool_workflow_service(self) -> ToolService:
        window = self._window
        local = window._create_ui_automation_service()
        server = window.writer_lease_controller.connect_tool_server()
        if server is None:
            reason = window.writer_lease_controller.unrouted_tool_reason()
            if reason is not None:
                raise RuntimeError(reason)
            return local
        from beatneat.ui.tool_server_service import ToolServerService

        return ToolServerService(local, server)

    def build_tools_page(self) -> QWidget:
        """Tools (0.8.9): every maintenance tool in groups; converted ones in five steps."""

        workspace = ToolsWorkspace(
            self._window._session_factory,
            self._specialized_tool_service,
            ToolsCallbacks(
                open_dialog=self.open_tool_window,
                show_help=lambda topic: self._window.guidance.show_topic(topic),
                open_plex_setup=lambda: self._window.navigation_controller.setup_open_settings(
                    "plex_enabled"
                ),
                wrote=self.after_tool_write,
                open_duplicates=self.open_duplicate_copies_tool,
                open_activity=lambda: self._window.shell.open_history(),
                search_help=self._search_help,
                add_music_folder=lambda: self._window.scan_controller.choose_folder(),
                open_deep_check_setting=lambda: (
                    self._window.navigation_controller.setup_open_settings(
                        "library_checkup_deep_schedule"
                    )
                ),
                server_writes=lambda: (
                    self._window.writer_lease_controller.tool_server_holder() is not None
                ),
                open_missing_covers=lambda: self._window.library_page.show_missing_covers(),
                play_part=self.play_trim_part,
                stop_playback=self._window._stop_playback,
                show_in_library=self.show_trim_copies,
                open_place=self.open_place,
                open_for_files=self.open_for_files,
                selected_files=lambda: (
                    self._window.library_actions_controller.selected_inventory_paths()
                ),
                review_past_removals=lambda: self._window.shell.open_duplicate_swaps(),
                register_job=self._window.register_tool_job,
                make_folder_art=lambda: FolderArtworkTool(
                    self._window.reviewer_decisions_controller.cover_only_write_blocker,
                    recursive=lambda: folder_recursive(self._window._user_settings),
                    cover_read_line=self._cover_read_line,
                    ensure_removal_location=self._window.backup_controls.ensure_removal_location,
                ),
                # 0.8.58: the check-up's refit finding opens the refit preview.
                open_refit_preview=lambda: self._window.accuracy_controller.open_refit("preview"),
            ),
            plex_enabled=lambda: bool(self._window._user_settings.plex_enabled),
            # Returning from Duplicates also refreshes the Tools directory. Keep that
            # inventory-wide count off the click even in a synchronous embedded window.
            defer_reads=lambda: (
                self._window._defer_startup_work or self._window.inventory_model.total_rows > 500
            ),
            checkup_job=self._library_checkup(),
            automatic_checkup=self._automatic_checkup_enabled,
            tool_service_factory=self._tool_workflow_service,
            read_tool_service_factory=self._window._create_ui_automation_service,
            # 0.9.8 (owner ruling): Genres opens read-only; each click that writes asks.
            genres_write_blocked=lambda action, retry: self._refuse_specialized_tool(
                action, retry=retry
            ),
            genre_order_on=lambda: self._window._user_settings.genre_hierarchy == "prefer_specific",
            audit_writes_allowed=lambda: (
                not self._window._safe_mode and self._window.database_writer_state == "ready"
            ),
            checkup_tool_enabled=lambda key: (
                key != "plex_sidecars" or self._window._user_settings.plex_music_nfo_enabled
            ),
            desktop_deep_settings=self._desktop_deep_settings,
            tool_write_blocker=self._tool_page_write_blocker,
            page_service_factory=self._page_service,
            write_blocked=self._page_write_blocked,
            # 0.8.35 (part QA): built in its place (see LazyPages.ensure).
            parent=self._window.workspace_stack,
        )
        # 0.8.34 (part SB): a group or the five-step page built after the page gets what every
        # page's widgets get (icons, hover help, the row height), and the page its track menu.
        workspace.widgets_built.connect(self._tools_widgets_built)
        workspace.list_page.selection_count = lambda: (
            self._window.library_actions_controller.inventory_selection_count()
        )
        self._window.tools_workspace = workspace
        workspace.list_page.set_inbox_waits(self._window.navigation_rail.inbox_waits)
        workspace.place_changed.connect(self._connect_tool_controls)
        self._window.navigation.currentRowChanged.connect(self._tool_return)
        if self._duplicate_counts is not None:
            workspace.show_duplicate_checkup_counts(*self._duplicate_counts)
        return workspace

    def _tool_return(self, row: int) -> None:
        if row != Workspace.TOOLS:
            return
        self._connect_tool_controls()
        workspace = self._window.tools_workspace
        shown = workspace.pages.currentWidget()
        if shown is self._plex_sync_form and self._plex_sync_form is not None:
            self._plex_sync_form.rebuild_if_needed()
        if workspace.run_page_built and shown is workspace.run_page:
            page = workspace.run_page
            if page.property("recheckAdapter") and not page.busy and page.adapter:
                key = page.property("recheckAdapter")
                page.setProperty("recheckAdapter", None)
                if (
                    key == page.adapter.key
                    and page._list_outdated
                    and not page.another_scope()
                    and not page.waiting
                    and not page.audit_run.paused
                    and not page._apply_paused()
                    and not getattr(page.adapter, "audit_uses_writer", False)
                ):
                    page.audit(refresh=False)

    def tool_defaults_changed(self, settings: UserSettings, changed: list[str]) -> None:
        from beatneat.ui.research_page import ResearchPage
        from beatneat.ui.tool_preferences import adapter_fields

        workspace = self._window.tools_workspace
        current = workspace.pages.currentWidget()
        if isinstance(current, ResearchPage) and "tool_deep_after" in changed:
            current.refresh_default()
        if self._plex_sync_form is not None and any(
            key.startswith("plex_") or key == "tool_sync_compare" for key in changed
        ):
            form = self._plex_sync_form
            form.settings_changed(
                settings.tool_sync_compare
                if "tool_sync_compare" in changed
                else form.compare_preset.currentData()
            )
        workshop = workspace._sound_workshop
        if workshop is not None:
            workshop.defaults_changed(settings, changed)
        for page in workspace.open_run_pages():
            adapter = page.adapter
            if adapter and set(changed).intersection(adapter_fields(adapter)):
                page._leave_plan()
                page._preview = None
                page._preview_service = None
                if page.busy and page._runner.phase == "audit":
                    page._rules_changed_during_check = True
                if page._audit_summary is not None:
                    page._list_outdated = True
                    # Only repeat local, read-only checks. A provider request or a
                    # paused job must wait for the person's next explicit action.
                    if (
                        current is page
                        and adapter.key
                        in {
                            "backup_compare",
                            "repair_files",
                            "credits",
                            "comment_frames",
                            "content_mismatch",
                            "folder_art",
                        }
                        and not page.busy
                    ):
                        page.setProperty("recheckAdapter", adapter.key)
                if (
                    not page.busy
                    and adapter.key == "repair_files"
                    and not getattr(adapter, "targeted", False)
                ):
                    for key in changed:
                        if key.startswith("tool_check_"):
                            box = page.option_checkbox(key.removeprefix("tool_check_"))
                            if box is not None:
                                box.setChecked(getattr(settings, key))
                page._update()
        self._connect_tool_controls()

    def _connect_tool_controls(self) -> None:
        from beatneat.ui.tool_header import ToolHeader
        from beatneat.ui.tool_preferences import FIELDS, TRIM, adapter_fields, page_key

        workspace = self._window.tools_workspace
        current = workspace.pages.currentWidget()
        if current is None:
            return
        open_field = self._window.navigation_controller.setup_open_settings
        if not workspace.run_page_built or current is not workspace.run_page:
            header = getattr(current, "header", None)
            if isinstance(header, ToolHeader):
                # The page is already known. Looking up its class via page_key
                # would load every other tool before the first playlist paint.
                if self._playlists_page is not None and current is self._playlists_page:
                    fields = FIELDS["playlists"]
                else:
                    from beatneat.ui.sound_trim import SoundTrim

                    fields = (
                        TRIM
                        if isinstance(current, SoundTrim)
                        else FIELDS.get(page_key(current), ())
                    )
                if fields:
                    header.set_settings(
                        fields,
                        self._window._user_settings,
                        open_field,
                        current=lambda key: _page_choice(current, key),
                    )
            return
        page = workspace.run_page
        if page.adapter is None:
            return
        if page._view is not None:
            fields = adapter_fields(page.adapter)
            header = page._view.shell.header

            def choice(key: str) -> object:
                if key.startswith("tool_check_"):
                    return page.option(key.removeprefix("tool_check_"))
                if key == "tool_folder_depth" and "recursive" in page._filter_widgets:
                    return "below" if page.filter_value("recursive") else "here"
                return None

            header.set_settings(fields, self._window._user_settings, open_field, current=choice)
        self.suggest_for(page)

    @staticmethod
    def suggest_for(page: ToolRunPage) -> None:
        """The library's folders and artists for a page's filters, in Tools and in Activity."""
        from PySide6.QtWidgets import QLineEdit

        from beatneat.ui.local_lookups import suggest

        if page.adapter is None:
            return
        for spec in getattr(page.adapter, "filters", ()):
            edit = page._filter_widgets.get(spec.key)
            if isinstance(edit, QLineEdit):
                if spec.browse == "folder":
                    suggest(edit, "folder")
                elif (page.adapter.key, spec.key) in {
                    ("artist_names", "query"),
                    ("missing_albums", "artist"),
                }:
                    suggest(edit, "artist")

    def _tools_widgets_built(self, root: object) -> None:
        if isinstance(root, QWidget):
            self._window.lazy_pages.finish(root)
            self._window.track_menu_controller.install()
        job = getattr(root, "job", None)
        if isinstance(job, WindowJob):
            self._window.register_tool_job(job)

    def open_tool(self, key: str) -> None:
        """Open one tool as Tools opens it (0.8.10: Library > More's entries): its
        five-step page in Tools, or today's window or action (``_open_tool_window``)."""

        from beatneat.ui.selection_tools import FILE_AUDITS

        window = self._window
        if key in FILE_AUDITS and (
            paths := window.library_actions_controller.selected_inventory_paths()
        ):
            self.open_for_files(key, paths)
            return
        # 0.9.8: opened from another workspace (Library > More), Back returns there (it went to
        # the Tools list).
        current = window.navigation.currentRow()
        origin = None
        if 0 <= current < window.navigation.count() and current != Workspace.TOOLS:
            name = window.navigation.item(current).text()
            origin = (name, lambda: window.navigation.setCurrentRow(current))
        window.navigation.setCurrentRow(Workspace.TOOLS)
        # 0.8.x: Tools is built when first opened (the rail may not have moved: unsaved Settings).
        window.lazy_pages.ensure(Workspace.TOOLS)
        window.tools_workspace.open_tool(
            key, filters=self._selection_filters(resolve_tool(key)[0]), origin=origin
        )

    def _selection_filters(self, key: str) -> dict[str, str]:
        """An artist is a search hint only. File audits never inherit a folder."""
        if key not in {"artist_names", "album_duplicates"}:
            return {}
        artist = self.selected_artist()
        filter_key = "query" if key == "artist_names" else "artists"
        return {filter_key: artist} if artist else {}

    def selected_artist(self) -> str:
        """0.8.61: the first selected Library track's album artist, else its artist (the first
        of several). A compilation's album artist (a Various Artists name) is not one artist, so
        its track artist is used."""

        from beatneat.domain.various_artists import is_various_artists_name

        record = self._window.library_actions_controller.first_selected_inventory_record()
        if record is None:
            return ""
        album_artist = (record.album_artist or "").split(";")[0].strip()
        if album_artist and not is_various_artists_name(album_artist):
            return album_artist
        artist = (record.artist or "").split(";")[0].strip()
        return "" if is_various_artists_name(artist) else artist

    def open_missing_albums(self, artist: str, origin: Workspace = Workspace.LIBRARY) -> None:
        tools_open_tags.open_missing_albums(self, artist, origin)

    def show_sample(self) -> Callable[[], None] | None:
        """The tour's "tool-run" example (0.8.9): a tool's five steps, on the Tools page (built
        first when it was not opened yet, 0.8.x)."""

        self._window.lazy_pages.ensure(Workspace.TOOLS)
        return self._window.tools_workspace.show_sample()

    def open_format_conversion_from_library(self) -> None:
        self.open_format_conversion(Workspace.LIBRARY)

    def open_look_alikes(self) -> None:
        tools_open_audio.open_look_alikes(self)

    def open_format_conversion(self, origin: Workspace = Workspace.TOOLS) -> None:
        # 0.9.8 (owner ruling): it opens read-only too; its preview and writes ask.
        tools_open_audio.open_format_conversion(self, origin)

    def _selected_audio_scope(self) -> tuple[tuple[Path, ...], int]:
        selection = self._window.library_actions_controller
        count = selection.inventory_selection_count()
        paths = selection.selected_inventory_paths()
        return paths, count

    def show_tool_form(self, page: ToolFormPage | ToolShell) -> None:
        """Open an in-workspace tool and return to its original workspace on Back."""

        window = self._window
        current = window.navigation.currentRow()
        origin = None
        if 0 <= current < window.navigation.count() and current != Workspace.TOOLS:
            name = window.navigation.item(current).text()
            origin = (name, lambda: window.navigation.setCurrentRow(current))
        window.navigation.setCurrentRow(Workspace.TOOLS)
        window.lazy_pages.ensure(Workspace.TOOLS)
        window.tools_workspace.show_tool_form(page, origin)

    def open_scoped_audio_tool_from_library(self, key: str) -> None:
        """0.8.64: a Tools page over the Library's selection, opened from Library > More (Repair
        MP4 containers…): the same page Tools > Audio files opens, and Back returns to
        Library."""

        window = self._window
        self.open_tool_window(
            key,
            origin=("Library", lambda: window.navigation.setCurrentRow(Workspace.LIBRARY)),
        )

    def _open_scoped_audio_tool(
        self,
        key: str,
        *,
        origin: tuple[str, Callable[[], None]] | None = None,
        filters: Mapping[str, Any] | None = None,
    ) -> None:
        """0.9.8 (owner ruling): the integrity audit and the repairs open in a read-only window
        too. Their Check (it records findings, or a repair's preview) and Apply ask whether to
        switch this window to writing, at the click, when nothing else can make the change."""

        window = self._window
        route = _ScopedRoute(window.writer_lease_controller)

        def service() -> ToolService:
            return route.current.service(window._create_ui_automation_service())

        adapter, start = tools_open_audio.scoped_audio_tool(
            self, key, route, service, filters=filters or {}, from_library=origin is not None
        )
        window.navigation.setCurrentRow(Workspace.TOOLS)
        window.lazy_pages.ensure(Workspace.TOOLS)
        window.tools_workspace.open_tool(key, adapter=adapter, origin=origin, filters=start or None)

    def _audio_repair_write_blocker(self, route: ToolWriteRoute) -> str | None:
        """Recheck the desktop writer just before confirming and applying a repair."""
        window = self._window
        if reason := window.track_menu_controller.server_change_blocker("files"):
            return window.writer_lease_controller.read_only_reason_for("repair files") or reason
        if window._has_active_job():
            return "Wait for the running job before repairing or restoring files."
        refusal: list[str] = []
        route.allows_apply(refusal.append)
        return refusal[0] if refusal else None

    def open_tool_window(
        self, key: str, *, origin: tuple[str, Callable[[], None]] | None = None
    ) -> None:
        """Open a tool with its own scope or controls, or follow a workspace shortcut. 0.9.9:
        the key of a tool that became part of another opens that one, at its scope.

        0.9.10: the one place where such a key and its starting filters are resolved, whatever
        the tool is: on the shared page, over Library's selection, or with a page of its own."""

        asked = key
        key, filters = resolve_tool(asked)
        start: dict[str, Any] = {}
        if filters:
            start["filters"] = filters
        if origin is not None:
            start["origin"] = origin
        if key in SCOPED_AUDIO_TOOLS:
            self._open_scoped_audio_tool(key, **start)
            return
        if key in ADAPTERS:
            window = self._window
            window.navigation.setCurrentRow(Workspace.TOOLS)
            window.lazy_pages.ensure(Workspace.TOOLS)
            window.tools_workspace.open_tool(key, **start)
            return
        opener = OPENERS.get(key)
        if opener is None:
            return
        if (
            key in {"cover_only", "decode_verify"}
            # Opening changes nothing: with a server that writes, the button asks.
            and self._window.writer_lease_controller.tool_server_holder() is None
            and self._refuse_specialized_tool(
                retry=lambda: self.open_tool_window(asked, origin=origin)
            )
        ):
            return
        hint = self._window._SELECTION_TOOLS.get(key)
        if hint is not None:
            # These act on the Library's selection: they run where their results show.
            self._window.navigation.setCurrentRow(Workspace.LIBRARY)
            if not self._window.library_actions_controller.inventory_selection_count():
                self._window.status_label.setText(hint)
                return
        opener(self, **start)

    def open_plex_sync_scope(self) -> None:
        tools_open_plex.open_plex_sync_scope(self)

    def open_plex_playlists(
        self, *, paths: tuple[Path, ...] | None = None, origin: Workspace | None = None
    ) -> None:
        tools_open_plex.open_plex_playlists(self, paths=paths, origin=origin)

    def open_plex_sidecars(self) -> None:
        tools_open_plex.open_plex_sidecars(self)

    def open_plex_sidecars_for_track(self, path: Path, *, origin: Workspace | None = None) -> None:
        tools_open_plex.open_plex_sidecars_for_track(self, path, origin=origin)

    def open_media_servers(self, *, receipt_id: str | None = None) -> None:
        tools_open_plex.open_media_servers(self, receipt_id=receipt_id)

    def open_kodi_library(self) -> None:
        tools_open_plex.open_kodi_library(self)

    def open_kodi_album_covers(self) -> None:
        tools_open_plex.open_kodi_album_covers(self)

    def open_kodi_playlists(self) -> None:
        tools_open_plex.open_kodi_playlists(self)

    def open_jriver_playlists(self) -> None:
        tools_open_plex.open_jriver_playlists(self)

    def open_media_server_settings(self) -> None:
        tools_open_plex.open_media_server_settings(self)

    def open_audio_leveling_from_library(self) -> None:
        self.open_audio_leveling(Workspace.LIBRARY)

    def open_audio_leveling(
        self, origin: Workspace = Workspace.TOOLS, *, method: str | None = None
    ) -> None:
        tools_open_audio.open_audio_leveling(self, origin, method=method)

    def open_audio_trim(self) -> None:
        tools_open_audio.open_audio_trim(self)

    def play_trim_part(self, path: Path, start_seconds: float, seconds: float) -> None:
        """Play what a trim would remove, or how the song starts or ends then."""

        self._window._playback_surface = "trim"
        self._window._desktop_playback().play_part(path, start_seconds, seconds)

    def show_trim_copies(self, paths: Sequence[Path], label: str) -> None:
        """A song and its clean copy side by side in Library, where either can be kept."""

        self._window.navigation.setCurrentRow(Workspace.LIBRARY)
        self._window.library_page.show_tracks_in_library(tuple(paths), label, source="Tools")

    def open_tempo_key_from_library(self) -> None:
        self.open_tempo_key(Workspace.LIBRARY)

    def open_tempo_key(self, origin: Workspace = Workspace.TOOLS) -> None:
        tools_open_audio.open_tempo_key(self, origin)

    def open_tempo_key_run(self, run_id: str) -> None:
        tools_open_audio.open_tempo_key_run(self, run_id)

    def after_tool_write(self, _key: str) -> None:
        """A tool of Tools (or Activity's Undo of a tool's write) wrote or undid files: Library,
        Review, Home and Activity follow, and the window's own Undo receipts are read again
        (the tool's transaction is now the newest of its journal)."""

        if _key == "cover_only":
            self._window.reviewer_decisions_controller.on_cover_only_changed(None)
        else:
            self._window.library_page.reload_after_tool_write()
            self._window.review_queue_controller.reload_review_queue()
        self._window.shell.mark_home_stale()
        self._window.activity_controller.mark_stale()
        if self._window._defer_startup_work:
            if not self._window._undo_restore_runner.busy:
                self._window._restore_restart_safe_undo_in_background()
        else:
            self._window._restore_restart_safe_artwork_undo()
            self._window._restore_restart_safe_file_undo()
            self._window._restore_restart_safe_bulk_file_undo()

    def conversion_failed_in_activity(self, operation: str, reason: str) -> None:
        if self._window.lazy_pages.is_built(Workspace.TOOLS):
            self._window.tools_workspace.conversion_failed_in_activity(operation, reason)

    def undone_in_activity(self, operations: Collection[str]) -> None:
        """0.9.9: a tool page that wrote these changes does not offer their Undo a second time."""

        if self._window.lazy_pages.is_built(Workspace.TOOLS):
            self._window.tools_workspace.undone_elsewhere(operations)


def _page_choice(page: QWidget, field: str) -> object:
    if field == "tool_deep_after":
        from beatneat.ui.research_page import ResearchPage

        if isinstance(page, ResearchPage):
            return page.deep_box.isChecked()
    elif field == "tool_sync_compare":
        from beatneat.ui.plex_sync_form import PlexSyncForm

        if isinstance(page, PlexSyncForm):
            return page.compare_preset.currentData()
    elif field.startswith("audio_leveling_"):
        from beatneat.ui.leveling_workbench import LevelingWorkbench

        if isinstance(page, LevelingWorkbench):
            return page.choices.options().get(field.removeprefix("audio_leveling_"))
    return None
