"""What Tools opens for Plex and the media servers (0.9.9).

``*_TOOLS`` are the group's adapters on the shared tool page. ``*_OPENERS`` say what every other
key opens; each opener is a function of the window's ``ToolsWiring``, which keeps the pages and
jobs. One file for each group, so tools of different groups can move to the redesigned page side
by side: change the opener of your tool here, not in ``tools_wiring.py``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from beatneat.ui import review_messages as msg
from beatneat.ui.album_duplicates_tool import AlbumDuplicatesTool
from beatneat.ui.media_servers_page import (
    JRIVER_PLACES,
    KODI_CLEAN,
    KODI_COVERS,
    KODI_PLAYLISTS,
    REFRESH,
    TASK,
    MediaServersHome,
)
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.plex_artists_tool import PlexArtistsTool
from beatneat.ui.plex_playlist_repeats_tool import PlexPlaylistRepeatsTool

if TYPE_CHECKING:
    from beatneat.db.engine import SessionFactory
    from beatneat.db.left_out_files import LeftOutFiles
    from beatneat.db.sync_tracks import ListedTracks
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.plex_sidecars_page import PlexSidecarsPage
    from beatneat.ui.plex_sync_rows import SyncRow
    from beatneat.ui.tool_inspector import InspectorAction
    from beatneat.ui.tools_wiring import ToolsWiring


def open_plex_sync_scope(
    wiring: ToolsWiring, scope: str = "", paths: tuple[Path, ...] = ()
) -> None:
    """Open Sync to Plex: compare a scope, tick the tracks, update Plex. ``scope`` (Library's
    menu): compare the selected "tracks" or the "folders" at once. ``paths``: the tracks of the
    albums chosen in Library, in place of its selected tracks."""

    from beatneat.ui.plex_sync_form import PlexSyncForm

    window = wiring._window
    controller = window.plex_sync_controller
    form = wiring._plex_sync_form
    if form is None:
        form = PlexSyncForm(
            controller,
            session_factory=window._session_factory,
            count_tracks=lambda roots: _count_tracks(window._session_factory, roots),
            count_left_out=lambda roots: _count_left_out(window._session_factory, roots),
            read_songs=lambda folders, tracks, tell: _read_songs(
                window._session_factory, folders, tracks, tell
            ),
            row_actions=lambda path, row: _plex_sync_actions(window, path, row),
        )
        form.library_requested.connect(lambda: window.navigation.setCurrentRow(Workspace.LIBRARY))
        form.settings_requested.connect(
            lambda: window.navigation_controller.setup_open_settings("plex_enabled")
        )
        wiring._plex_sync_form = form
    if form.busy or controller.owns_tool_job(form):
        wiring.show_tool_form(form)
        return
    controller.chosen_tracks = paths
    form.set_scope(
        controller.selected_track_count(),
        controller.selected_sync_roots(),
        tuple(root.path.absolute() for root in window.scan_controller.roots_from_model()),
        filtered=window.library_page._inventory_filtered(),
        explicit_tracks=bool(paths),
    )
    wiring.show_tool_form(form)
    if scope:
        form.compare_scope(scope)


def _count_tracks(session_factory: SessionFactory, folders: tuple[Path, ...]) -> int:
    """How many present tracks these saved folders hold: what a folder comparison reads."""

    from beatneat.db.repositories import InventoryRepository, RootRepository
    from beatneat.domain.library import InventoryFilter
    from beatneat.domain.scope import ScanRoot
    from beatneat.filesystem.path_identity import library_key

    wanted = {library_key(folder) for folder in folders}
    with session_factory() as session:
        roots = tuple(
            ScanRoot(root.path, recursive=root.recursive)
            for root in RootRepository(session).list_roots()
            if library_key(root.path.absolute()) in wanted
        )
        if not roots:
            return 0
        return InventoryRepository(session).count(
            inventory_filter=InventoryFilter(
                scope_roots=roots, scope_required=True, include_unavailable=False
            )
        )


def _count_left_out(session_factory: SessionFactory, folders: tuple[Path, ...]) -> LeftOutFiles:
    """The files of these saved folders that no comparison sees (``db/left_out_files``)."""

    from beatneat.db.left_out_files import in_folders, left_out_files

    with session_factory() as session:
        return left_out_files(session, where=(in_folders(folders),))


def _read_songs(
    session_factory: SessionFactory,
    folders: tuple[Path, ...],
    tracks: tuple[Path, ...],
    tell: Callable[[int], object],
) -> tuple[ListedTracks, list[dict[str, Any]]]:
    """The tracks of these saved folders, or the chosen ones, and what the scan left out."""

    from beatneat.automation.plex_sync_coverage import folder_gaps
    from beatneat.db.sync_tracks import folder_tracks, named_tracks

    with session_factory() as session:
        if not folders:
            return named_tracks(session, tracks, progress=tell), []
        return folder_tracks(session, folders, progress=tell), folder_gaps(session, folders)


def _plex_sync_actions(window: MainWindow, path: Path, row: SyncRow) -> list[InspectorAction]:
    """What the detail pane offers for a file; for one that still needs you, its next step."""

    from beatneat.ui.tool_inspector import InspectorAction

    controller = window.plex_sync_controller
    actions = []
    if row.kind == "artist":
        # 0.9.10: what a sync can't change, with the way to the tool that can.
        return [
            InspectorAction(
                msg.PLEX_SYNC_OPEN_ARTISTS(), lambda: _open_plex_artist(window, row.plex_value)
            )
        ]
    if row.kind == "cover":
        actions += [
            InspectorAction(
                msg.PLEX_SYNC_WRITE_COVER(),
                lambda: window.reviewer_decisions_controller.open_cover_tool(paths=(path,)),
            ),
            InspectorAction(
                msg.PLEX_SYNC_OPEN_FOLDER_ART(),
                lambda: window.tools_wiring.open_folder_art_for(path.parent, origin="Tools"),
            ),
        ]
    if row.kind == "needs":
        actions += [
            InspectorAction(
                msg.PLEX_SYNC_OPEN_REVIEW(),
                lambda: controller.open_attention_in_review(path),
                msg.PLEX_SYNC_OPEN_REVIEW_TIP(),
            ),
            InspectorAction(
                msg.PLEX_SYNC_OPEN_SETTINGS(),
                lambda: window.navigation_controller.setup_open_settings("plex_enabled"),
            ),
        ]
    menu = window.track_menu_controller
    items = (menu.play_item((path,)), menu.show_in_library_item((path,), source="Tools"))
    return actions + [
        InspectorAction(item.text, item.trigger, item.tooltip, item.enabled) for item in items
    ]


def _open_plex_artist(window: MainWindow, name: str) -> None:
    """Plex artist items, with this artist of Plex looked up."""

    window.navigation.setCurrentRow(Workspace.TOOLS)
    window.lazy_pages.ensure(Workspace.TOOLS)
    window.tools_workspace.open_tool("plex_artists", filters={"artists": name}, audit_on_open=True)


def open_plex_playlists(
    wiring: ToolsWiring, *, paths: tuple[Path, ...] | None = None, origin: Workspace | None = None
) -> None:
    """The recipe builder. It opens in a read-only window too: the preview only reads, and every
    click that writes asks first."""

    from beatneat.domain.playlist_source_filters import (
        PlaylistLibraryScope,
        PlaylistSourceFilter,
    )
    from beatneat.ui.plex_playlists_dialog import PlexPlaylistsDialog

    window = wiring._window
    from_selection = bool(paths)
    source_filter: PlaylistSourceFilter | None = None
    if not paths and origin == Workspace.LIBRARY:
        accepted = window.inventory_model.shown_filter
        accepted = replace(accepted, browse=replace(accepted.browse, plex_source=None))
        source_filter = PlaylistLibraryScope(filter=accepted)
    elif not paths and origin == Workspace.REVIEW:
        try:
            source_filter = window.review_queue_controller.playlist_filter()
        except ValueError as error:
            window.status_label.setText(str(error))
            return
    selection = window.library_actions_controller
    if paths is None:
        paths = selection.selected_inventory_paths()

    page = wiring._playlists_dialog
    if page is None:
        page = wiring._playlists_dialog = PlexPlaylistsDialog(
            wiring._page_service,
            paths=paths,
            from_selection=from_selection,
            source_filter=source_filter,
            session_factory=window._session_factory,
        )
        page.settings_requested.connect(window.navigation_controller.setup_open_settings)
        page.library_requested.connect(lambda: window.navigation.setCurrentRow(Workspace.LIBRARY))
        page.repeats_requested.connect(
            lambda key: window.tools_workspace.open_tool(
                "plex_playlist_repeats",
                adapter=PlexPlaylistRepeatsTool(focus_key=key),
                audit_on_open=True,
                origin=(msg.RECIPE_EDITOR_TITLE(), lambda: wiring.show_tool_form(page)),
            )
        )
    else:
        page.reload_scope(paths, from_selection=from_selection, source_filter=source_filter)
    wiring.show_tool_form(page)


def open_plex_sidecars(wiring: ToolsWiring) -> None:
    """The selected track's sidecar. Without the setting, or with none or several tracks
    selected, the page opens too and says what it needs."""

    selection = wiring._window.library_actions_controller
    count = selection.inventory_selection_count()
    paths = selection.selected_inventory_paths() if count else ()
    page = _sidecars_page(wiring)
    page.library_selection = lambda: (
        tuple(selection.selected_inventory_paths()) if selection.inventory_selection_count() else ()
    )
    page.open_for(
        paths[0] if len(paths) == 1 else None,
        selected=len(paths),
        first=paths[0] if len(paths) > 1 else None,
    )
    wiring.show_tool_form(page)


def open_plex_sidecars_for_track(
    wiring: ToolsWiring, path: Path, *, origin: Workspace | None = None
) -> None:
    """Check a scanned track's sidecar. Back returns to the workspace it was opened from."""

    window = wiring._window
    page = _sidecars_page(wiring)
    page.library_selection = None
    page.open_for(path)
    if origin is not None:
        window.navigation.setCurrentRow(origin)
    wiring.show_tool_form(page)


def _sidecars_page(wiring: ToolsWiring) -> PlexSidecarsPage:
    """The one page of this tool; Tools keeps it."""

    from beatneat.ui.plex_sidecars_page import PlexSidecarsPage

    window = wiring._window
    window.lazy_pages.ensure(Workspace.TOOLS)
    pages = window.tools_workspace.pages
    for index in range(pages.count()):
        if isinstance(shown := pages.widget(index), PlexSidecarsPage):
            return shown
    page = PlexSidecarsPage(
        wiring._page_service, enabled=lambda: window._user_settings.plex_music_nfo_enabled
    )
    page.settings_requested.connect(window.navigation_controller.setup_open_settings)
    page.library_requested.connect(lambda: window.navigation.setCurrentRow(Workspace.LIBRARY))
    return page


def _open_servers(
    wiring: ToolsWiring,
    filters: dict[str, str] | None = None,
    *,
    origin: tuple[str, Callable[[], None]] | None = None,
    audit: bool = False,
) -> None:
    window = wiring._window
    window.navigation.setCurrentRow(Workspace.TOOLS)
    window.lazy_pages.ensure(Workspace.TOOLS)
    window.tools_workspace.open_tool(
        "media_servers", origin=origin, filters=filters, audit_on_open=audit
    )


def open_media_servers(wiring: ToolsWiring, *, receipt_id: str | None = None) -> None:
    """Media servers. An Activity shortcut checks which servers its exact receipt can go to."""

    if receipt_id is None:
        _open_servers(wiring)
        return
    _open_servers(
        wiring,
        {TASK: REFRESH, "scope": "one", "scope_value": receipt_id},
        origin=("Activity", wiring._window.shell.open_history),
        audit=True,
    )


# 0.9.9: the four tools that became tasks of Media servers open their task there.
def open_kodi_library(wiring: ToolsWiring) -> None:
    _open_servers(wiring, {TASK: KODI_CLEAN})


def open_kodi_album_covers(wiring: ToolsWiring) -> None:
    _open_servers(wiring, {TASK: KODI_COVERS})


def open_kodi_playlists(wiring: ToolsWiring) -> None:
    _open_servers(wiring, {TASK: KODI_PLAYLISTS})


def open_jriver_playlists(wiring: ToolsWiring) -> None:
    _open_servers(wiring, {TASK: JRIVER_PLACES})


def open_media_server_settings(wiring: ToolsWiring) -> None:
    wiring._window.navigation_controller.setup_open_settings("media_server_jellyfin")


def sync_plex_folders(wiring: ToolsWiring) -> None:
    wiring._window.plex_sync_controller.start_manual_plex_folder_sync()


def show_history(wiring: ToolsWiring) -> None:
    wiring._window.shell.open_history()


# The group's tools on the shared tool page (``tool_catalog.ADAPTERS``).
PLEX_TOOLS: Final[tuple[Any, ...]] = (
    PlexArtistsTool(),
    PlexPlaylistRepeatsTool(),
    AlbumDuplicatesTool(),
    MediaServersHome(),
)

# What the other keys of the group open.
PLEX_OPENERS: Final[dict[str, Callable[[ToolsWiring], object]]] = {
    "plex_sync": lambda wiring: wiring.open_plex_sync_scope(),
    "plex_folder_sync": sync_plex_folders,
    "plex_sidecars": lambda wiring: wiring.open_plex_sidecars(),
    "plex_playlists": lambda wiring: wiring.open_plex_playlists(),
    "kodi_playlist_activity": show_history,
    "media_servers_settings": lambda wiring: wiring.open_media_server_settings(),
}
