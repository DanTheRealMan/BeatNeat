"""What Tools opens for Plex and the media servers (0.9.9).

``*_TOOLS`` are the group's adapters on the shared tool page. ``*_OPENERS`` say what every other
key opens; each opener is a function of the window's ``ToolsWiring``, which keeps the pages and
jobs. One file for each group, so tools of different groups can move to the redesigned page side
by side: change the opener of your tool here, not in ``tools_wiring.py``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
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
    ServerTask,
)
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.plex_artists_tool import PlexArtistsTool

if TYPE_CHECKING:
    from beatneat.db.engine import SessionFactory
    from beatneat.db.left_out_files import LeftOutFiles
    from beatneat.db.sync_tracks import ListedTracks
    from beatneat.domain.playlist_source_filters import PlaylistSourceFilter
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.playlists_page import PlaylistsPage
    from beatneat.ui.plex_playlists_dialog import PlexPlaylistsDialog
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
        form.preset_settings.clicked.connect(
            lambda: window.navigation_controller.setup_open_settings("tool_sync_compare")
        )
        wiring._plex_sync_form = form
    if form.busy or controller.owns_tool_job(form):
        wiring.show_tool_form(form)
        return
    form.compare_preset.setCurrentIndex(
        form.compare_preset.findData(window._user_settings.tool_sync_compare)
    )
    form.prepared = scope == "prepared" and bool(paths)
    if form.prepared:
        scope = "tracks"
    controller.chosen_tracks = paths
    form.set_scope(
        controller.selected_track_count(),
        () if form.prepared else controller.selected_sync_roots(),
        ()
        if form.prepared
        else tuple(root.path.absolute() for root in window.scan_controller.roots_from_model()),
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


def show_playlist_recovery(window: Any, rows: list[dict[str, Any]]) -> None:
    """The same journal warning on Home and on the startup workspace."""
    from beatneat.ui import messages_tools_plex as words
    from beatneat.ui.shell_banners import BannerAction, BannerSpec

    key = "playlist_recovery"
    pending = [row for row in rows if str(row.get("playlist", "")).startswith("plex:")]
    if not pending:
        window.banners.area.remove(key)
        return

    def open_arrange() -> None:
        page = _playlists_page(window.tools_wiring)
        page.show_view("arrange")
        window.tools_wiring.show_tool_form(page)

    text = "\n".join(
        f"{words.LISTS_UNFINISHED(name=row['name'])} {row['message']}" for row in pending
    )
    window.banners.show(
        BannerSpec(
            key,
            "danger",
            words.LISTS_RECOVER(),
            text,
            (BannerAction(words.LISTS_TITLE(), open_arrange),),
            state=text,
        )
    )


def _playlists_page(wiring: ToolsWiring) -> PlaylistsPage:
    """The Playlists page, made on its first use."""

    from beatneat.ui.playlists_page import PlaylistsPage

    if wiring._playlists_page is not None:
        return wiring._playlists_page
    window = wiring._window
    window.lazy_pages.ensure(Workspace.TOOLS)
    pages = window.tools_workspace.pages
    page = wiring._playlists_page = PlaylistsPage(
        wiring._page_service,
        build=lambda: _recipe_builder(wiring, _BuilderScope()),
        session_factory=window._session_factory,
        parent=pages,
    )
    page.settings_requested.connect(window.navigation_controller.setup_open_settings)
    page.recovery_changed.connect(lambda rows: show_playlist_recovery(window, rows))

    def made() -> None:
        # A page that shows already got the window's finishing touches before its builder came.
        # Otherwise both get them together.
        if pages.indexOf(page) >= 0:
            window.tools_workspace.widgets_built.emit(page.builder)

    page.builder_made.connect(made)
    return page


def open_playlists(
    wiring: ToolsWiring,
    *,
    filters: Mapping[str, Any] | None = None,
    origin: tuple[str, Callable[[], None]] | None = None,
) -> None:
    """The Playlists page. It opens in a read-only window too: looking only reads, and every
    click that writes asks first. ``filters``: what an old name of the tool stood for."""

    wanted = dict(filters or {})
    if wanted.get("view") == "build":
        wiring.open_plex_playlists()
        return
    page = _playlists_page(wiring)
    if wanted.get("switch") == "repeats":
        page.turn_on_repeats()
    wiring.show_tool_form(page)


@dataclass(frozen=True, slots=True)
class _BuilderScope:
    """What the recipe builder starts from: tracks picked elsewhere, or a view's filter."""

    paths: tuple[Path, ...] = ()
    from_selection: bool = False
    source_filter: PlaylistSourceFilter | None = None


def _recipe_builder(wiring: ToolsWiring, scope: _BuilderScope) -> PlexPlaylistsDialog:
    from beatneat.ui.plex_playlists_dialog import PlexPlaylistsDialog

    builder = wiring._playlists_dialog = PlexPlaylistsDialog(
        wiring._page_service,
        paths=scope.paths,
        from_selection=scope.from_selection,
        source_filter=scope.source_filter,
        session_factory=wiring._window._session_factory,
    )

    def current_selection() -> tuple[Path, ...]:
        return tuple(wiring._window.library_actions_controller.selected_inventory_paths())

    builder.current_selection = current_selection
    builder.default_order = lambda: wiring._window._user_settings.tool_playlist_order
    builder.sync_requested.connect(wiring.open_plex_sync_scope)
    builder.library_requested.connect(
        lambda: wiring._window.navigation.setCurrentRow(Workspace.LIBRARY)
    )
    builder.repeats_requested.connect(lambda _key: _playlists_page(wiring).turn_on_repeats())
    if not scope.paths and not scope.source_filter:
        builder._paths = current_selection() or ()
    return builder


def _open_plex_artist(window: MainWindow, name: str) -> None:
    """Plex artist items, with this artist of Plex looked up."""

    window.navigation.setCurrentRow(Workspace.TOOLS)
    window.lazy_pages.ensure(Workspace.TOOLS)
    window.tools_workspace.open_tool("plex_artists", filters={"artists": name}, audit_on_open=True)


def open_plex_playlists(
    wiring: ToolsWiring, *, paths: tuple[Path, ...] | None = None, origin: Workspace | None = None
) -> None:
    """Build, the recipe builder of the Playlists page, over the picked tracks or a view."""

    from beatneat.domain.playlist_source_filters import PlaylistLibraryScope
    from beatneat.ui.playlists_page import BUILD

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

    page = _playlists_page(wiring)
    scope = _BuilderScope(tuple(paths), from_selection, source_filter)
    builder = wiring._playlists_dialog
    if builder is None:
        page.build = lambda: _recipe_builder(wiring, scope)
        builder = page.builder
    else:
        builder.reload_scope(
            scope.paths, from_selection=from_selection, source_filter=source_filter
        )
    page.show_view(BUILD)
    wiring.show_tool_form(page)


def open_plex_sidecars(wiring: ToolsWiring) -> None:
    """The selected track's sidecar. Without the setting, or with none or several tracks
    selected, the page opens too and says what it needs."""

    selection = wiring._window.library_actions_controller
    count = selection.inventory_selection_count()
    paths = selection.selected_inventory_paths() if count else ()
    page = _sidecars_page(wiring)
    page.setProperty("fromLibrary", False)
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
    page.setProperty(
        "fromLibrary",
        (origin if origin is not None else window.navigation.currentRow()) == Workspace.LIBRARY,
    )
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
    tools = wiring._window.tools_workspace
    page = tools.pages.currentWidget()
    adapter = tools.run_page.adapter if tools.run_page_built and page is tools.run_page else None
    field = (
        adapter.connection_setting if isinstance(adapter, ServerTask) else "media_server_jellyfin"
    )
    wiring._window.navigation_controller.setup_open_settings(field)


def sync_plex_folders(wiring: ToolsWiring) -> None:
    wiring._window.plex_sync_controller.start_manual_plex_folder_sync()


def show_history(wiring: ToolsWiring) -> None:
    wiring._window.shell.open_history()


# The group's tools on the shared tool page (``tool_catalog.ADAPTERS``).
PLEX_TOOLS: Final[tuple[Any, ...]] = (
    PlexArtistsTool(),
    AlbumDuplicatesTool(),
    MediaServersHome(),
)

# What the other keys of the group open.
PLEX_OPENERS: Final[dict[str, Callable[..., object]]] = {
    "plex_sync": lambda wiring: wiring.open_plex_sync_scope(),
    "plex_folder_sync": sync_plex_folders,
    "plex_sidecars": lambda wiring: wiring.open_plex_sidecars(),
    "playlists": open_playlists,
    "kodi_playlist_activity": show_history,
    "media_servers_settings": lambda wiring: wiring.open_media_server_settings(),
}
