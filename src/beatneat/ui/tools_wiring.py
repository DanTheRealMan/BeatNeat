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

from beatneat.ui import tools_open_audio, tools_open_plex, tools_open_tags
from beatneat.ui.action_availability import ReadOnlyReason
from beatneat.ui.checkup_job import CheckupJob
from beatneat.ui.navigation_history import Place
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.navigation_places import restore_place
from beatneat.ui.plugin_run_dialog import PluginRunWiring
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.tool_adapters_audio_repairs import (
    MAX_AUDIO_TOOL_TRACKS,
    AudioIntegrityTool,
    AudioRepairTool,
)
from beatneat.ui.tool_adapters_folder_art import FolderArtworkTool
from beatneat.ui.tool_catalog import TOOLS_BY_KEY, resolve_tool
from beatneat.ui.tool_server_service import ToolWriteRoute
from beatneat.ui.tools_open_audio import AUDIO_OPENERS
from beatneat.ui.tools_open_plex import PLEX_OPENERS
from beatneat.ui.tools_open_tags import TAG_OPENERS
from beatneat.ui.tools_workspace import ToolsCallbacks, ToolsWorkspace
from beatneat.ui.window_controller import WindowController
from beatneat.ui.window_jobs import WindowJob

# The idle refresh starts an automatic check-up at most this often; opening Tools and a finished
# scan still ask for one at once.
IDLE_CHECKUP_SPACING_SECONDS: Final = 600

if TYPE_CHECKING:
    from beatneat.config import UserSettings
    from beatneat.ui.genres_page import GenresPage
    from beatneat.ui.loudness_dialog import LoudnessDialog
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.musicbrainz_recheck_dialog import MusicBrainzRecheckDialog
    from beatneat.ui.operation_run_job import OperationRunJob
    from beatneat.ui.plex_playlists_dialog import PlexPlaylistsDialog
    from beatneat.ui.plex_sync_form import PlexSyncForm
    from beatneat.ui.tool_form_page import ToolFormPage
    from beatneat.ui.tool_run import ToolAdapter
    from beatneat.ui.tool_server_service import ToolService
    from beatneat.ui.tool_shell import ToolShell
    from beatneat.ui.writer_lease_controller import WriterLeaseController


_SCOPED_AUDIO_TOOLS: Final = frozenset(
    {"integrity", "final_frames", "duration_header", "flac_rebuild", "mp4_container"}
)

# 0.9.7: Fingerprint look-alikes, Read cover facts, Loudness tags, Check matched tracks against
# MusicBrainz and Research used to refuse to open while another program wrote (a status-bar line
# only). They open read-only now (their results show); only a button that writes waits, and asks
# whether to switch this window to writing (``WriterLeaseController.ask_to_write``).


# What each key of Tools opens when it is not on the shared tool page (0.9.9: one file a group).
OPENERS: Final[dict[str, Callable[[ToolsWiring], object]]] = {
    **PLEX_OPENERS,
    **TAG_OPENERS,
    **AUDIO_OPENERS,
}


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
        self._plex_sync_form: PlexSyncForm | None = None
        self._playlists_dialog: PlexPlaylistsDialog | None = None
        self._playlists_page: ToolFormPage | None = None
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
                int(comparison["matching"])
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
            self._checkup_after_change.start(25)

    def _run_requested_checkup(self) -> None:
        if not self._automatic_checkup_enabled():
            return
        if self._window._has_active_job():
            # A scan may have handed off to automatic identification. Try when it is idle.
            self._checkup_after_change.start(1_000)
            return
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

    def open_folder_art(self) -> None:
        tools_open_tags.open_folder_art(self)

    def open_folder_art_for(
        self, folder: Path | None, *, origin: str = "Library", recursive: bool = False
    ) -> None:
        tools_open_tags.open_folder_art_for(self, folder, origin=origin, recursive=recursive)

    _loudness_dialog: LoudnessDialog | None = None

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
        if self._playlists_dialog is not None:
            self._playlists_dialog.shutdown()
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
            return None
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
                review_past_removals=lambda: self._window.shell.open_duplicate_swaps(),
                register_job=self._window.register_tool_job,
                make_folder_art=lambda: FolderArtworkTool(
                    self._window.reviewer_decisions_controller.cover_only_write_blocker,
                    ensure_removal_location=self._window.backup_controls.ensure_removal_location,
                ),
                # 0.8.58: the check-up's refit finding opens the refit preview.
                open_refit_preview=lambda: self._window.accuracy_controller.open_refit("preview"),
            ),
            plex_enabled=lambda: bool(self._window._user_settings.plex_enabled),
            defer_reads=lambda: bool(self._window._defer_startup_work),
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
        self._window.tools_workspace = workspace
        if self._duplicate_counts is not None:
            workspace.show_duplicate_checkup_counts(*self._duplicate_counts)
        return workspace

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

        window = self._window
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
        """0.8.36 (6A): what Library's selection puts in a tool's filters, as the retired
        windows opened: Artist names finds the selected track's artist, Release IDs audits its
        folder, Duplicate albums (0.8.37) audits its artist (Credits opened unfiltered and still
        does)."""

        if key not in {"artist_names", "release_ids", "album_duplicates"}:
            return {}
        record = self._window.library_actions_controller.first_selected_inventory_record()
        if record is None:
            return {}
        if key in {"artist_names", "album_duplicates"}:
            # 0.8.37: Duplicate albums audits the selected track's artist, as its window opened.
            artist = (record.album_artist or record.artist or "").split(";")[0].strip()
            filter_key = "query" if key == "artist_names" else "artists"
            return {filter_key: artist} if artist else {}
        return {"folder": str(Path(record.path).parent)}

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
        from beatneat.automation.format_conversion_operations import MAX_EXPLICIT_SCOPE_TRACKS

        selection = self._window.library_actions_controller
        count = selection.inventory_selection_count()
        paths = selection.selected_inventory_paths() if count <= MAX_EXPLICIT_SCOPE_TRACKS else ()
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
        self._open_scoped_audio_tool(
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

        selection = window.library_actions_controller
        count = selection.inventory_selection_count()
        paths = (
            tuple(selection.selected_inventory_paths()) if count <= MAX_AUDIO_TOOL_TRACKS else ()
        )
        adapter: ToolAdapter = (
            AudioIntegrityTool(
                paths,
                count,
                service_factory=service,
                audit_blocker=lambda: self._scoped_audit_blocker(route, "check audio"),
            )
            if key == "integrity"
            else AudioRepairTool(
                key,
                TOOLS_BY_KEY[key].name,
                paths,
                count,
                service_factory=service,
                blocker=lambda: self._audio_repair_write_blocker(route.current),
                audit_blocker=lambda: self._scoped_audit_blocker(route, "check files to repair"),
            )
        )
        window.navigation.setCurrentRow(Workspace.TOOLS)
        window.lazy_pages.ensure(Workspace.TOOLS)
        window.tools_workspace.open_tool(
            key, adapter=adapter, origin=origin, filters=filters or None
        )

    def _scoped_audit_blocker(self, route: _ScopedRoute, action: str) -> str | None:
        """Why the Check of an integrity audit or a repair may not start (it stores what it
        finds). When it may, the writer it uses is taken now: its preview and Apply use the
        same one."""

        window = self._window
        if window._has_active_job():
            return "Wait for the running job before checking audio."
        reason = window.track_menu_controller.server_change_blocker("records")
        if reason is None:
            route.restart()
            return None
        return window.writer_lease_controller.read_only_reason_for(action) or reason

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

    def open_tool_window(self, key: str) -> None:
        """Open a tool with its own scope or controls, or follow a workspace shortcut. 0.9.9:
        the key of a tool that became part of another opens that one, at its scope."""

        key, filters = resolve_tool(key)
        if key in _SCOPED_AUDIO_TOOLS:
            self._open_scoped_audio_tool(key, filters=filters)
            return
        opener = OPENERS.get(key)
        if opener is None:
            return
        if key in {"cover_only", "decode_verify"} and self._refuse_routed_tool(
            retry=lambda: self.open_tool_window(key)
        ):
            return
        hint = self._window._SELECTION_TOOLS.get(key)
        if hint is not None:
            # These act on the Library's selection: they run where their results show.
            self._window.navigation.setCurrentRow(Workspace.LIBRARY)
            if not self._window.library_actions_controller.inventory_selection_count():
                self._window.status_label.setText(hint)
                return
        opener(self)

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

    def open_tempo_key(self, origin: Workspace = Workspace.TOOLS, *, mood: bool = False) -> None:
        tools_open_audio.open_tempo_key(self, origin, mood=mood)

    def open_tempo_key_run(self, run_id: str) -> None:
        tools_open_audio.open_tempo_key_run(self, run_id)

    def open_mood_review_preview(self, path: Path, sha256: str) -> None:
        tools_open_audio.open_mood_review_preview(self, path, sha256)

    def after_tool_write(self, _key: str) -> None:
        """A tool of Tools (or Activity's Undo of a tool's write) wrote or undid files: Library,
        Review, Home and Activity follow, and the window's own Undo receipts are read again
        (the tool's transaction is now the newest of its journal)."""

        if _key == "cover_only":
            self._window.reviewer_decisions_controller.on_cover_only_changed(None)
        else:
            self._window.inventory_model.reload()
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

    def undone_in_activity(self, operations: Collection[str]) -> None:
        """0.9.9: a tool page that wrote these changes does not offer their Undo a second time."""

        if self._window.lazy_pages.is_built(Workspace.TOOLS):
            self._window.tools_workspace.undone_elsewhere(operations)
