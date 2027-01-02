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
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QAbstractButton, QAbstractItemView, QWidget

from beatneat.domain.pipeline import IdentificationState, ReviewState
from beatneat.messages import Message, inline_field
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import read_only_reason, server_read_only_reason, waits_for
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.track_context_menu import (
    Changes,
    TrackGroup,
    TrackMenuInstaller,
    TrackMenuItem,
    TrackMenuSpec,
    common_folder,
    install_track_menu,
    mirror,
)
from beatneat.ui.window_controller import WindowController

if TYPE_CHECKING:
    from beatneat.application.activity_feed import ActivityEntry
    from beatneat.ui.activity_workspace import ActivityRow
    from beatneat.ui.duplicates_workspace import CopyCard
    from beatneat.ui.library_actions_controller import FilteredPaths
    from beatneat.ui.look_alikes_cards import CopyPanel
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.tool_model import ToolRow
    from beatneat.ui.tool_run import ToolRunPage
    from beatneat.ui.track_server_runs import TrackServerRuns
    from beatneat.ui.window_jobs import WindowJob

READ_ONLY_REASON: Final = read_only_reason("change files or records")
RECOVERING_REASON: Final = words.LIBRARY_RECOVERING.text
RECOVERY_FAILED_REASON: Final = words.LIBRARY_RECOVERY_FAILED.text
SAFE_MODE_REASON: Final = words.LIBRARY_SAFE_MODE.text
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


def _menu_action(count: int, one: Message, many: Message) -> str:
    """One selection has a shorter command with no printed count."""
    return one() if count == 1 else many(n=count)


def _is_a_file(adapter: object, row: ToolRow) -> bool:
    """Whether a row's key is the path of its file. A folder without a song has a row too."""

    return (
        bool(getattr(adapter, "rows_are_files", False)) and bool(row.key) and row.answer != "absent"
    )


class TrackMenuController(WindowController):
    """Gives every track list the right-click menu and says what it holds."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        # The installed menus by list (tests and the screenshots open them).
        self.installers: dict[str, TrackMenuInstaller] = {}
        self._server_runs: TrackServerRuns | None = None
        self._path_reader = TaskRunner(self)
        self._path_reader.succeeded.connect(self._paths_ready)
        self._path_reader.failed.connect(self._paths_failed)
        self._after_read: Callable[[Any], object] | None = None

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
            widget, provider, blocker=self.change_blocker, status=self._status, ask=self._ask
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

        return install_track_menu(
            view, provider, blocker=self.change_blocker, status=self._status, ask=self._ask
        )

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
            lease = self._window.writer_lease_controller
            # 0.9.7: only read-only: the item stays clickable and its click asks.
            return lease.read_only_reason_for(action) or lease.read_only_change_reason(action)
        if state == "recovering":
            return words.LIBRARY_RECOVERING()
        if state == "recovery_failed":
            return words.LIBRARY_RECOVERY_FAILED()
        if changes == "files" and self._window._safe_mode:
            return words.LIBRARY_SAFE_MODE()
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
        tooltip = self._server_tooltip(item, words.LIBRARY_SERVER_APPROVE())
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
            tooltip=self._server_tooltip(item, words.LIBRARY_SERVER_APPLY()),
        )

    def _single_server_decision_item(
        self, item: TrackMenuItem | None, count: int, verb: str
    ) -> TrackMenuItem | None:
        def blocker(changes: Changes) -> str | None:
            if self._window.writer_lease_controller.tool_server_connected():
                if count == 1:
                    return None
                return "The server records one proposal per request. " + server_read_only_reason(
                    f"{verb} several together"
                )
            return self.change_blocker(changes)

        if item is None:
            return None
        tooltip = self._server_tooltip(item, words.LIBRARY_SERVER_KEEP())
        return replace(item, writer_blocker=blocker, tooltip=tooltip)

    def run_selected_on_server(
        self,
        operation: str,
        paths: tuple[Path, ...],
        *,
        action: str = "work on the selected tracks",
        retry: Callable[[], None] | None = None,
    ) -> bool:
        """Handle a selected-track job if the desktop currently has a read-only writer. 0.9.7:
        when the server cannot run it either, the click asks whether to switch this window to
        writing (``retry`` starts it again once it writes)."""

        if self._window.database_writer_state == "ready":
            return False
        if reason := self.server_change_blocker("records"):
            self._status(reason)
            self._window.writer_lease_controller.ask_to_write(action, retry=retry)
            return True
        if retry is not None and self._window.writer_lease_controller.server_click(action, retry):
            return True
        if self._server_runs is None:
            from beatneat.ui.track_server_runs import TrackServerRuns

            self._server_runs = TrackServerRuns(self._window)
        self._server_runs.start(operation, paths)
        return True

    @property
    def server_runs(self) -> TrackServerRuns | None:
        """The track jobs this window started on the background server, once there was one."""

        return self._server_runs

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
                f"{job.label} paused on the background server · "
                f"{saved.done:,} of {saved.total:,} tracks done · the track menu continues it"
            )
        elif paused:
            self._status(
                f"{len(paused):,} track-menu jobs paused on the background server · the track "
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
            label = inline_field(job.label or words.LIBRARY_PAUSED_JOB())
            counts = words.LIBRARY_MENU_PROGRESS(done=saved.done, total=saved.total)
            items.append(
                TrackMenuItem(
                    key=f"continue_server_job{suffix}",
                    group=IDENTIFY,
                    text=words.LIBRARY_MENU_RESUME(label=label, counts=counts),
                    # The window writes nothing itself: the automation server runs the job.
                    trigger=partial(runs.offer_job, job),
                    requires_selection=False,
                    tooltip=(words.LIBRARY_CONTINUE_TIP()),
                )
            )
            items.append(
                TrackMenuItem(
                    key=f"cancel_server_job{suffix}",
                    group=IDENTIFY,
                    text=words.LIBRARY_MENU_CANCEL(label=label, counts=counts),
                    trigger=partial(self._cancel_paused_server_job, job),
                    requires_selection=False,
                    tooltip=(words.LIBRARY_CANCEL_SERVER_TIP()),
                )
            )
        return items

    def _cancel_paused_server_job(self, job: WindowJob[Any]) -> None:
        """Cancel asks first, then cancels the paused job's run on the automation server."""

        from beatneat.ui.job_choices import confirm_job_cancel

        if job.can_cancel() and confirm_job_cancel(self._window, job):
            job.cancel()

    def _with_paths(
        self,
        snapshot: FilteredPaths,
        opened: Callable[[Any], object],
        prepare: Callable[[tuple[Path, ...]], object] | None = None,
    ) -> None:
        """Prepare one menu action off-thread, ignoring a superseded request."""

        def work(_progress: Progress) -> object:
            with long_lived_build():
                return build()

        def build() -> object:
            files = snapshot.paths()
            if len(files) != snapshot.count:
                raise ValueError(words.LIBRARY_MENU_SOME())
            if prepare is not None:
                return prepare(files)
            # Full decode checks for duplicate paths on opening. Cache Path's
            # comparison keys here too, before handing the tuple to the page.
            for path in files:
                hash(path)
            return files

        self._status(words.LIBRARY_PREPARING(n=snapshot.count))
        origin = self._window.navigation.currentRow()

        def still_here(result: object) -> None:
            if self._window.navigation.currentRow() == origin:
                opened(result)

        def start() -> None:
            self._path_reader.start("paths", work)

        self._after_read = still_here
        self._path_reader.replace_when_idle(start)

    def _paths_ready(self, _phase: str, result: object) -> None:
        opened, self._after_read = self._after_read, None
        if opened is not None:
            self._status("")
            opened(result)

    def _paths_failed(self, _phase: str, _problem: str) -> None:
        self._after_read = None
        self._status(words.LIBRARY_MENU_SOME())

    def shutdown(self) -> None:
        self._after_read = None
        self._path_reader.leave_read()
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

    def _ask(self, action: str) -> bool:
        """0.9.7 (owner ruling): an item blocked only because this window is read-only asks at
        its click whether to switch to writing (then it is clicked again)."""

        return self._window.writer_lease_controller.ask_to_write(action)

    # -- items every list shares ---------------------------------------------------------------

    def play_item(self, paths: Sequence[Path], *, surface: str = "library") -> TrackMenuItem:
        """Play one track in the built-in player (Library's Play, by path)."""

        def play() -> None:
            self._window._playback_surface = surface
            self._window._desktop_playback().play(paths[0])

        return TrackMenuItem(
            key="play",
            group=PLAY,
            text=words.LIBRARY_PLAY(),
            trigger=play,
            single=True,
            tooltip=words.LIBRARY_MENU_PLAY_TIP(),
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
            text=words.LIBRARY_SPECTROGRAM(),
            trigger=show,
            single=True,
            tooltip=words.LIBRARY_SPECTROGRAM_TIP(),
        )

    def stop_item(self) -> TrackMenuItem | None:
        """Stop the built-in player, while it plays."""

        return mirror(
            self._window.library_workspace.stop_playback_button,
            key="stop",
            group=PLAY,
            text=words.LIBRARY_STOP(),
            requires_selection=False,
        )

    def open_folder_item(
        self, paths: Sequence[Path], *, pending: FilteredPaths | None = None
    ) -> TrackMenuItem:
        folder = common_folder(paths)

        def show(folder: Path | None) -> None:
            if folder is None:
                self._status(words.LIBRARY_MANY_FOLDERS())
                return
            if QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
                self._status(words.LIBRARY_MENU_OPENED(folder=str(folder)))
            else:
                self._status(words.LIBRARY_MENU_OPEN_FAILED(folder=str(folder)))

        return TrackMenuItem(
            key="open_folder",
            group=PLAY,
            text=words.LIBRARY_CONTAINING(),
            trigger=partial(self._with_paths, pending, show, common_folder)
            if pending
            else partial(show, folder),
            enabled=pending is not None or folder is not None,
            tooltip=(
                words.LIBRARY_MENU_EXPLORER(folder=str(folder))
                if folder is not None
                else words.LIBRARY_CONTAINING()
                if pending
                else words.LIBRARY_MANY_FOLDERS()
            ),
        )

    def show_in_library_item(self, paths: Sequence[Path], *, source: str) -> TrackMenuItem:
        chosen = tuple(paths)
        label = (
            PureWindowsPath(str(chosen[0])).name
            if len(chosen) == 1
            else words.LIBRARY_MENU_PATHS(n=len(chosen))
        )

        def show() -> None:
            self._window.library_page.show_tracks_in_library(chosen, label, source=source)
            self._window.library_page.inventory_table.setFocus()

        return TrackMenuItem(
            key="show_in_library",
            group=PLAY,
            text=_menu_action(
                len(paths), words.LIBRARY_MENU_LIBRARY, words.LIBRARY_MANY_MENU_LIBRARY
            ),
            trigger=show,
            tooltip=words.LIBRARY_MENU_LIBRARY_TIP(),
        )

    def show_in_review_item(self, paths: Sequence[Path]) -> TrackMenuItem:
        chosen = tuple(paths)
        return TrackMenuItem(
            key="show_in_review",
            group=PLAY,
            text=_menu_action(
                len(chosen), words.LIBRARY_SHOW_REVIEW, words.LIBRARY_MANY_SHOW_REVIEW
            ),
            trigger=lambda: self._window.library_page.show_paths_in_review(chosen),
            tooltip=words.LIBRARY_MENU_REVIEW_TIP(),
        )

    def show_in_albums_item(self, paths: Sequence[Path]) -> TrackMenuItem:
        """The Albums view with the track's album selected."""

        chosen = tuple(paths[:1])

        def show() -> None:
            window = self._window
            window.library_page.open_albums(None)
            if not window.albums_controller.reveal_path(chosen[0]):
                self._status(words.LIBRARY_NO_ALBUM())

        return TrackMenuItem(
            key="show_in_albums",
            group=PLAY,
            text=words.LIBRARY_IN_ALBUMS(),
            trigger=show,
            single=True,
            tooltip=words.LIBRARY_IN_ALBUMS_TIP(),
        )

    def copy_paths_item(
        self, paths: Sequence[Path], *, pending: FilteredPaths | None = None
    ) -> TrackMenuItem:
        count = pending.count if pending else len(paths)

        def lines(files: Sequence[Path]) -> str:
            return "\n".join(map(str, files))

        def copy(text: str) -> None:
            QGuiApplication.clipboard().setText(text)
            self._status(
                words.LIBRARY_COPIED() if count == 1 else words.LIBRARY_MENU_COPIED(n=count)
            )

        return TrackMenuItem(
            key="copy_path",
            group=PLAY,
            text=_menu_action(count, words.LIBRARY_MENU_COPY, words.LIBRARY_MANY_MENU_COPY),
            trigger=partial(self._with_paths, pending, copy, lines)
            if pending
            else partial(copy, lines(paths)),
            tooltip=words.LIBRARY_COPY_PATHS_TIP(),
        )

    def _song_tools(
        self,
        paths: Sequence[Path],
        *,
        albums: Sequence[Any] = (),
        mirrors: Sequence[TrackMenuItem] = (),
        pending: FilteredPaths | None = None,
    ) -> TrackMenuItem:
        from beatneat.ui.selection_tools import SONG_TOOLS
        from beatneat.ui.tool_catalog import TOOLS_BY_KEY
        from beatneat.ui.tool_places import GROUP_NAMES, group_keys
        from beatneat.ui.tool_words import tool_name

        selected = tuple(paths)
        entries = tuple(albums)
        count = sum(entry.tracks for entry in entries) if entries else len(selected)
        if pending:
            count = pending.count

        def launch(key: str) -> None:
            def opened(files: tuple[Path, ...]) -> None:
                if files and len(files) == count:
                    self._window.tools_wiring.open_for_files(key, files)
                else:
                    self._status(words.LIBRARY_MENU_SOME())

            if entries:
                self._window.albums_controller.read_paths(entries, "tool", opened=opened)
            elif pending:
                self._with_paths(pending, opened)
            else:
                opened(selected)

        aliases = {
            "plex_sync": "sync_plex",
            "integrity": "audit",
            "cover_only": "write_cover",
            "plex_sidecars": "plex_music_sidecars",
        }
        by_key = {item.key: item for item in mirrors}
        children: list[TrackMenuItem] = []
        for group, heading in GROUP_NAMES.items():
            section = heading()
            for key in group_keys(group, listed=False):
                if key not in SONG_TOOLS:
                    continue
                tool = TOOLS_BY_KEY[key]
                if not count and key == "plex_playlists":
                    # The list's own action can import its filter without selected songs.
                    continue
                action = aliases.get(key, key)
                trigger = partial(launch, key)
                item = by_key.get(action) or TrackMenuItem(action, PLAY, "", trigger)
                if key == "plex_sidecars":
                    if entries:
                        item = self.album_sidecars(entries)
                    elif count != 1:
                        item = replace(item, enabled=False, tooltip=words.LIBRARY_MENU_ONE())
                    elif not self._window._user_settings.plex_music_nfo_enabled:
                        item = replace(item, enabled=False, tooltip=words.LIBRARY_SIDECAR_OFF())
                children.append(
                    replace(
                        item,
                        tool_key=key,
                        text=tool_name(key, tool.name),
                        section=section,
                        trigger=item.trigger if entries and key == "plex_sidecars" else trigger,
                    )
                )
                section = ""
        return TrackMenuItem(
            "open_in_tool",
            PLAY,
            words.LIBRARY_OPEN_IN_TOOL(),
            lambda: None,
            children=tuple(children),
            enabled=bool(count),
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
            self._song_tools(paths),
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
            text=words.LIBRARY_ACTIVITY(),
            trigger=show,
            single=True,
            tooltip=words.LIBRARY_MENU_ACTIVITY_TIP(),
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
                text=words.LIBRARY_MENU_UNDO(),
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
                text=words.LIBRARY_MENU_UNDO_COVER(),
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
            text=_menu_action(len(chosen), words.LIBRARY_SYNC, words.LIBRARY_MANY_SYNC),
            trigger=lambda: window.library_page._albums_sync_plex(chosen),
            enabled=blocker is None and not busy and not too_many,
            tooltip=(
                blocker
                if blocker is not None
                else words.LIBRARY_PLEX_BUSY()
                if busy
                else words.LIBRARY_MENU_SYNC_MAX(max=MAX_SHOWN_TRACKS)
                if too_many
                else words.LIBRARY_MENU_PLEX_TIP()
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
            reason = words.LIBRARY_AUDD_NETWORK()
        elif window._safe_mode or window.database_writer_state != "ready":
            reason = words.LIBRARY_AUDD_WRITE()
        return TrackMenuItem(
            key="recognition",
            group=IDENTIFY,
            text=words.LIBRARY_AUDD(),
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
        if self._after_read is not None:
            self._path_reader.discard()
            self._after_read = None
            self._status(words.LIBRARY_ALL_STOPPED())
        actions = window.library_actions_controller
        pending = actions.large_selection()
        # Single-song commands need no path while a large selection is active.
        paths = () if pending else actions.selected_inventory_paths()
        count = pending.count if pending else len(paths)
        page = window.library_workspace
        items: list[TrackMenuItem | None] = [
            mirror(
                page.play_button, key="play", group=PLAY, text=words.LIBRARY_PLAY(), single=True
            ),
            self.spectrogram_item(paths),
            self.stop_item(),
            self.open_folder_item(paths, pending=pending),
            mirror(
                page.show_in_review_button,
                key="show_in_review",
                group=PLAY,
                text=_menu_action(count, words.LIBRARY_SHOW_REVIEW, words.LIBRARY_MANY_SHOW_REVIEW),
            ),
            self.show_in_albums_item(paths),
            self.copy_paths_item(paths, pending=pending),
            self._server_item(
                mirror(
                    page.identify_button,
                    key="identify",
                    group=IDENTIFY,
                    text=_menu_action(count, words.LIBRARY_IDENTIFY, words.LIBRARY_MANY_IDENTIFY),
                    changes="records",
                ),
            ),
            self._server_item(
                mirror(
                    page.research_button,
                    key="research",
                    group=IDENTIFY,
                    text=_menu_action(
                        count, words.LIBRARY_MENU_RESEARCH, words.LIBRARY_MANY_MENU_RESEARCH
                    ),
                    changes="records",
                ),
            ),
            self._server_item(
                mirror(
                    page.deep_research_button,
                    key="deep_research",
                    group=IDENTIFY,
                    text=_menu_action(count, words.LIBRARY_DEEP, words.LIBRARY_MANY_DEEP),
                    changes="records",
                ),
            ),
            self._missing_albums_item(window.tools_wiring.selected_artist(), Workspace.LIBRARY),
            self._server_item(
                mirror(
                    page.fingerprint_button,
                    key="fingerprint",
                    group=IDENTIFY,
                    text=_menu_action(
                        count, words.LIBRARY_FINGERPRINT, words.LIBRARY_MANY_FINGERPRINT
                    ),
                    changes="records",
                ),
            ),
            self._server_item(
                mirror(
                    page.process_all_button,
                    key="process",
                    group=IDENTIFY,
                    text=_menu_action(count, words.LIBRARY_PROCESS, words.LIBRARY_MANY_PROCESS),
                    changes="records",
                ),
            ),
            *self.paused_server_job_items(),
            self._server_item(
                mirror(
                    page.full_auto_button,
                    key="full_auto",
                    group=TAGS,
                    text=_menu_action(count, words.LIBRARY_AUTO, words.LIBRARY_MANY_AUTO),
                    changes="files",
                ),
                server_tooltip=words.LIBRARY_SERVER_AUTO(),
            ),
            self._server_item(
                mirror(page.tag_editor_button, key="edit_tags", group=TAGS, changes="files")
            ),
            self._server_item(
                mirror(page.import_tags_button, key="import_tags", group=TAGS, changes="files")
            ),
            self._server_item(
                mirror(page.release_fill_button, key="release_fill", group=TAGS, changes="files")
            ),
            self._server_item(
                mirror(page.track_list_button, key="paste_track_list", group=TAGS, changes="files")
            ),
            self._server_item(
                mirror(
                    page.album_details_button,
                    key="copy_album_details",
                    group=TAGS,
                    changes="files",
                )
            ),
            # It starts with the album of the first song that is selected, and writes nothing.
            mirror(page.why_split_button, key="why_split", group=TAGS),
            mirror(page.lyrics_button, key="lyrics", group=TAGS),
            self._server_item(
                mirror(
                    page.local_lyrics_button,
                    key="local_lyrics",
                    group=TAGS,
                    single=True,
                    changes="files",
                )
            ),
            self._server_item(
                mirror(
                    page.cover_only_button,
                    key="write_cover",
                    group=COVERS,
                    text=words.LIBRARY_WRITE_COVER(),
                    changes="files",
                ),
                server_tooltip=words.LIBRARY_MENU_COVER_TIP(),
            ),
            self._artist_images_item(paths),
            self._recognition_item(paths),
            self._library_rename_item(paths, pending=pending),
            self._server_item(
                mirror(page.delete_button, key="recycle", group=FILES, changes="files")
            ),
            self._server_item(
                mirror(
                    page.sync_plex_button,
                    key="sync_plex",
                    group=PLEX,
                    text=_menu_action(count, words.LIBRARY_SYNC, words.LIBRARY_MANY_SYNC),
                    changes="records",
                )
            ),
            self._plex_nfo_item(paths),
            self._add_to_playlist(paths, pending=pending),
            self._plex_playlist_item(paths, origin=Workspace.LIBRARY, pending=pending),
            self._server_item(
                mirror(
                    page.audit_button,
                    key="audit",
                    group=AUDIO,
                    text=_menu_action(count, words.LIBRARY_AUDIT, words.LIBRARY_MANY_AUDIT),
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
                    text=_menu_action(count, words.LIBRARY_FRAMES, words.LIBRARY_MANY_FRAMES),
                    changes="files",
                ),
                server_tooltip=words.LIBRARY_SERVER_REPAIR(),
            ),
            # 0.8.x (part D): the lossless audio repairs.
            self._server_item(
                mirror(
                    page.repair_duration_header_button,
                    key="repair_duration_header",
                    group=AUDIO,
                    text=_menu_action(count, words.LIBRARY_DURATION, words.LIBRARY_MANY_DURATION),
                    changes="files",
                ),
                server_tooltip=words.LIBRARY_SERVER_REPAIR(),
            ),
            self._server_item(
                mirror(
                    page.repair_flac_button,
                    key="repair_flac",
                    group=AUDIO,
                    text=_menu_action(count, words.LIBRARY_FLAC, words.LIBRARY_MANY_FLAC),
                    changes="files",
                ),
                server_tooltip=words.LIBRARY_SERVER_REPAIR(),
            ),
            # 0.8.64: the MP4 container repair, on its Tools page (as Library > More opens it).
            self._server_item(
                mirror(
                    page.repair_mp4_container_button,
                    key="repair_mp4_container",
                    group=AUDIO,
                    text=_menu_action(count, words.LIBRARY_MP4, words.LIBRARY_MANY_MP4),
                    changes="files",
                ),
                server_tooltip=words.LIBRARY_SERVER_REPAIR(),
            ),
            self._server_item(
                mirror(
                    page.replace_from_backup_button,
                    key="replace_from_backup",
                    group=AUDIO,
                    text=_menu_action(count, words.LIBRARY_BACKUP, words.LIBRARY_MANY_BACKUP),
                    changes="files",
                ),
                server_tooltip=words.LIBRARY_SERVER_RECOVER(),
            ),
            self.last_change_undo_item(paths),
            self.last_cover_undo_item(paths),
            self.show_in_activity_item(paths),
        ]
        present = [item for item in items if item is not None]
        tools = self._song_tools(paths, mirrors=present, pending=pending)
        moved = {item.key for item in tools.children}
        common = {
            "add_to_playlist",
            "identify",
            "edit_tags",
            "rename",
            "recycle",
            "local_lyrics",
            "release_fill",
        }
        first = [
            item
            for item in present
            if item.key not in moved
            and (
                item.group in {PLAY, UNDO}
                or item.key in common
                or (not count and item.key == "plex_playlists")
            )
        ]
        rest = tuple(item for item in present if item.key not in moved and item not in first)
        first.append(tools)
        if rest:
            first.append(
                TrackMenuItem(
                    "more",
                    TAGS,
                    words.LIBRARY_MORE(),
                    lambda: None,
                    children=rest,
                    requires_selection=all(child.requires_selection for child in rest),
                )
            )
        return TrackMenuSpec("library", count, first)

    def _missing_albums_item(self, artist: str, origin: Workspace) -> TrackMenuItem | None:
        """0.8.61: Missing albums for the selection's artist (read-only; Tools runs it). None for
        a Various Artists album: it is not one artist's."""

        from beatneat.domain.various_artists import is_various_artists_name

        if not artist or is_various_artists_name(artist):
            return None
        return TrackMenuItem(
            key="missing_albums",
            group=IDENTIFY,
            text=words.LIBRARY_MENU_MISSING(),
            tooltip=(words.LIBRARY_MENU_MISSING_TIP(artist=artist)),
            trigger=partial(self._window.tools_wiring.open_missing_albums, artist, origin),
        )

    def _artist_images_item(self, paths: Sequence[Path]) -> TrackMenuItem | None:
        if len(paths) != 1:
            return None
        return TrackMenuItem(
            key="artist_images",
            group=COVERS,
            text=words.LIBRARY_ARTIST_IMAGES(),
            tooltip=words.LIBRARY_ARTIST_IMAGES_TIP(),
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
            text=words.LIBRARY_SIDECARS(),
            tooltip=(words.LIBRARY_SIDECAR_TIP() if configured else words.LIBRARY_SIDECAR_OFF()),
            trigger=open_sidecars,
            enabled=configured,
            single=True,
        )

    def _add_to_playlist(
        self,
        paths: Sequence[Path],
        *,
        albums: Sequence[Any] = (),
        pending: FilteredPaths | None = None,
    ) -> TrackMenuItem:
        from beatneat.ui import messages_inbox as inbox
        from beatneat.ui.add_to_playlist import AddToPlaylist
        from beatneat.ui.inbox_settings import context

        selected = tuple(paths)
        entries = tuple(albums)
        count = pending.count if pending else sum(a.tracks for a in entries) or len(selected)

        def opened(files: tuple[Path, ...]) -> None:
            if not files or len(files) != count:
                self._status(words.LIBRARY_MENU_SOME())
                return
            window = self._window
            dialog = AddToPlaylist(
                files, context(window), window._create_ui_automation_service, window
            )
            dialog.exec()
            if dialog.receipt:
                window.activity_workspace.show_inbox_runs(
                    [dialog.receipt],
                    window._create_ui_automation_service,
                    writable=dialog.ctx.may_write,
                )

        def launch() -> None:
            # Only a window that writes adds songs here; the click asks whether to switch.
            if self._window.writer_lease_controller.change_refused(
                self._status, action="add songs to a playlist", retry=launch
            ):
                return
            if entries:
                self._window.albums_controller.read_paths(entries, "tool", opened=opened)
            elif pending:
                self._with_paths(pending, opened)
            else:
                opened(selected)

        return TrackMenuItem(
            key="add_to_playlist",
            group=PLEX,
            text=inbox.INBOX_ADD_LIST(),
            trigger=launch,
            tooltip=inbox.INBOX_ADD_LIST(),
            enabled=bool(count),
            changes="records",
            writer_blocker=self.server_change_blocker,
        )

    def _plex_playlist_item(
        self,
        paths: Sequence[Path],
        *,
        origin: Workspace = Workspace.LIBRARY,
        pending: FilteredPaths | None = None,
    ) -> TrackMenuItem:
        selected = tuple(paths)
        source = words.LIBRARY_REVIEW() if origin == Workspace.REVIEW else words.NAV_LIBRARY()
        mappings = self._window._user_settings.media_server_navidrome.mappings
        blocker = None if mappings else self._window.plex_sync_controller.plex_setup_blocker()
        tool = self._window.tools_wiring.open_plex_playlists
        trigger: Callable[[], object]
        if pending:
            trigger = partial(self._with_paths, pending, lambda files: tool(paths=files))
        else:
            trigger = (
                partial(tool, paths=selected)
                if selected
                else partial(tool, paths=(), origin=origin)
            )
        return TrackMenuItem(
            key="plex_playlists",
            group=PLEX,
            text=words.LIBRARY_PLAYLISTS_BLOCKED(action=words.LIBRARY_PLAYLISTS(), reason=blocker)
            if blocker
            else words.LIBRARY_PLAYLISTS(),
            tooltip=(
                blocker
                or (
                    words.LIBRARY_PLAYLIST_NEW()
                    if selected or pending
                    else words.LIBRARY_PLAYLIST_RULES(source=source)
                )
            ),
            trigger=trigger,
            enabled=blocker is None,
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

    def _library_rename_item(
        self, paths: Sequence[Path], *, pending: FilteredPaths | None = None
    ) -> TrackMenuItem:
        """Rename exactly the Library's selection (Review's Rename, scoped to Library)."""

        count = pending.count if pending else len(paths)
        rename = self._window.filename_rename_controller.rename_library_selection
        ready, tooltip = self._window.library_actions_controller.rename_readiness(count, "Library")
        return TrackMenuItem(
            key="rename",
            group=FILES,
            text=_menu_action(count, words.LIBRARY_MENU_RENAME, words.LIBRARY_MANY_MENU_RENAME),
            trigger=partial(self._with_paths, pending, rename)
            if pending
            else partial(rename, tuple(paths)),
            enabled=ready,
            tooltip=(words.LIBRARY_RENAME_TIP() if ready else tooltip),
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
                text=words.LIBRARY_WHY(),
                trigger=lambda: window.review_workspace.set_why_expanded(True),
                single=True,
                tooltip=words.LIBRARY_WHY_TIP(),
            ),
            mirror(
                window.review_workspace.inspector_toggle_button,
                key="toggle_evidence",
                group=PLAY,
                requires_selection=False,
            ),
            *self._review_evidence_items(),
            mirror(
                page.review_album_action,
                key="review_album",
                group=IDENTIFY,
                text=words.LIBRARY_REVIEW_ALBUM(),
            ),
            self._server_item(
                mirror(
                    page.research_selected_review_action,
                    key="research_again",
                    group=IDENTIFY,
                    text=_menu_action(
                        count, words.LIBRARY_MENU_AGAIN, words.LIBRARY_MANY_MENU_AGAIN
                    ),
                    changes="records",
                ),
            ),
            mirror(
                page.analyze_cohort_button,
                key="analyze_cohort",
                group=IDENTIFY,
                text=words.LIBRARY_ANALYZE(),
            ),
            self._server_item(
                mirror(
                    page.recheck_selected_albums_action,
                    key="recheck_albums",
                    group=IDENTIFY,
                    text=words.LIBRARY_CHECK_ALBUMS(),
                    changes="records",
                ),
            ),
            *self.paused_server_job_items(),
            mirror(
                page.search_musicbrainz_button,
                key="search_musicbrainz",
                group=IDENTIFY,
                text=words.LIBRARY_SEARCH_MB(),
                single=True,
            ),
            mirror(
                page.search_discogs_button,
                key="search_discogs",
                group=IDENTIFY,
                text=words.LIBRARY_SEARCH_DISCOGS(),
                single=True,
            ),
            mirror(
                page.open_provider_source_button,
                key="provider_source",
                group=IDENTIFY,
                text=words.LIBRARY_PROVIDER_PAGE(),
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
                        words.LIBRARY_MINE()
                        if page.review_inline_values.target is not None
                        else _menu_action(
                            count, words.LIBRARY_MENU_ALLOW, words.LIBRARY_MANY_MENU_ALLOW
                        )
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
                    text=_menu_action(count, words.LIBRARY_MENU_BOTH, words.LIBRARY_MANY_MENU_BOTH),
                    changes="files",
                ),
                count,
            ),
            self._server_item(
                mirror(
                    page.approve_values_action,
                    key="approve_values",
                    group=TAGS,
                    text=words.LIBRARY_MINE_MORE(),
                    changes="records",
                    single=True,
                    shortcut="C",
                ),
                server_tooltip=words.LIBRARY_MINE_SERVER(),
            ),
            self._server_item(
                mirror(
                    page.review_letters_action, key="repair_letters", group=TAGS, changes="files"
                )
            ),
            self._single_server_decision_item(
                mirror(
                    page.reject_button,
                    key="keep_as_is",
                    group=TAGS,
                    text=_menu_action(count, words.LIBRARY_MENU_KEEP, words.LIBRARY_MANY_MENU_KEEP),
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
                text=words.LIBRARY_MENU_SKIP(),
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
                    text=_menu_action(
                        count, words.LIBRARY_MENU_APPLY, words.LIBRARY_MANY_MENU_APPLY
                    ),
                    changes="files",
                ),
            ),
            self._server_item(
                mirror(
                    page.write_cover_only_button,
                    key="write_cover",
                    group=COVERS,
                    text=words.LIBRARY_WRITE_COVER(),
                    changes="files",
                ),
                server_tooltip=words.LIBRARY_MENU_COVER_TIP(),
            ),
            mirror(
                page.lookup_cover_art_button,
                key="find_cover",
                group=COVERS,
                text=words.LIBRARY_BETTER(),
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
                    text=words.LIBRARY_EMBED(),
                    changes="files",
                ),
                server_read_only_reason("write the chosen cover"),
            ),
            self._review_rename_item(paths),
            self._server_item(
                mirror(
                    page.recycle_selected_review_action,
                    key="recycle",
                    group=FILES,
                    text=words.LIBRARY_MENU_REMOVE(n=count),
                    changes="files",
                )
            ),
            self.plex_sync_paths_item(paths),
            self._add_to_playlist(paths),
            self._plex_playlist_item(paths, origin=Workspace.REVIEW),
            self._plex_nfo_item(paths, origin=Workspace.REVIEW),
            self.last_change_undo_item(paths),
            self.last_cover_undo_item(paths),
            self.show_in_activity_item(paths),
        ]
        from beatneat.ui import messages_pages as pages

        common = {
            "add_to_playlist",
            "play",
            "stop",
            "open_folder",
            "show_in_library",
            "why_proposal",
            "approve",
            "approve_and_apply",
            "keep_as_is",
            "skip",
            "undo_decision",
            "apply",
            "approve_values",
        }
        present = [item for item in items if item is not None]
        first = [item for item in present if item.key in common or item.children]
        first.append(self._song_tools(paths))
        research = tuple(
            item for item in present if item not in first and item.group in {PLAY, IDENTIFY}
        )
        rest = tuple(item for item in present if item not in first and item not in research)
        for key, group, title, children in (
            ("review_research", IDENTIFY, pages.REVIEW_RESEARCH_MENU(), research),
            ("more", TAGS, words.LIBRARY_MORE(), rest),
        ):
            if children:
                first.append(
                    TrackMenuItem(
                        key,
                        group,
                        title,
                        lambda: None,
                        children=children,
                        requires_selection=all(child.requires_selection for child in children),
                    )
                )
        return TrackMenuSpec("review", count, first)

    def _review_rename_item(self, paths: tuple[Path, ...]) -> TrackMenuItem | None:
        window = self._window
        item = mirror(
            window.review_page.rename_selected_review_action,
            key="rename",
            group=FILES,
            text=_menu_action(
                len(paths), words.LIBRARY_MENU_RENAME, words.LIBRARY_MANY_MENU_RENAME
            ),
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
                return None if len(rows) == 1 else words.LIBRARY_WITHDRAW_ONE()
            return self.change_blocker(changes)

        return TrackMenuItem(
            key="undo_decision",
            group=TAGS,
            text=_menu_action(
                approved or 1, words.LIBRARY_MENU_WITHDRAW, words.LIBRARY_MANY_MENU_WITHDRAW
            ),
            trigger=queue.withdraw_selected_approval,
            enabled=approved > 0,
            tooltip=(words.LIBRARY_WITHDRAW_TIP() if approved else words.LIBRARY_WITHDRAW_SELECT()),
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
            text=words.LIBRARY_RECORD(),
            trigger=lambda: None,
            enabled=menu.isEnabled() and any(child.enabled for child in children),
            tooltip=next((child.tooltip for child in children if not child.enabled), ""),
            changes="records",
            children=children,
            writer_blocker=blocker,
        )

    # -- the Albums view -----------------------------------------------------------------------

    def album_sidecars(self, albums: Sequence[Any]) -> TrackMenuItem:
        """Use the selected album's own tracks, never the previous Library selection."""
        window = self._window
        entries = tuple(albums)
        settings = window._user_settings
        enabled = len(entries) == 1 and settings.plex_music_nfo_enabled and settings.plex_enabled
        if len(entries) != 1:
            hint = words.LIBRARY_ALBUM_JUST_ONE
        elif not settings.plex_music_nfo_enabled:
            hint = words.LIBRARY_SIDECAR_OFF
        elif not settings.plex_enabled:
            hint = words.SETUP_PLEX_OFF
        else:
            hint = words.LIBRARY_SIDECAR_TIP

        def opened(paths: tuple[Path, ...]) -> None:
            if (
                paths
                and len(paths) == entries[0].tracks
                and len({path.parent for path in paths}) == 1
            ):
                window.tools_wiring.open_plex_sidecars_for_track(paths[0], origin=Workspace.LIBRARY)
            else:
                self._status(words.LIBRARY_MENU_ONE())

        def show() -> None:
            if enabled:
                window.albums_controller.read_paths(entries, "tool", opened=opened)

        return TrackMenuItem(
            "plex_music_sidecars",
            PLEX,
            words.LIBRARY_SIDECARS(),
            show,
            enabled=enabled,
            tooltip=hint(),
        )

    def albums_menu(self) -> TrackMenuSpec | None:
        window = self._window
        view = window.albums_view
        controller = window.albums_controller
        entries = controller.selected_entries()
        if not entries:
            return None
        count = len(entries)
        items: list[TrackMenuItem | None] = [
            mirror(view.play_button, key="play", group=PLAY, text=words.LIBRARY_FIRST_TRACK()),
            self.stop_item(),
            self._album_folder_item(entries),
            mirror(
                view.show_tracks_button,
                key="show_tracks",
                group=PLAY,
                text=words.LIBRARY_MENU_LIBRARY(),
            ),
            mirror(view.show_in_review_button, key="show_in_review", group=PLAY),
            self._album_copy_item(entries),
            self._add_to_playlist((), albums=entries),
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
                text=words.LIBRARY_ALBUM_ART(),
            ),
            mirror(view.recycle_button, key="recycle", group=FILES, changes="files"),
            mirror(view.sync_plex_button, key="sync_plex", group=PLEX, changes="records"),
            self.album_sidecars(entries),
        ]
        items.append(self._song_tools((), albums=entries))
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
            mirror(more.get("play"), key="play", group=PLAY, text=words.LIBRARY_FIRST_TRACK()),
            self.stop_item(),
            self._album_folder_item(entries[:1]),
            mirror(
                details.show_tracks_button,
                key="show_tracks",
                group=PLAY,
                text=words.LIBRARY_MENU_LIBRARY(),
            ),
            mirror(more.get("show_in_review"), key="show_in_review", group=PLAY),
            self._album_copy_item(entries[:1]),
            self._add_to_playlist((), albums=entries[:1]),
            mirror(details.research_button, key="research", group=IDENTIFY, changes="records"),
            mirror(more.get("identify"), key="identify", group=IDENTIFY, changes="records"),
            mirror(details.main_cover_button, key="main_cover", group=COVERS, changes="files"),
            mirror(details.choose_cover_button, key="choose_cover", group=COVERS, changes="files"),
            mirror(more.get("stand_in"), key="stand_in", group=COVERS, changes="files"),
            mirror(
                more.get("folder_posters"),
                key="folder_posters",
                group=COVERS,
                text=words.LIBRARY_ALBUM_ART(),
            ),
            mirror(more.get("sync_plex"), key="sync_plex", group=PLEX, changes="records"),
            self.album_sidecars(entries[:1]),
        ]
        items.append(self._song_tools((), albums=entries[:1]))
        return TrackMenuSpec("albumDetails", 1, items)

    def _album_folder_item(self, entries: Sequence[Any]) -> TrackMenuItem:
        def open_folder() -> None:
            def opened(name: str, _n: int) -> None:
                self.open_folder_item((Path(name),)).trigger()

            self._window.albums_controller.read_paths(entries[:1], "open_folder", opened)

        return TrackMenuItem(
            key="open_folder",
            group=PLAY,
            text=words.LIBRARY_ALBUM_FOLDER(),
            trigger=open_folder,
            single=True,
            tooltip=words.LIBRARY_ALBUM_FOLDER_TIP(),
        )

    def _album_copy_item(self, entries: Sequence[Any]) -> TrackMenuItem:
        tracks = sum(int(getattr(entry, "tracks", 0)) for entry in entries)

        def copy() -> None:
            def copied(text: str, count: int) -> None:
                QGuiApplication.clipboard().setText(text)
                self._status(
                    words.LIBRARY_COPIED() if count == 1 else words.LIBRARY_MENU_COPIED(n=count)
                )

            self._window.albums_controller.read_paths(entries, "copy", copied)

        return TrackMenuItem(
            key="copy_path",
            group=PLAY,
            text=_menu_action(
                tracks, words.LIBRARY_MENU_ALBUM_COPY, words.LIBRARY_MANY_MENU_ALBUM_COPY
            ),
            trigger=copy,
            tooltip=words.LIBRARY_ALBUM_COPY_TIP(),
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
            else mirror(kept.play_button, key="play", group=PLAY, text=words.LIBRARY_KEPT()),
            self.stop_item(),
            None if kept is None else self.open_folder_item([Path(kept.copy.path)]),
            self.show_in_library_item(paths, source="Duplicates"),
            self._add_to_playlist(paths),
            self.copy_paths_item(paths),
            *self._keep_items(comparison.keep_menu.actions()),
            mirror(comparison.byte_check_button, key="byte_check", group=FILES),
            mirror(comparison.remove_button, key="remove_copies", group=FILES, changes="files"),
        ]
        items.append(self._song_tools(paths))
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
                if not action.isSeparator() and action.data() == card.copy.path
            ]
            check = card.remove_check
            items: list[TrackMenuItem | None] = [
                mirror(card.play_button, key="play", group=PLAY, text=words.LIBRARY_PLAY_COPY()),
                self.spectrogram_item([path]),
                self.stop_item(),
                self.open_folder_item([path]),
                self.show_in_library_item([path], source="Duplicates"),
                self._add_to_playlist([path]),
                self.copy_paths_item([path]),
                *[
                    mirror(action, key="keep_this", group=TAGS, text=words.LIBRARY_KEEP_INSTEAD())
                    for action in keep[:1]
                ],
                None
                if check is None
                else mirror(
                    check,
                    key="mark_remove",
                    group=FILES,
                    text=words.LIBRARY_KEEP_COPY()
                    if check.isChecked()
                    else words.LIBRARY_MARK_COPY(),
                ),
                mirror(comparison.remove_button, key="remove_copies", group=FILES, changes="files"),
            ]
            items.append(self._song_tools([path]))
            return TrackMenuSpec("duplicateCopy", 1, items)

        install_track_menu(
            card, provider, blocker=self.change_blocker, status=self._status, ask=self._ask
        )

    def attach_look_alike_copy(self, card: CopyPanel) -> None:
        """One copy of Fingerprint look-alikes: play it, show it, keep it or mark it to remove."""

        def provider() -> TrackMenuSpec | None:
            page = self._window.look_alikes_controller.page
            if page is None or not shiboken6.isValid(card):
                return None
            keep, remove = card.choice.button("keep"), card.choice.button("remove")
            marked = remove is not None and remove.isChecked()
            paths = [card.path]
            items: list[TrackMenuItem | None] = [
                mirror(card.play_button, key="play", group=PLAY, text=words.LIBRARY_PLAY_COPY()),
                self.spectrogram_item(paths),
                self.stop_item(),
                self.open_folder_item(paths),
                self.show_in_library_item(paths, source="Tools"),
                self.copy_paths_item(paths),
            ]
            if page.removable_paths is not None and card.path not in page.removable_paths:
                return TrackMenuSpec("lookAlikes", 1, items)
            items.extend(
                [
                    None
                    if card.choice.isHidden()
                    else mirror(
                        keep if marked else remove,
                        key="mark_remove",
                        group=FILES,
                        text=words.LIBRARY_KEEP_COPY() if marked else words.LIBRARY_MARK_COPY(),
                    ),
                    mirror(
                        page.bar.apply_button, key="remove_copies", group=FILES, changes="files"
                    ),
                    None
                    if page.bar.done.isHidden()
                    else mirror(
                        page.bar.undo_button, key="undo_removal", group=UNDO, changes="files"
                    ),
                ]
            )
            items.append(self._song_tools(paths))
            return TrackMenuSpec("lookAlikes", 1, items)

        install_track_menu(
            card, provider, blocker=self.change_blocker, status=self._status, ask=self._ask
        )

    # -- a tool's results ----------------------------------------------------------------------

    def attach_tool_run(self, page: ToolRunPage, name: str = "toolRun") -> None:
        """A tool's results: the row's file (tools whose rows are files) and its values."""

        from beatneat.ui.tool_inspector import InspectorAction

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
            elif _is_a_file(adapter, row):
                items.extend(self.path_items([Path(row.key)], source="Tools"))
            for position, value in enumerate(row.choices):
                items.append(
                    TrackMenuItem(
                        key=f"choice_{position}",
                        group=TAGS,
                        text=words.LIBRARY_MENU_USE(value=str(value)),
                        trigger=partial(page.choose, row, value),
                        tooltip=words.LIBRARY_CHOICE_TIP(),
                    )
                )
            if not any(item is not None for item in items):
                return None
            return TrackMenuSpec("toolRun", 1, items)

        self._install(name, table, provider)

        def pane(row: ToolRow) -> list[InspectorAction]:
            """0.9.9: Play and Show in Library in the detail pane of a redesigned page."""

            row_paths = getattr(page.adapter, "row_paths", None)
            if callable(row_paths):
                paths = tuple(row_paths(row))
            else:
                paths = (Path(row.key),) if _is_a_file(page.adapter, row) else ()
            if not paths:
                return []
            offered = [self.show_in_library_item(paths, source="Tools")]
            if len(paths) == 1:
                offered.insert(0, self.play_item(paths))
            return [
                InspectorAction(item.text, item.trigger, item.tooltip, item.enabled)
                for item in offered
            ]

        page.row_actions = pane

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
                            text=words.LIBRARY_PLEX_ACTUAL(),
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

        install_track_menu(
            row, provider, blocker=self.change_blocker, status=self._status, ask=self._ask
        )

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
            text=words.LIBRARY_MEDIA_REFRESH(),
            tooltip=words.LIBRARY_MEDIA_REFRESH_TIP(),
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
