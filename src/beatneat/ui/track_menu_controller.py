"""The right-click menu of every track list in the window (0.8.21).

``TrackMenuController`` gives each list of tracks the one menu ``ui/track_context_menu.py``
builds, and says what each list's menu holds for its selection:

* **Library's tracks** (``library``): every action of the selection bar and More that acts on
  the selected tracks, mirrored (the same button's ``click()``), plus Open the containing folder,
  Copy the path, a Library-scoped Rename and Show in Activity. The library-wide tools (Release
  IDs, Credits, Artist name spellings, Comment frames, the Plex tools, Folder artwork, the
  duplicate copies tool, Convert WAV and SHN, Plex setup) stay in More only;
* **Review's queue** (``review``): the decision row's, Approve's and More's actions on the
  selection, mirrored, the cover actions of the proposal, and the selection's Play, folder,
  Library and Plex routes (the whole queue's rechecks and the last change's Undo stay in More);
* **the Albums view** (``albums``: the grid and the list; ``albumDetails``: the details panel's
  tracks): the selection bar's and the details panel's album actions, which act on the albums'
  tracks;
* **Duplicates** (``duplicateGroups``, ``duplicateCopy``, ``lookAlikes``): the group's and the
  copy's actions;
* **a tool's results** (``toolRun``, and the full tool windows: ``toolWindow``): the rows' files
  and the row's values;
* **Activity** (``activity``): a row's tracks and its Undo or Revoke.

It changes nothing itself: every item runs an existing handler. While the window may not write
(``database_writer_state``) actions that need the desktop writer are disabled with their reason.
A supported action can use the verified local API writer. Safe Mode still protects files.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import replace
from functools import partial
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final

import shiboken6
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QAbstractButton, QAbstractItemView, QWidget

from beatneat.domain.pipeline import IdentificationState, ReviewState
from beatneat.ui.action_availability import read_only_reason, waits_for
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.track_context_menu import (
    Changes,
    TrackGroup,
    TrackMenuInstaller,
    TrackMenuItem,
    TrackMenuSpec,
    common_folder,
    counted,
    install_track_menu,
    mirror,
    tracks_word,
)
from beatneat.ui.window_controller import WindowController

if TYPE_CHECKING:
    from beatneat.application.activity_feed import ActivityEntry
    from beatneat.ui.activity_workspace import ActivityRow
    from beatneat.ui.duplicates_workspace import CopyCard
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.tool_run import ToolRunPage
    from beatneat.ui.track_server_runs import TrackServerRuns
    from beatneat.ui.window_jobs import WindowJob

READ_ONLY_REASON: Final = read_only_reason(
    "change files or records", holder="another BeatNeat process"
)
RECOVERING_REASON: Final = (
    "Startup recovery is running: changes wait until it has finished. Try again in a moment."
)
RECOVERY_FAILED_REASON: Final = (
    "Read-only: startup recovery failed, so this window changes nothing. Close BeatNeat and "
    "start it again."
)
SAFE_MODE_REASON: Final = "Safe Mode: files are not changed."
# Show in Library lists at most this many tracks (the Albums view's Show tracks does the same).
MAX_SHOWN_TRACKS: Final = 500
_REFRESH_RECEIPT_JOURNALS: Final = frozenset(
    {
        "file",
        "bulk",
        "filename",
        "artwork",
        "recovery",
        "lossless_conversion",
        "audio_repair",
        "lossless_audio_repair",
    }
)

PLAY = TrackGroup.PLAY_SHOW
IDENTIFY = TrackGroup.IDENTIFY
TAGS = TrackGroup.REVIEW_TAGS
COVERS = TrackGroup.COVERS
FILES = TrackGroup.FILES
PLEX = TrackGroup.PLEX
AUDIO = TrackGroup.AUDIO
UNDO = TrackGroup.UNDO


class TrackMenuController(WindowController):
    """Gives every track list the right-click menu and says what it holds."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        # The installed menus by list (tests and the screenshots open them).
        self.installers: dict[str, TrackMenuInstaller] = {}
        self._server_runs: TrackServerRuns | None = None

    # -- installing --------------------------------------------------------------------------

    def install(self) -> None:
        """Give the window's lists their menu (once the pages are built).

        0.8.x (faster start-up): called again when a page is built on first open (Duplicates,
        Tools); a list that has its menu already keeps it."""

        window = self._window
        if "library" in self.installers:
            self._install_lazy_pages()
            return
        # 0.8.62: a track-menu server job an earlier session paused shows paused again.
        self.restore_paused_server_run()
        self._install("library", window.library_page.inventory_table, self.library_menu)
        self._install("review", window.review_page.review_table, self.review_menu)
        # Review's Damaged sources and Decisions tabs list tracks too.
        damaged = window.review_page.damaged_sources_panel
        self.installers["damagedSources"] = self.attach_paths_view(
            "damagedSources",
            damaged.table,
            lambda: [path] if (path := damaged.selected_path()) is not None else [],
            source="Review",
        )
        decisions = window.review_page.reviewer_decisions_view
        self.installers["decisions"] = self.attach_paths_view(
            "decisions",
            decisions.table,
            lambda: [str(item["path"]) for item in decisions.selected_items() if item.get("path")],
            source="Review",
        )
        albums = getattr(window, "albums_view", None)
        if albums is not None:
            self._install("albums", albums.grid, self.albums_menu)
            self._install("albumsList", albums.table, self.albums_menu)
            self._install("albumDetails", albums.details.tracks_host, self.album_details_menu)
        activity = getattr(window, "activity_workspace", None)
        if activity is not None:
            activity.row_menu_hook = self.attach_activity_row
        self._install_lazy_pages()

    def _install_lazy_pages(self) -> None:
        """The lists of the pages built on first open (ui/lazy_pages.py), once each is built."""

        window = self._window
        duplicates = getattr(window, "duplicates_workspace", None)
        if duplicates is not None and "duplicateGroups" not in self.installers:
            self._install("duplicateGroups", duplicates.group_list, self.duplicate_group_menu)
            duplicates.comparison.card_menu_hook = self.attach_copy_card
        look_alikes = getattr(duplicates, "look_alikes", None)
        if look_alikes is not None and "lookAlikes" not in self.installers:
            self._install("lookAlikes", look_alikes.duplicate_member_table, self.look_alikes_menu)
        tools = getattr(window, "tools_workspace", None)
        # 0.8.34 (part SB): the five-step page is built when the first tool opens; its menu is
        # attached then (Tools calls ``install`` again).
        if (
            tools is not None
            and getattr(tools, "run_page_built", True)
            and "toolRun" not in self.installers
        ):
            self.attach_tool_run(tools.run_page)

    def _install(
        self, name: str, widget: QWidget, provider: Callable[[], TrackMenuSpec | None]
    ) -> TrackMenuInstaller:
        installer = install_track_menu(
            widget, provider, blocker=self.change_blocker, status=self._status
        )
        self.installers[name] = installer
        return installer

    def attach_paths_view(
        self,
        name: str,
        view: QAbstractItemView,
        paths: Callable[[], Sequence[Path | str]],
        *,
        source: str = "Tools",
    ) -> TrackMenuInstaller:
        """A list whose rows name files and whose own actions sit in its window (a tool's
        window): its menu plays and shows the selected rows' files."""

        def provider() -> TrackMenuSpec | None:
            chosen = tuple(Path(path) for path in paths() if str(path))
            if not chosen:
                return None
            return TrackMenuSpec(name, len(chosen), self.path_items(chosen, source=source))

        return install_track_menu(view, provider, blocker=self.change_blocker, status=self._status)

    def attach_dialog(self, dialog: QWidget) -> None:
        """A tool's full window: its results table, when its rows name files."""

        table = getattr(dialog, "table", None)
        paths = getattr(dialog, "selected_track_paths", None)
        if isinstance(table, QAbstractItemView) and callable(paths):
            self.attach_paths_view("toolWindow", table, paths)

    # -- what may change -----------------------------------------------------------------------

    def change_blocker(self, changes: Changes) -> str | None:
        """Why an item that changes ``changes`` may not run now (``None``: it may)."""

        state = self._window.database_writer_state
        if state == "read_only":
            action = "change files" if changes == "files" else "change records"
            return self._window.writer_lease_controller.read_only_change_reason(action)
        if state == "recovering":
            return RECOVERING_REASON
        if state == "recovery_failed":
            return RECOVERY_FAILED_REASON
        if changes == "files" and self._window._safe_mode:
            return SAFE_MODE_REASON
        return None

    def server_change_blocker(self, changes: Changes) -> str | None:
        """A routed action may delegate without making the desktop writable."""

        if self._window.writer_lease_controller.tool_server_connected():
            return None
        return self.change_blocker(changes)

    def _server_item(
        self, item: TrackMenuItem | None, *, server_tooltip: str = ""
    ) -> TrackMenuItem | None:
        if item is None:
            return None
        tooltip = self._server_tooltip(item, server_tooltip)
        return replace(item, writer_blocker=self.server_change_blocker, tooltip=tooltip)

    def _server_tooltip(self, item: TrackMenuItem, text: str) -> str:
        if text and item.enabled and self._window.writer_lease_controller.tool_server_connected():
            return text
        return item.tooltip

    def _desktop_only_item(
        self, item: TrackMenuItem | None, server_reason: str
    ) -> TrackMenuItem | None:
        def blocker(changes: Changes) -> str | None:
            if self._window.writer_lease_controller.tool_server_connected():
                return server_reason
            return self.change_blocker(changes)

        return replace(item, writer_blocker=blocker) if item else None

    def _review_approval_item(self, item: TrackMenuItem | None, count: int) -> TrackMenuItem | None:
        def blocker(changes: Changes) -> str | None:
            if self._window.writer_lease_controller.tool_server_connected():
                approvals = self._window.review_approvals_controller
                return approvals.selected_approval_server_blocker(count)
            return self.change_blocker(changes)

        if item is None:
            return None
        tooltip = self._server_tooltip(item, "Save this exact approval on the automation server.")
        return replace(item, writer_blocker=blocker, tooltip=tooltip)

    def _combined_server_approval_item(
        self, item: TrackMenuItem | None, count: int
    ) -> TrackMenuItem | None:
        if item is None:
            return None

        def blocker(changes: Changes) -> str | None:
            if self._window.writer_lease_controller.tool_server_connected():
                return self._window.review_approvals_controller.combined_approval_server_blocker(
                    count
                )
            return self.change_blocker(changes)

        return replace(
            item,
            writer_blocker=blocker,
            tooltip=self._server_tooltip(item, "Confirm Approval, then review and confirm Apply."),
        )

    def _single_server_decision_item(
        self, item: TrackMenuItem | None, count: int, verb: str
    ) -> TrackMenuItem | None:
        def blocker(changes: Changes) -> str | None:
            if self._window.writer_lease_controller.tool_server_connected():
                if count == 1:
                    return None
                return "The server records one proposal per request. " + read_only_reason(
                    f"{verb} several together"
                )
            return self.change_blocker(changes)

        if item is None:
            return None
        tooltip = self._server_tooltip(
            item, "Keep the current file and return this proposal to unresolved."
        )
        return replace(item, writer_blocker=blocker, tooltip=tooltip)

    def run_selected_on_server(self, operation: str, paths: tuple[Path, ...]) -> bool:
        """Handle a selected-track job if the desktop currently has a read-only writer."""

        if self._window.database_writer_state == "ready":
            return False
        if reason := self.server_change_blocker("records"):
            self._status(reason)
            return True
        if self._server_runs is None:
            from beatneat.ui.track_server_runs import TrackServerRuns

            self._server_runs = TrackServerRuns(self._window)
        self._server_runs.start(operation, paths)
        return True

    def restore_paused_server_run(self) -> None:
        """0.8.62: a track-menu server job an earlier session paused (kept on disk) shows
        paused again, in the track menu and the activity strip (a file stat when none is)."""

        from beatneat.ui.durable_job import checkpoint_store
        from beatneat.ui.track_server_runs import JOB_KEY, SHELF_PREFIX, TrackServerRuns

        store = checkpoint_store(self._window)
        # 0.8.62 (round 3): the shelved paused jobs count too (a file listing when none is).
        kept = store.load(JOB_KEY) is not None or any(
            key.startswith(SHELF_PREFIX) for key in store.jobs()
        )
        if self._server_runs is not None or not kept:
            return
        self._server_runs = TrackServerRuns(self._window)
        self._server_runs.restore()
        paused = self._server_runs.paused_runs()
        if len(paused) == 1:
            job, saved = paused[0]
            self._status(
                f"{job.label} paused on the automation server · "
                f"{saved.done:,} of {saved.total:,} tracks done · the track menu continues it"
            )
        elif paused:
            self._status(
                f"{len(paused):,} track-menu jobs paused on the automation server · the track "
                "menu continues them"
            )

    def paused_server_job_item(self) -> TrackMenuItem | None:
        """0.8.62: Continue (or Start over) the front track-menu job paused on the automation
        server, also after a restart; nothing when none is paused."""

        items = self.paused_server_job_items()
        return items[0] if items else None

    def paused_server_job_items(self) -> list[TrackMenuItem]:
        """0.8.62 (round 3): every paused track-menu job this window knows, newest first, as
        Home's Running and next lists them: a Continue (or Start over) and a Cancel for each."""

        runs = self._server_runs
        if runs is None:
            return []
        items: list[TrackMenuItem] = []
        for index, (job, saved) in enumerate(runs.paused_runs()):
            suffix = "" if index == 0 else f"_{index + 1}"
            label = (job.label or "the paused job").lower()
            counts = f"({saved.done:,} of {saved.total:,} tracks)"
            items.append(
                TrackMenuItem(
                    key=f"continue_server_job{suffix}",
                    group=IDENTIFY,
                    text=f"Continue {label} {counts}…",
                    # The window writes nothing itself: the automation server runs the job.
                    trigger=partial(runs.offer_job, job),
                    tooltip=(
                        "Paused on the automation server. Continue goes on from where it "
                        "paused, or Start over cancels it and starts again."
                    ),
                )
            )
            items.append(
                TrackMenuItem(
                    key=f"cancel_server_job{suffix}",
                    group=IDENTIFY,
                    text=f"Cancel {label} {counts}…",
                    trigger=partial(self._cancel_paused_server_job, job),
                    tooltip=(
                        "Cancel the paused job on the automation server: its progress is "
                        "discarded. It asks first."
                    ),
                )
            )
        return items

    def _cancel_paused_server_job(self, job: WindowJob[Any]) -> None:
        """Cancel asks first, then cancels the paused job's run on the automation server."""

        from beatneat.ui.job_choices import confirm_job_cancel

        if job.can_cancel() and confirm_job_cancel(self._window, job):
            job.cancel()

    def shutdown(self) -> None:
        if self._server_runs is not None:
            self._server_runs.shutdown()

    def _review_apply_item(self, item: TrackMenuItem | None) -> TrackMenuItem | None:
        def blocker(changes: Changes) -> str | None:
            if self._window.writer_lease_controller.tool_server_connected():
                return self._window.review_apply_controller.server_apply_blocker()
            return self.change_blocker(changes)

        return replace(item, writer_blocker=blocker) if item else None

    def _status(self, text: str) -> None:
        self._window.status_label.setText(text)

    # -- items every list shares ---------------------------------------------------------------

    def play_item(self, paths: Sequence[Path], *, surface: str = "library") -> TrackMenuItem:
        """Play one track in the built-in player (Library's Play, by path)."""

        def play() -> None:
            self._window._playback_surface = surface
            self._window._desktop_playback().play(paths[0])

        return TrackMenuItem(
            key="play",
            group=PLAY,
            text="Play",
            trigger=play,
            single=True,
            tooltip="Play the track in BeatNeat's built-in player.",
        )

    def spectrogram_item(self, paths: Sequence[Path]) -> TrackMenuItem | None:
        if len(paths) != 1:
            return None
        path = paths[0]

        def show() -> None:
            from beatneat.ui.lossy_origin_dialog import SpectrogramDialog

            window = self._window
            SpectrogramDialog(window, window._create_ui_automation_service, path).show()

        return TrackMenuItem(
            key="spectrogram",
            group=AUDIO,
            text="Show spectrogram…",
            trigger=show,
            single=True,
            tooltip="Read this file locally and show its audio intensity by time and frequency.",
        )

    def stop_item(self) -> TrackMenuItem | None:
        """Stop the built-in player, while it plays."""

        return mirror(
            self._window.library_workspace.stop_playback_button, key="stop", group=PLAY, text="Stop"
        )

    def open_folder_item(self, paths: Sequence[Path]) -> TrackMenuItem:
        folder = common_folder(paths)

        def open_folder() -> None:
            if folder is None:
                return
            if QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
                self._status(f"Opened the folder {folder}")
            else:
                self._status(f"Windows could not open the folder {folder}.")

        return TrackMenuItem(
            key="open_folder",
            group=PLAY,
            text="Open the containing folder",
            trigger=open_folder,
            enabled=folder is not None,
            tooltip=(
                f"Open {folder} in File Explorer."
                if folder is not None
                else "The selected tracks are in several folders: select tracks of one folder."
            ),
        )

    def show_in_library_item(self, paths: Sequence[Path], *, source: str) -> TrackMenuItem:
        chosen = tuple(paths[:MAX_SHOWN_TRACKS])
        label = (
            PureWindowsPath(str(chosen[0])).name if len(chosen) == 1 else tracks_word(len(chosen))
        )

        def show() -> None:
            self._window.library_page.show_tracks_in_library(chosen, label, source=source)
            self._window.library_page.inventory_table.setFocus()

        return TrackMenuItem(
            key="show_in_library",
            group=PLAY,
            text=counted(len(paths), "Show in Library", "Show {n} tracks in Library"),
            trigger=show,
            tooltip="List exactly these tracks in Library, selected: every Library action for "
            "them is in its right-click menu. Clear filters shows every track again."
            + (
                f" At most {MAX_SHOWN_TRACKS:,} tracks are listed."
                if len(paths) > MAX_SHOWN_TRACKS
                else ""
            ),
        )

    def show_in_review_item(self, paths: Sequence[Path]) -> TrackMenuItem:
        chosen = tuple(paths)
        return TrackMenuItem(
            key="show_in_review",
            group=PLAY,
            text=counted(len(chosen), "Show in Review", "Show {n} tracks in Review"),
            trigger=lambda: self._window.library_page.show_paths_in_review(chosen),
            tooltip="Open Review with these tracks' proposals selected.",
        )

    def show_in_albums_item(self, paths: Sequence[Path]) -> TrackMenuItem:
        """The Albums view with the track's album selected."""

        chosen = tuple(paths[:1])

        def show() -> None:
            window = self._window
            window.library_page.open_albums(None)
            if not window.albums_controller.reveal_path(chosen[0]):
                self._status("The track is not in the Library, so it is on no album.")

        return TrackMenuItem(
            key="show_in_albums",
            group=PLAY,
            text="Show in Albums",
            trigger=show,
            single=True,
            tooltip="Open Library's Albums view with this track's album selected.",
        )

    def copy_paths_item(self, paths: Sequence[Path]) -> TrackMenuItem:
        chosen = tuple(str(path) for path in paths)

        def copy() -> None:
            clipboard = QGuiApplication.clipboard()
            clipboard.setText("\n".join(chosen))
            self._status(
                "Copied the path." if len(chosen) == 1 else f"Copied {len(chosen):,} paths."
            )

        return TrackMenuItem(
            key="copy_path",
            group=PLAY,
            text=counted(len(chosen), "Copy the path", "Copy {n} paths"),
            trigger=copy,
            tooltip="Copy the full path of each track, one per line.",
        )

    def path_items(
        self, paths: Sequence[Path], *, source: str, surface: str = "library"
    ) -> list[TrackMenuItem | None]:
        """Play and show for the files of another list: Play, Stop, the folder, Library, Review
        and Copy the path."""

        return [
            self.play_item(paths, surface=surface),
            self.stop_item(),
            self.open_folder_item(paths),
            self.show_in_library_item(paths, source=source),
            self.show_in_review_item(paths),
            self.show_in_albums_item(paths),
            self.copy_paths_item(paths),
        ]

    def show_in_activity_item(self, paths: Sequence[Path]) -> TrackMenuItem:
        """Activity, searching for the track's file: what was done to it, with Undo."""

        name = PureWindowsPath(str(paths[0])).name if len(paths) == 1 else ""

        def show() -> None:
            self._window.navigation.setCurrentRow(Workspace.ACTIVITY)
            self._window.activity_workspace.search.setText(name)

        return TrackMenuItem(
            key="show_in_activity",
            group=UNDO,
            text="Show in Activity",
            trigger=show,
            single=True,
            tooltip="Open Activity at this track's changes; Undo is there for those it can undo.",
        )

    def last_change_undo_item(self, paths: Sequence[Path]) -> TrackMenuItem | None:
        """Undo of the last tag or path change, when it changed this track."""

        receipt = self._window._last_file_receipt
        if receipt is None or len(paths) != 1:
            return None
        if Path(receipt.target_path).absolute() != Path(paths[0]).absolute():
            return None
        return self._server_item(
            mirror(
                self._window.review_page.undo_file_menu_action,
                key="undo_last_change",
                group=UNDO,
                text="Undo the last change to this file…",
                changes="files",
            )
        )

    def last_cover_undo_item(self, paths: Sequence[Path]) -> TrackMenuItem | None:
        """Undo of the last cover write, when it wrote this track."""

        receipt = self._window._last_artwork_receipt
        if receipt is None or len(paths) != 1:
            return None
        if Path(receipt.source_path).absolute() != Path(paths[0]).absolute():
            return None
        return self._server_item(
            mirror(
                self._window.review_page.undo_artwork_button,
                key="undo_last_cover",
                group=UNDO,
                text="Undo the last cover change to this file…",
                changes="files",
                include_hidden=True,
            )
        )

    def plex_sync_paths_item(self, paths: Sequence[Path]) -> TrackMenuItem:
        """Sync these tracks with Plex: the Albums view's route (the manual sync's preview)."""

        window = self._window
        chosen = tuple(paths)
        blocker = window.plex_sync_controller.plex_setup_blocker()
        busy = window._plex_sync_thread is not None
        too_many = len(chosen) > MAX_SHOWN_TRACKS
        return TrackMenuItem(
            key="sync_plex",
            group=PLEX,
            text=counted(len(chosen), "Sync with Plex", "Sync {n} tracks with Plex"),
            trigger=lambda: window.library_page._albums_sync_plex(chosen),
            enabled=blocker is None and not busy and not too_many,
            tooltip=(
                blocker
                if blocker is not None
                else "A Plex synchronization is already active."
                if busy
                else f"Select at most {MAX_SHOWN_TRACKS:,} tracks to sync at a time."
                if too_many
                else "Compare these tracks with Plex and update the fields that differ; files "
                "are not changed."
            ),
            changes="records",
            writer_blocker=self.server_change_blocker,
        )

    def _recognition_item(self, paths: tuple[Path, ...]) -> TrackMenuItem | None:
        window = self._window
        if window._user_settings.commercial_recognition != "on" or len(paths) != 1:
            return None
        selected = window.library_actions_controller.selected_inventory_records(limit=1)
        if not selected or (
            selected[0].path != paths[0]
            or selected[0].identification_state is not IdentificationState.UNRESOLVED
            or selected[0].candidate_count != 0
        ):
            return None
        reason = ""
        if not window._user_settings.online_lookup_enabled:
            reason = "Allow online lookups in Network privacy to use AudD."
        elif window._safe_mode or window.database_writer_state != "ready":
            reason = "Audition and approval need a writable desktop window."
        return TrackMenuItem(
            key="recognition",
            group=IDENTIFY,
            text="Review AudD recognition…",
            trigger=partial(self._open_recognition, paths[0]),
            enabled=not reason,
            tooltip=reason,
            single=True,
        )

    def _open_recognition(self, path: Path) -> None:
        from beatneat.ui.recognition_review import RecognitionReviewDialog

        window = self._window
        service = window._create_ui_automation_service()
        pilot = service.open_desktop_recognition_pilot()
        dialog = RecognitionReviewDialog(window, pilot, path)
        dialog.finished.connect(window.library_page.refresh_recognition_evidence)
        dialog.open()

    # -- Library -------------------------------------------------------------------------------

    def library_menu(self) -> TrackMenuSpec:
        window = self._window
        window.writer_lease_controller.probe_tool_server()
        paths = window.library_actions_controller.selected_inventory_paths()
        count = len(paths)
        page = window.library_workspace
        items: list[TrackMenuItem | None] = [
            mirror(page.play_button, key="play", group=PLAY, text="Play", single=True),
            self.spectrogram_item(paths),
            self.stop_item(),
            self.open_folder_item(paths),
            mirror(
                page.show_in_review_button,
                key="show_in_review",
                group=PLAY,
                text=counted(count, "Show in Review", "Show {n} tracks in Review"),
            ),
            self.show_in_albums_item(paths),
            self.copy_paths_item(paths),
            self._server_item(
                mirror(
                    page.identify_button,
                    key="identify",
                    group=IDENTIFY,
                    text=counted(count, "Identify", "Identify {n} tracks"),
                    changes="records",
                ),
            ),
            self._server_item(
                mirror(
                    page.research_button,
                    key="research",
                    group=IDENTIFY,
                    text=counted(count, "Research the album", "Research the albums of {n} tracks"),
                    changes="records",
                ),
            ),
            self._server_item(
                mirror(
                    page.deep_research_button,
                    key="deep_research",
                    group=IDENTIFY,
                    text=counted(count, "Deep research", "Deep research {n} tracks"),
                    changes="records",
                ),
            ),
            self._missing_albums_item(window.tools_wiring.selected_artist(), Workspace.LIBRARY),
            self._server_item(
                mirror(
                    page.fingerprint_button,
                    key="fingerprint",
                    group=IDENTIFY,
                    text=counted(count, "Fingerprint", "Fingerprint {n} tracks"),
                    changes="records",
                ),
            ),
            self._server_item(
                mirror(
                    page.process_all_button,
                    key="process",
                    group=IDENTIFY,
                    text=counted(count, "Process to approval", "Process {n} tracks to approval"),
                    changes="records",
                ),
            ),
            *self.paused_server_job_items(),
            self._server_item(
                mirror(
                    page.full_auto_button,
                    key="full_auto",
                    group=TAGS,
                    text=counted(count, "Full Auto Process", "Full Auto Process {n} tracks"),
                    changes="files",
                ),
                server_tooltip="Preview and run Full Auto on the verified automation server.",
            ),
            self._server_item(
                mirror(page.tag_editor_button, key="edit_tags", group=TAGS, changes="files")
            ),
            self._server_item(
                mirror(page.import_tags_button, key="import_tags", group=TAGS, changes="files")
            ),
            mirror(page.lyrics_button, key="lyrics", group=TAGS),
            self._server_item(
                mirror(
                    page.cover_only_button,
                    key="write_cover",
                    group=COVERS,
                    text="Write a cover…",
                    changes="files",
                ),
                server_tooltip="Review and write a JPEG or PNG file as the cover.",
            ),
            self._artist_images_item(paths),
            self._recognition_item(paths),
            self._library_rename_item(paths),
            self._server_item(
                mirror(page.delete_button, key="recycle", group=FILES, changes="files")
            ),
            self._server_item(
                mirror(
                    page.sync_plex_button,
                    key="sync_plex",
                    group=PLEX,
                    text=counted(count, "Sync with Plex", "Sync {n} tracks with Plex"),
                    changes="records",
                )
            ),
            self._plex_nfo_item(paths),
            self._plex_playlist_item(paths, origin=Workspace.LIBRARY),
            self._server_item(
                mirror(
                    page.audit_button,
                    key="audit",
                    group=AUDIO,
                    text=counted(
                        count, "Check audio integrity", "Check the audio integrity of {n} tracks"
                    ),
                    changes="records",
                ),
            ),
            self._server_item(
                mirror(
                    page.audio_leveling_button, key="audio_leveling", group=AUDIO, changes="files"
                )
            ),
            self._server_item(
                mirror(page.tempo_key_button, key="tempo_key", group=AUDIO, changes="files")
            ),
            self._server_item(
                mirror(
                    page.repair_frames_button,
                    key="repair_frames",
                    group=AUDIO,
                    text=counted(
                        count, "Repair truncated frames…", "Repair truncated frames in {n} files…"
                    ),
                    changes="files",
                ),
                server_tooltip="Preview and confirm repair with the automation server.",
            ),
            # 0.8.x (part D): the lossless audio repairs.
            self._server_item(
                mirror(
                    page.repair_duration_header_button,
                    key="repair_duration_header",
                    group=AUDIO,
                    text=counted(
                        count,
                        "Repair duration header…",
                        "Repair the duration headers of {n} files…",
                    ),
                    changes="files",
                ),
                server_tooltip="Preview and confirm repair with the automation server.",
            ),
            self._server_item(
                mirror(
                    page.repair_flac_button,
                    key="repair_flac",
                    group=AUDIO,
                    text=counted(count, "Repair FLAC…", "Repair {n} FLAC files…"),
                    changes="files",
                ),
                server_tooltip="Preview and confirm repair with the automation server.",
            ),
            # 0.8.64: the MP4 container repair, on its Tools page (as Library > More opens it).
            self._server_item(
                mirror(
                    page.repair_mp4_container_button,
                    key="repair_mp4_container",
                    group=AUDIO,
                    text=counted(
                        count,
                        "Repair MP4 containers…",
                        "Repair the MP4 containers of {n} files…",
                    ),
                    changes="files",
                ),
                server_tooltip="Preview and confirm repair with the automation server.",
            ),
            self._server_item(
                mirror(
                    page.replace_from_backup_button,
                    key="replace_from_backup",
                    group=AUDIO,
                    text=counted(
                        count,
                        "Take audio from a backup copy…",
                        "Take the audio of {n} files from backup copies…",
                    ),
                    changes="files",
                ),
                server_tooltip="Preview and confirm recovery with the automation server.",
            ),
            self.last_change_undo_item(paths),
            self.last_cover_undo_item(paths),
            self.show_in_activity_item(paths),
        ]
        return TrackMenuSpec("library", count, items)

    def _missing_albums_item(self, artist: str, origin: Workspace) -> TrackMenuItem | None:
        """0.8.61: Missing albums for the selection's artist (read-only; Tools runs it). None for
        a Various Artists album: it is not one artist's."""

        from beatneat.domain.various_artists import is_various_artists_name

        if not artist or is_various_artists_name(artist):
            return None
        return TrackMenuItem(
            key="missing_albums",
            group=IDENTIFY,
            text="Missing albums of this artist…",
            tooltip=(
                f"List the albums MusicBrainz knows for {artist} that your Library lacks. "
                "Nothing is written."
            ),
            trigger=partial(self._window.tools_wiring.open_missing_albums, artist, origin),
        )

    def _artist_images_item(self, paths: Sequence[Path]) -> TrackMenuItem | None:
        if len(paths) != 1:
            return None
        return TrackMenuItem(
            key="artist_images",
            group=COVERS,
            text="Artist images…",
            tooltip="Find images for this track's MusicBrainz album artist.",
            trigger=partial(
                self._window.reviewer_decisions_controller.open_artist_images, paths[0]
            ),
            single=True,
        )

    def _plex_nfo_item(
        self, paths: Sequence[Path], *, origin: Workspace = Workspace.LIBRARY
    ) -> TrackMenuItem:
        window = self._window
        configured = window._user_settings.plex_music_nfo_enabled

        def open_sidecars() -> None:
            if len(paths) == 1:
                window.tools_wiring.open_plex_sidecars_for_track(paths[0], origin=origin)

        return TrackMenuItem(
            key="plex_music_sidecars",
            group=PLEX,
            text="Plex music sidecars…",
            tooltip=(
                "Preview an artist or album sidecar for this track's folder."
                if configured
                else "Enable Plex music sidecars in Settings first."
            ),
            trigger=open_sidecars,
            enabled=configured,
            single=True,
        )

    def _plex_playlist_item(
        self, paths: Sequence[Path], *, origin: Workspace = Workspace.LIBRARY
    ) -> TrackMenuItem:
        selected = tuple(paths)
        source = "Review" if origin == Workspace.REVIEW else "Library"
        mappings = self._window._user_settings.media_server_navidrome.mappings
        blocker = None if mappings else self._window.plex_sync_controller.plex_setup_blocker()
        tool = self._window.tools_wiring.open_plex_playlists
        trigger = (
            partial(tool, paths=selected) if selected else partial(tool, paths=(), origin=origin)
        )
        return TrackMenuItem(
            key="plex_playlists",
            group=PLEX,
            text="Plex playlists…",
            tooltip=(
                blocker
                or (
                    "Select up to 500 scanned tracks."
                    if len(selected) > 500
                    else "Open Plex playlists with the exact selection for a new recipe."
                    if selected
                    else f"Use the current {source} filter as playlist rules."
                )
            ),
            trigger=trigger,
            enabled=blocker is None and len(selected) <= 500,
            changes="records",
            writer_blocker=self.server_change_blocker,
            requires_selection=False,
        )

    def _open_plex_nfo(self, path: Path, receipt: str | None = None) -> None:
        from beatneat.ui.plex_nfo_dialog import PlexNfoDialog

        window = self._window
        dialog = PlexNfoDialog(
            window._create_ui_automation_service,
            path,
            operation_id=receipt,
            write_blocker=lambda: self.change_blocker("files"),
            receipt_writer=window.writer_lease_controller,
            parent=window,
        )
        dialog.changed.connect(window.activity_controller.mark_stale)
        dialog.exec()
        dialog.deleteLater()

    def _library_rename_item(self, paths: Sequence[Path]) -> TrackMenuItem:
        """Rename exactly the Library's selection (Review's Rename, scoped to Library)."""

        count = len(paths)
        ready, tooltip = self._window.library_actions_controller.rename_readiness(count, "Library")
        return TrackMenuItem(
            key="rename",
            group=FILES,
            text=counted(count, "Rename the file…", "Rename {n} files…"),
            trigger=partial(
                self._window.filename_rename_controller.rename_library_selection, tuple(paths)
            ),
            enabled=ready,
            tooltip=(
                "Preview the new names from the saved naming format, then confirm one "
                "byte-preserving rename with Undo."
                if ready
                else tooltip
            ),
            changes="files",
            writer_blocker=self.server_change_blocker,
        )

    # -- Review --------------------------------------------------------------------------------

    def _review_evidence_items(self) -> list[TrackMenuItem | None]:
        window = self._window
        why = window.review_workspace.why_panel
        items = [
            mirror(why.open_evidence_button, key="open_evidence", group=PLAY, single=True),
            mirror(why.copy_button, key="copy_why", group=PLAY, single=True),
        ]
        if not why.gemini_actions.isHidden():
            items.extend(
                (
                    mirror(why.gemini_ask, key="ask_gemini", group=IDENTIFY, single=True),
                    mirror(why.gemini_view, key="view_gemini", group=IDENTIFY, single=True),
                )
            )
        return items

    def review_menu(self) -> TrackMenuSpec:
        window = self._window
        window.writer_lease_controller.probe_tool_server()
        paths = window.library_actions_controller.selected_review_paths()
        count = len(paths)
        page = window.review_page
        window.review_selection_controller.sync_review_menu_actions()
        decisions = page.reviewer_decision_panel.menu
        items: list[TrackMenuItem | None] = [
            self.play_item(paths, surface="library"),
            mirror(
                window.review_workspace.why_panel.spectrogram_button,
                key="spectrogram",
                group=AUDIO,
                single=True,
            )
            or self.spectrogram_item(paths),
            self.stop_item(),
            self.open_folder_item(paths),
            self.show_in_library_item(paths, source="Review"),
            self.show_in_albums_item(paths),
            self.copy_paths_item(paths),
            TrackMenuItem(
                key="why_proposal",
                group=PLAY,
                text="Why this proposal",
                trigger=lambda: window.review_workspace.set_why_expanded(True),
                single=True,
                tooltip="Show the reasons for the current proposal.",
            ),
            mirror(
                window.review_workspace.inspector_toggle_button,
                key="toggle_evidence",
                group=PLAY,
            ),
            *self._review_evidence_items(),
            mirror(
                page.review_album_action,
                key="review_album",
                group=IDENTIFY,
                text="Review album…",
            ),
            self._server_item(
                mirror(
                    page.research_selected_review_action,
                    key="research_again",
                    group=IDENTIFY,
                    text=counted(count, "Research again", "Research {n} tracks again"),
                    changes="records",
                ),
            ),
            mirror(
                page.analyze_cohort_button,
                key="analyze_cohort",
                group=IDENTIFY,
                text="Analyze the album group",
            ),
            self._server_item(
                mirror(
                    page.recheck_selected_albums_action,
                    key="recheck_albums",
                    group=IDENTIFY,
                    text="Recheck the selected albums",
                    changes="records",
                ),
            ),
            *self.paused_server_job_items(),
            mirror(
                page.search_musicbrainz_button,
                key="search_musicbrainz",
                group=IDENTIFY,
                text="Search MusicBrainz",
                single=True,
            ),
            mirror(
                page.search_discogs_button,
                key="search_discogs",
                group=IDENTIFY,
                text="Search Discogs",
                single=True,
            ),
            mirror(
                page.open_provider_source_button,
                key="provider_source",
                group=IDENTIFY,
                text="Open the provider's page",
                single=True,
            ),
            mirror(
                page.review_lyrics_action,
                key="look_up_lyrics",
                group=IDENTIFY,
                single=True,
            ),
            mirror(
                page.review_discogs_styles_action,
                key="discogs_styles",
                group=IDENTIFY,
                single=True,
            ),
            mirror(
                page.review_lastfm_tags_action,
                key="lastfm_tags",
                group=IDENTIFY,
                single=True,
            ),
            mirror(
                page.acoustid_contribution_action,
                key="contribute_acoustid",
                group=IDENTIFY,
                changes="records",
                single=True,
            ),
            self._review_approval_item(
                mirror(
                    page.approve_button,
                    key="approve",
                    group=TAGS,
                    text=(
                        "Approve with my values"
                        if page.review_inline_values.target is not None
                        else counted(count, "Approve", "Approve {n} proposals")
                    ),
                    changes="records",
                    shortcut="A",
                ),
                count,
            ),
            self._combined_server_approval_item(
                mirror(
                    page.approve_and_apply_now_action,
                    key="approve_and_apply",
                    group=TAGS,
                    text=counted(count, "Approve and apply now…", "Approve and apply {n} now…"),
                    changes="files",
                ),
                count,
            ),
            self._server_item(
                mirror(
                    page.approve_values_action,
                    key="approve_values",
                    group=TAGS,
                    text="Approve with my values…",
                    changes="records",
                    single=True,
                    shortcut="C",
                ),
                server_tooltip="Review and approve your exact values on the automation server.",
            ),
            self._single_server_decision_item(
                mirror(
                    page.reject_button,
                    key="keep_as_is",
                    group=TAGS,
                    text=counted(count, "Keep as is", "Keep {n} as they are"),
                    changes="records",
                ),
                count,
                "keep",
            ),
            self._withdraw_item(),
            mirror(
                page.review_skip_button,
                key="skip",
                group=TAGS,
                text="Skip",
                shortcut="S",
            ),
            self._decisions_item(decisions),
            self._server_item(
                mirror(
                    page.reviewer_decision_panel.revoke_button,
                    key="revoke_standing_decision",
                    group=TAGS,
                    changes="records",
                    single=True,
                )
            ),
            self._review_apply_item(
                mirror(
                    page.apply_selected_review_action,
                    key="apply",
                    group=TAGS,
                    text=counted(count, "Apply the change…", "Apply {n} changes…"),
                    changes="files",
                ),
            ),
            self._server_item(
                mirror(
                    page.write_cover_only_button,
                    key="write_cover",
                    group=COVERS,
                    text="Write a cover…",
                    changes="files",
                ),
                server_tooltip="Review and write a JPEG or PNG file as the cover.",
            ),
            mirror(
                page.lookup_cover_art_button,
                key="find_cover",
                group=COVERS,
                text="Find a better cover",
                single=True,
            ),
            mirror(
                page.artist_images_button,
                key="artist_images",
                group=COVERS,
                single=True,
            ),
            mirror(
                page.view_full_artwork_button,
                key="view_full_cover",
                group=COVERS,
                single=True,
            ),
            mirror(
                page.follow_best_artwork_button,
                key="follow_best_cover",
                group=COVERS,
                single=True,
            ),
            mirror(
                page.choose_artwork_file_button,
                key="choose_cover_file",
                group=COVERS,
                single=True,
            ),
            mirror(
                page.use_artwork_url_button,
                key="choose_cover_url",
                group=COVERS,
                single=True,
            ),
            self._desktop_only_item(
                mirror(
                    page.embed_selected_artwork_button,
                    key="embed_cover",
                    group=COVERS,
                    text="Write the chosen cover…",
                    changes="files",
                ),
                read_only_reason("write the chosen cover"),
            ),
            self._review_rename_item(paths),
            self._server_item(
                mirror(
                    page.recycle_selected_review_action,
                    key="recycle",
                    group=FILES,
                    text=f"Remove {tracks_word(count, 'file')}…",
                    changes="files",
                )
            ),
            self.plex_sync_paths_item(paths),
            self._plex_playlist_item(paths, origin=Workspace.REVIEW),
            self._plex_nfo_item(paths, origin=Workspace.REVIEW),
            self.last_change_undo_item(paths),
            self.last_cover_undo_item(paths),
            self.show_in_activity_item(paths),
        ]
        return TrackMenuSpec("review", count, items)

    def _review_rename_item(self, paths: tuple[Path, ...]) -> TrackMenuItem | None:
        window = self._window
        item = mirror(
            window.review_page.rename_selected_review_action,
            key="rename",
            group=FILES,
            text=counted(len(paths), "Rename the file…", "Rename {n} files…"),
            changes="files",
        )
        if item is None:
            return None
        return replace(
            item,
            trigger=partial(window.filename_rename_controller.rename_review_selection, paths),
            writer_blocker=self.server_change_blocker,
        )

    def _withdraw_item(self) -> TrackMenuItem:
        """U: undo the decision (an approval not written yet waits again), as the key does."""

        window = self._window
        queue = window.review_queue_controller
        rows = window.review_page.review_table.selectionModel().selectedRows()
        approved = 0
        for index in rows:
            try:
                item = queue.review_item_at_row(index.row())
            except IndexError:
                continue
            if item.review_state == ReviewState.APPROVED.value and item.candidate_status != (
                "applied"
            ):
                approved += 1

        def blocker(changes: Changes) -> str | None:
            if window.writer_lease_controller.tool_server_connected():
                return (
                    None
                    if len(rows) == 1
                    else "The server withdraws one approval per request. Select one proposal."
                )
            return self.change_blocker(changes)

        return TrackMenuItem(
            key="undo_decision",
            group=TAGS,
            text=counted(approved or 1, "Undo the decision", "Undo {n} decisions"),
            trigger=queue.withdraw_selected_approval,
            enabled=approved > 0,
            tooltip=(
                "The approval is withdrawn and the proposal waits again; no file is changed."
                if approved
                else "Select an approved proposal that is not written yet."
            ),
            changes="records",
            writer_blocker=blocker,
            shortcut="U",
        )

    def _decisions_item(self, menu: Any) -> TrackMenuItem | None:
        """Record a reviewer decision: its menu's actions, under one item."""

        if menu is None or not shiboken6.isValid(menu):
            return None

        def blocker(changes: Changes) -> str | None:
            if self._window.writer_lease_controller.tool_server_connected():
                return None
            return self.change_blocker(changes)

        children = tuple(
            replace(child, writer_blocker=blocker)
            for child in (
                mirror(
                    action,
                    key=action.objectName() or f"decision_{position}",
                    group=TAGS,
                    changes="records",
                )
                for position, action in enumerate(menu.actions())
                if not action.isSeparator()
            )
            if child is not None
        )
        if not children:
            return None
        return TrackMenuItem(
            key="record_decision",
            group=TAGS,
            text="Record a decision",
            trigger=lambda: None,
            enabled=menu.isEnabled() and any(child.enabled for child in children),
            tooltip=next((child.tooltip for child in children if not child.enabled), ""),
            changes="records",
            children=children,
            writer_blocker=blocker,
        )

    # -- the Albums view -----------------------------------------------------------------------

    def albums_menu(self) -> TrackMenuSpec | None:
        window = self._window
        view = window.albums_view
        controller = window.albums_controller
        entries = controller.selected_entries()
        if not entries:
            return None
        count = len(entries)
        items: list[TrackMenuItem | None] = [
            mirror(view.play_button, key="play", group=PLAY, text="Play the first track"),
            self.stop_item(),
            self._album_folder_item(entries),
            mirror(view.show_tracks_button, key="show_tracks", group=PLAY, text="Show in Library"),
            mirror(view.show_in_review_button, key="show_in_review", group=PLAY),
            self._album_copy_item(entries),
            mirror(view.research_button, key="research", group=IDENTIFY, changes="records"),
            mirror(view.identify_button, key="identify", group=IDENTIFY, changes="records"),
            mirror(
                view.deep_research_button,
                key="deep_research",
                group=IDENTIFY,
                changes="records",
            ),
            self._missing_albums_item(
                str(getattr(entries[0], "owner", "") or "").strip(), Workspace.LIBRARY
            ),
            mirror(view.main_cover_button, key="main_cover", group=COVERS, changes="files"),
            mirror(view.choose_cover_button, key="choose_cover", group=COVERS, changes="files"),
            mirror(view.stand_in_button, key="stand_in", group=COVERS, changes="files"),
            mirror(
                view.folder_posters_button,
                key="folder_posters",
                group=COVERS,
                text="Folder artwork for this album…",
            ),
            mirror(view.recycle_button, key="recycle", group=FILES, changes="files"),
            mirror(view.sync_plex_button, key="sync_plex", group=PLEX, changes="records"),
        ]
        return TrackMenuSpec("albums", count, items)

    def album_details_menu(self) -> TrackMenuSpec | None:
        """The details panel's tracks: the panel's album actions (they act on its tracks)."""

        window = self._window
        details = window.albums_view.details
        entries = window.albums_controller.selected_entries()
        if not entries or not details.track_lines:
            return None
        more = details.more_actions
        items: list[TrackMenuItem | None] = [
            mirror(more.get("play"), key="play", group=PLAY, text="Play the first track"),
            self.stop_item(),
            self._album_folder_item(entries[:1]),
            mirror(
                details.show_tracks_button, key="show_tracks", group=PLAY, text="Show in Library"
            ),
            mirror(more.get("show_in_review"), key="show_in_review", group=PLAY),
            self._album_copy_item(entries[:1]),
            mirror(details.research_button, key="research", group=IDENTIFY, changes="records"),
            mirror(more.get("identify"), key="identify", group=IDENTIFY, changes="records"),
            mirror(details.main_cover_button, key="main_cover", group=COVERS, changes="files"),
            mirror(details.choose_cover_button, key="choose_cover", group=COVERS, changes="files"),
            mirror(more.get("stand_in"), key="stand_in", group=COVERS, changes="files"),
            mirror(
                more.get("folder_posters"),
                key="folder_posters",
                group=COVERS,
                text="Folder artwork for this album…",
            ),
            mirror(more.get("sync_plex"), key="sync_plex", group=PLEX, changes="records"),
        ]
        return TrackMenuSpec("albumDetails", 1, items)

    def _album_paths(self, entries: Sequence[Any]) -> tuple[Path, ...]:
        return tuple(self._window.albums_controller._paths(list(entries), MAX_SHOWN_TRACKS))

    def _album_folder_item(self, entries: Sequence[Any]) -> TrackMenuItem:
        def open_folder() -> None:
            paths = self._album_paths(entries[:1])
            if paths:
                self.open_folder_item(paths[:1]).trigger()

        return TrackMenuItem(
            key="open_folder",
            group=PLAY,
            text="Open the album's folder",
            trigger=open_folder,
            single=True,
            tooltip="Open the folder of the album's first track in File Explorer.",
        )

    def _album_copy_item(self, entries: Sequence[Any]) -> TrackMenuItem:
        tracks = sum(int(getattr(entry, "tracks", 0)) for entry in entries)

        def copy() -> None:
            paths = self._album_paths(entries)
            if paths:
                self.copy_paths_item(paths).trigger()

        return TrackMenuItem(
            key="copy_path",
            group=PLAY,
            text=counted(tracks, "Copy the track's path", "Copy {n} track paths"),
            trigger=copy,
            tooltip="Copy the full path of each of the albums' tracks, one per line.",
        )

    # -- Duplicates ----------------------------------------------------------------------------

    def duplicate_group_menu(self) -> TrackMenuSpec | None:
        workspace = self._window.duplicates_workspace
        comparison = workspace.comparison
        view = comparison.view
        if view is None or view.group_id != workspace.selected_group_id():
            return None
        paths = [Path(copy.path) for copy in view.copies]
        kept = next((card for card in comparison.cards if card.copy.keep), None)
        items: list[TrackMenuItem | None] = [
            None
            if kept is None
            else mirror(kept.play_button, key="play", group=PLAY, text="Play the kept copy"),
            self.stop_item(),
            None if kept is None else self.open_folder_item([Path(kept.copy.path)]),
            self.show_in_library_item(paths, source="Duplicates"),
            self.copy_paths_item(paths),
            *self._keep_items(comparison.keep_menu.actions()),
            mirror(comparison.byte_check_button, key="byte_check", group=FILES),
            mirror(comparison.remove_button, key="remove_copies", group=FILES, changes="files"),
        ]
        return TrackMenuSpec("duplicateGroups", len(paths), items)

    def _keep_items(self, actions: Sequence[Any]) -> list[TrackMenuItem | None]:
        return [
            mirror(action, key=f"keep_{position}", group=TAGS)
            for position, action in enumerate(actions)
            if not action.isSeparator()
        ]

    def attach_copy_card(self, card: CopyCard) -> None:
        """One copy of the comparison: Play it, show it, keep it or mark it to remove."""

        def provider() -> TrackMenuSpec | None:
            if not shiboken6.isValid(card):
                return None
            path = Path(card.copy.path)
            comparison = self._window.duplicates_workspace.comparison
            keep = [
                action
                for action in comparison.keep_menu.actions()
                if not action.isSeparator() and action.toolTip() == card.copy.path
            ]
            check = card.remove_check
            items: list[TrackMenuItem | None] = [
                mirror(card.play_button, key="play", group=PLAY, text="Play this copy"),
                self.spectrogram_item([path]),
                self.stop_item(),
                self.open_folder_item([path]),
                self.show_in_library_item([path], source="Duplicates"),
                self.copy_paths_item([path]),
                *[
                    mirror(action, key="keep_this", group=TAGS, text="Keep this copy instead")
                    for action in keep[:1]
                ],
                None
                if check is None
                else mirror(
                    check,
                    key="mark_remove",
                    group=FILES,
                    text="Keep this copy" if check.isChecked() else "Mark this copy to remove",
                ),
                mirror(comparison.remove_button, key="remove_copies", group=FILES, changes="files"),
            ]
            return TrackMenuSpec("duplicateCopy", 1, items)

        install_track_menu(card, provider, blocker=self.change_blocker, status=self._status)

    def look_alikes_menu(self) -> TrackMenuSpec | None:
        controller = self._window.duplicates_workspace.look_alikes
        table = controller.duplicate_member_table
        model = controller.duplicate_member_model
        paths: list[Path] = []
        for index in sorted(table.selectionModel().selectedRows(), key=lambda value: value.row()):
            item = model.item(index.row(), 0)
            value = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
            if isinstance(value, str) and value:
                paths.append(Path(value))
        if not paths:
            return None
        items: list[TrackMenuItem | None] = [
            mirror(controller.play_duplicate_member_button, key="play", group=PLAY, text="Play"),
            mirror(controller.stop_duplicate_playback_button, key="stop", group=PLAY, text="Stop"),
            self.open_folder_item(paths),
            self.show_in_library_item(paths, source="Duplicates"),
            self.copy_paths_item(paths),
            mirror(
                controller.recycle_duplicate_member_button,
                key="recycle",
                group=FILES,
                changes="files",
            ),
            mirror(
                controller.undo_duplicate_recovery_button,
                key="undo_removal",
                group=UNDO,
                changes="files",
            ),
        ]
        return TrackMenuSpec("lookAlikes", len(paths), items)

    # -- a tool's results ----------------------------------------------------------------------

    def attach_tool_run(self, page: ToolRunPage) -> None:
        """A tool's results: the row's file (tools whose rows are files) and its values."""

        table = page.table
        # The choices menu the table showed by itself is now part of this menu.
        with suppress(RuntimeError, TypeError):
            table.customContextMenuRequested.disconnect(page._row_menu)

        def provider() -> TrackMenuSpec | None:
            row = page._selected_row()
            if row is None:
                return None
            if page.busy:
                title = str(getattr(page.adapter, "name", "") or "current tool job")
                self._window.status_label.setText(waits_for(title))
                return None
            items: list[TrackMenuItem | None] = []
            adapter = page.adapter
            # 0.8.37: a row that is a group of files (a duplicate group's copies).
            row_paths = getattr(adapter, "row_paths", None)
            paths = tuple(row_paths(row)) if callable(row_paths) else ()
            if paths:
                items.extend(self.path_items(list(paths), source="Tools"))
            elif getattr(adapter, "rows_are_files", False) and row.key:
                items.extend(self.path_items([Path(row.key)], source="Tools"))
            for position, value in enumerate(row.choices):
                items.append(
                    TrackMenuItem(
                        key=f"choice_{position}",
                        group=TAGS,
                        text=f"Use “{value}”",
                        trigger=partial(page.choose, row, value),
                        tooltip="Use this value for the row (a decision; nothing is written "
                        "until Apply).",
                    )
                )
            if not any(item is not None for item in items):
                return None
            return TrackMenuSpec("toolRun", 1, items)

        self._install("toolRun", table, provider)

    # -- Activity ------------------------------------------------------------------------------

    def attach_activity_row(self, row: ActivityRow) -> None:
        """An Activity row: its tracks (when it names files) and its Undo or Revoke."""

        def provider() -> TrackMenuSpec | None:
            if not shiboken6.isValid(row):
                return None
            paths = [Path(path) for path in row.track_paths()]
            items: list[TrackMenuItem | None] = []
            if paths and row.entry.source in {"plex_nfo", "album_cover_file"}:
                items.extend((self.open_folder_item(paths), self.copy_paths_item(paths)))
                receipt = row.entry.undo_operation_id
                if receipt is not None and row.entry.undo_operation == "plex.nfo.undo":
                    items.append(
                        TrackMenuItem(
                            key="check_plex_sidecar",
                            group=PLEX,
                            text="Check what Plex shows…",
                            trigger=lambda: self._open_plex_nfo(paths[0], receipt),
                            single=True,
                        )
                    )
            elif paths:
                items.extend(self.path_items(paths, source="Activity"))
            items.append(self._review_server_refresh_item(row.entry))
            button = row.action_button
            if isinstance(button, QAbstractButton) and button.objectName() in {
                "activityUndoButton",
                "activityRevokeButton",
            }:
                undo = button.objectName() == "activityUndoButton"
                item = mirror(
                    button,
                    key="undo" if undo else "revoke",
                    group=UNDO,
                    changes="files" if undo else "records",
                )
                if undo and row.entry.undo_operation in {
                    "plex.nfo.undo",
                    "media_servers.kodi.album_covers.undo",
                    "history.sidecar_settlement.preview",
                    "history.sidecar_settlement.undo",
                }:
                    item = self._server_item(item)
                items.append(item)
            if not any(item is not None for item in items):
                return None
            return TrackMenuSpec("activity", max(1, len(paths)), items)

        install_track_menu(row, provider, blocker=self.change_blocker, status=self._status)

    def _review_server_refresh_item(self, entry: ActivityEntry) -> TrackMenuItem | None:
        from beatneat.application.media_server_refresh import media_servers_enabled

        window = self._window
        if (
            not entry.writes_files
            or entry.journal not in _REFRESH_RECEIPT_JOURNALS
            or len(entry.operation_ids) != 1
            or not media_servers_enabled(window._user_settings)
        ):
            return None
        return TrackMenuItem(
            key="review_server_refresh",
            group=PLEX,
            text="Review media server refresh\u2026",
            tooltip="Review the verified changes and server mappings for this Activity receipt.",
            trigger=partial(
                window.tools_wiring.open_media_servers, receipt_id=entry.operation_ids[0]
            ),
        )


__all__ = [
    "READ_ONLY_REASON",
    "RECOVERING_REASON",
    "RECOVERY_FAILED_REASON",
    "SAFE_MODE_REASON",
    "TrackMenuController",
]
