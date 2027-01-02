"""What Tools opens for names, tags and pictures (0.9.9).

``*_TOOLS`` are the group's adapters on the shared tool page. ``*_OPENERS`` say what every other
key opens; each opener is a function of the window's ``ToolsWiring``, which keeps the pages and
jobs. One file for each group, so tools of different groups can move to the redesigned page side
by side: change the opener of your tool here, not in ``tools_wiring.py``.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QTimer

from beatneat.ui import review_messages
from beatneat.ui.action_availability import ReadOnlyReason
from beatneat.ui.artist_names_tool import ArtistNamesTool
from beatneat.ui.content_mismatch_tool import ContentMismatchTool
from beatneat.ui.earlier_writes_tools import CommentFramesTool, CreditsTool
from beatneat.ui.missing_albums_tool import MissingAlbumsTool
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.release_ids_tool import ReleaseIdsTool
from beatneat.ui.rolled_back_approvals_tool import RolledBackApprovalsTool
from beatneat.ui.tool_adapters_folder_art import FolderArtworkTool

if TYPE_CHECKING:
    from beatneat.ui.genres_page import GenresPage
    from beatneat.ui.musicbrainz_recheck_page import MusicBrainzRecheckPage
    from beatneat.ui.tools_wiring import ToolsWiring


def open_folder_art(wiring: ToolsWiring) -> None:
    """Open Folder artwork with the Library selection or the configured starting folder."""

    record = wiring._window.library_actions_controller.first_selected_inventory_record()
    if record is not None:
        wiring.open_folder_art_for(Path(record.path).parent)
        return
    default_folder = wiring._window._user_settings.default_library_location
    wiring.open_folder_art_for(Path(default_folder) if default_folder else None, recursive=True)


def open_folder_art_for(
    wiring: ToolsWiring, folder: Path | None, *, origin: str = "Library", recursive: bool = False
) -> None:
    """Open the five-step page scoped to one Library or Albums folder."""

    window = wiring._window
    window.navigation.setCurrentRow(Workspace.TOOLS)
    window.lazy_pages.ensure(Workspace.TOOLS)
    window.tools_workspace.open_tool(
        "folder_art",
        filters={"folder": None if folder is None else str(folder), "recursive": recursive},
        origin=(origin, lambda: window.navigation.setCurrentRow(Workspace.LIBRARY)),
        audit_on_open=origin == "Albums" and folder is not None and not recursive,
    )


def show_genres_page(wiring: ToolsWiring) -> GenresPage:
    """Open Genres with its current plan and repair progress."""

    window = wiring._window
    window.navigation.setCurrentRow(Workspace.TOOLS)
    window.lazy_pages.ensure(Workspace.TOOLS)
    return window.tools_workspace.show_genres()


def genres_write_blocker(wiring: ToolsWiring, action: str, retry: Callable[[], None]) -> str | None:
    """Why Genres can't write now. Only this window repairs genres, so it needs writing here also
    while the background server writes."""

    lease = wiring._window.writer_lease_controller
    reason = lease.unrouted_tool_reason(action)
    if isinstance(reason, ReadOnlyReason):
        reason.ask = partial(lease.ask_to_write, action, retry=retry)
    return reason


def connect_genres_page(wiring: ToolsWiring, page: GenresPage) -> None:
    """What the Genres page asks of the window: why it can't write, Settings and Activity. The
    page calls this when it is first shown (Tools builds the page itself)."""

    window = wiring._window
    page.write_blocker = partial(genres_write_blocker, wiring)

    def open_rules() -> None:
        from beatneat.ui.genres_page import FIX_ORDER

        control = (
            "genreHierarchyComboBox"
            if page.fix_choice.currentData() == FIX_ORDER
            else "junkGenresEdit"
        )
        window._open_documented_setting("names", control)
        settings = window.settings_workspace
        target = settings.find_control(control)
        group = settings.group_stack.currentIndex()
        status = settings.search_status.text()

        def focus_rule() -> None:
            # Opening Settings can rebuild the group and fold its advanced rows.
            if (
                window.navigation.currentRow() == Workspace.SETTINGS
                and settings.group_stack.currentIndex() == group
                and settings.search_status.text() == status
                and target is not None
                and target.visibleRegion().isEmpty()
            ):
                settings.open_setting("names", control)

        QTimer.singleShot(250, window, focus_rule)

    page.connect_window(
        settings=open_rules,
        activity=lambda: window.shell.open_history(),
        reads=window._create_ui_automation_service,
    )
    forms = window.tools_workspace._tool_forms
    if page not in forms:
        forms.append(page)  # its notice follows whether this window writes
    page.refresh_write_access()


def show_research_page(wiring: ToolsWiring, origin: Workspace = Workspace.TOOLS) -> None:
    """Research, on the redesigned page since 0.9.9: which tracks, the run and its results."""

    window = wiring._window
    window.navigation.setCurrentRow(Workspace.TOOLS)
    window.lazy_pages.ensure(Workspace.TOOLS)
    back = None
    if origin != Workspace.TOOLS:
        name = {Workspace.LIBRARY: "Library", Workspace.REVIEW: "Review"}.get(origin)
        if name is not None:
            back = (name, lambda: window.navigation.setCurrentRow(origin))
    # Shown like every other page of a tool, so it learns whether this window may write.
    window.tools_workspace.show_tool_form(window.research_workspace, back)
    window.identification_controller.research_page_shown()


def open_musicbrainz_recheck(wiring: ToolsWiring, *, named: tuple[Path, ...] = ()) -> None:
    """Tools > Tags and names > Check matched tracks against MusicBrainz (0.8.61; 0.9.9: a page
    in Tools). Leaving it keeps the check running. Its new proposals refresh Review (those
    tracks) and Home."""

    if wiring._closed:
        return
    page = wiring._musicbrainz_recheck_dialog
    if page is None:
        page = _musicbrainz_recheck_page(wiring)
        wiring._musicbrainz_recheck_dialog = page
    page.open_selection(
        named or wiring._window.library_actions_controller.selected_inventory_paths()
    )
    wiring.show_tool_form(page)


def _musicbrainz_recheck_page(wiring: ToolsWiring) -> MusicBrainzRecheckPage:
    from beatneat.ui.musicbrainz_recheck_page import AGE_SETTING, MusicBrainzRecheckPage
    from beatneat.ui.operation_run_job import OperationCall

    window, lease = wiring._window, wiring._window.writer_lease_controller
    factory = window._create_ui_automation_service
    # The background server's own save, while it writes.
    server = OperationCall(wiring, factory, server_factory=lease.connect_tool_server)
    server.succeeded.connect(lambda _phase, _result: saved_there(None))
    server.failed.connect(lambda _phase, message: saved_there(message))
    asked: list[tuple[str, Callable[[str | None], None]]] = []

    def saved_there(problem: str | None) -> None:
        value, answer = asked.pop()
        if problem is None:
            window.settings_form.show_saved_choice(AGE_SETTING, value)
        answer(problem)

    def save_age(value: str, answer: Callable[[str | None], None]) -> None:
        if lease.tool_server_holder() is not None and not asked:
            asked.append((value, answer))
            server.call("settings.update", {"changes": {AGE_SETTING: value}})
        # No server can save it: a window that only reads asks to write first.
        elif asked or wiring._refuse_specialized_tool(
            review_messages.MATCHES_AGE_ACTION(), retry=lambda: page.choose_age(value)
        ):
            answer("")
        else:
            answer(window.settings_form.save_choice(AGE_SETTING, value))

    page = MusicBrainzRecheckPage(
        wiring.musicbrainz_recheck_job(),
        OperationCall(wiring, factory, writes=False),
        OperationCall(wiring, factory, writes=False),
        OperationCall(wiring, factory, writes=False),
        save_age=save_age,
    )
    page.lookup_requested.connect(wiring.switch_research_part)
    page.proposals_changed.connect(wiring._musicbrainz_proposals)
    page.open_review.connect(lambda paths: _open_in_review(wiring, paths))
    page.research_requested.connect(
        lambda paths: window.identification_controller.open_research_for_paths(paths)
    )
    page.settings_requested.connect(
        lambda: window.navigation_controller.setup_open_settings("musicbrainz_enabled")
    )
    return page


def _open_in_review(wiring: ToolsWiring, paths: tuple[Path, ...]) -> None:
    """Review with these tracks' proposals selected; without any, Review as it is."""

    window = wiring._window
    if paths:
        window.library_page.show_paths_in_review(paths, proposals_wait=True, research=True)
    else:
        window.navigation.setCurrentRow(Workspace.REVIEW)


def open_missing_albums(
    wiring: ToolsWiring, artist: str, origin: Workspace = Workspace.LIBRARY
) -> None:
    """An artist from Library fills the search box. Only Check starts a search."""

    window = wiring._window
    window.navigation.setCurrentRow(Workspace.TOOLS)
    window.lazy_pages.ensure(Workspace.TOOLS)
    back = (origin.name.title(), lambda: window.navigation.setCurrentRow(origin))
    window.tools_workspace.open_tool(
        "missing_albums",
        filters={"artist": artist},
        origin=back,
    )


def open_cover_tool(wiring: ToolsWiring) -> None:
    window = wiring._window
    paths = window.library_actions_controller.selected_inventory_paths()
    window.reviewer_decisions_controller.open_cover_tool(
        paths=paths, origin=Workspace.LIBRARY if paths else Workspace.TOOLS
    )


def open_cover_facts(wiring: ToolsWiring) -> None:
    wiring._window.open_cover_facts_dialog()


# The group's tools on the shared tool page (``tool_catalog.ADAPTERS``).
TAG_TOOLS: Final[tuple[Any, ...]] = (
    ArtistNamesTool(),
    ReleaseIdsTool(),
    CreditsTool(),
    CommentFramesTool(),
    ContentMismatchTool(),
    MissingAlbumsTool(),
    RolledBackApprovalsTool(),
    FolderArtworkTool(),
)

# What the other keys of the group open.
TAG_OPENERS: Final[dict[str, Callable[[ToolsWiring], object]]] = {
    "cover_only": open_cover_tool,
    "cover_facts": open_cover_facts,
    "research": lambda wiring: wiring.show_research_page(),
    "musicbrainz_recheck": lambda wiring: wiring.open_musicbrainz_recheck(),
}
