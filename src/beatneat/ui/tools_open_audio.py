"""What Tools opens for audio files (0.9.9).

``*_TOOLS`` are the group's adapters on the shared tool page. ``*_OPENERS`` say what every other
key opens; each opener is a function of the window's ``ToolsWiring``, which keeps the pages and
jobs. One file for each group, so tools of different groups can move to the redesigned page side
by side: change the opener of your tool here, not in ``tools_wiring.py``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from beatneat.ui.backup_compare_tool import BackupCompareTool
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.repair_files_tool import FLAGGED, ONLY, SELECTED, RepairFilesTool

if TYPE_CHECKING:
    from beatneat.ui.audio_tool_page import AudioToolPage
    from beatneat.ui.measuring_page import MeasuringPage
    from beatneat.ui.mood_page import MoodPage
    from beatneat.ui.tempo_key_workbench import TempoKeyWorkbench
    from beatneat.ui.tool_model import ToolAdapter
    from beatneat.ui.tool_server_service import ToolService
    from beatneat.ui.tools_wiring import ToolsWiring, _ScopedRoute

# The tools of the shared page that start from Library's selection (``scoped_audio_tool``).
SCOPED_AUDIO_TOOLS: Final = frozenset({"repair_files"})


def scoped_audio_tool(
    wiring: ToolsWiring,
    key: str,
    route: _ScopedRoute,
    service: Callable[[], ToolService],
    *,
    filters: Mapping[str, Any],
    from_library: bool,
) -> tuple[ToolAdapter, dict[str, Any]]:
    """The adapter of one of ``SCOPED_AUDIO_TOOLS`` over the Library's selection, and the filters
    its page starts with: ``filters`` are those of a retired key, ``from_library`` says that the
    person asked for the selection. ``service()`` is the writer that ``route`` names.

    0.9.10: the key of one of the four old repairs looks for that repair alone. Where Tools or
    Home counted such damage, it starts with the files of that count."""

    if key != "repair_files":  # pragma: no cover - ``SCOPED_AUDIO_TOOLS`` names no other
        raise KeyError(key)
    start = dict(filters)
    only = start.pop(ONLY, None)
    named = start.pop("integrity_paths", None)
    paths, count = (named, len(named)) if named else wiring._selected_audio_scope()

    def blocker(fresh: bool) -> str | None:
        if fresh:
            route.restart()
        return wiring._audio_repair_write_blocker(route.current)

    options = {} if only is None else {"kinds": (str(only),)}
    adapter = RepairFilesTool(
        tuple(paths), count, service_factory=service, blocker=blocker, **options
    )
    if count and (from_library or only is None):
        start.setdefault("scope", SELECTED)
    elif only is not None:
        start.setdefault("scope", FLAGGED)
    return adapter, start


def open_loudness_dialog(wiring: ToolsWiring) -> None:
    """Tools > Audio files > Loudness tags for the Library selection."""
    from beatneat.ui.loudness_dialog import LoudnessDialog

    dialog = wiring._loudness_dialog
    if dialog is None:
        dialog = LoudnessDialog(
            wiring._window,
            wiring._window._create_ui_automation_service,
            lambda: wiring.after_tool_write("loudness_tags"),
            # 0.9.7: it opens read-only; writing tags asks to switch to writing.
            write_blocked=lambda action, retry: wiring._refuse_specialized_tool(
                action, retry=retry
            ),
        )
        wiring._loudness_dialog = dialog
    dialog.set_scope(wiring._window.library_actions_controller.selected_inventory_paths())
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()


def connect_tool_page(wiring: ToolsWiring, page: AudioToolPage) -> None:
    """0.9.10: a page Tools builds itself and keeps gets what the other tool pages have: Help, and
    the notice that follows whether this window writes."""

    workspace = wiring._window.tools_workspace
    if page not in workspace._tool_forms:
        page.write_blocker = wiring._tool_page_write_blocker
        page.help_requested.connect(workspace._callbacks.show_help)
        workspace._tool_forms.append(page)
    page.refresh_write_access()


def open_format_conversion(
    wiring: ToolsWiring, origin: Workspace = Workspace.TOOLS, *, named: tuple[Path, ...] = ()
) -> None:
    # 0.9.8 (owner ruling): it opens read-only too; its preview and writes ask.
    window = wiring._window
    paths, count = (named, len(named)) if named else wiring._selected_audio_scope()
    window.navigation.setCurrentRow(Workspace.TOOLS)
    window.lazy_pages.ensure(Workspace.TOOLS)
    back = None
    if origin != Workspace.TOOLS:
        back = (
            window.navigation.item(origin).text(),
            lambda: window.navigation.setCurrentRow(origin),
        )
    window.tools_workspace.show_format_conversion(
        paths, window._user_settings, origin=back, selection_count=count
    )
    workspace = window.tools_workspace
    page, open_activity = workspace._conversion_page, workspace._callbacks.open_activity
    if page is not None:
        if open_activity is not None and page not in workspace._tool_forms:
            page.activity_requested.connect(open_activity)
        connect_tool_page(wiring, page)


def open_look_alikes(wiring: ToolsWiring) -> None:
    """Fingerprint look-alikes (``ui/look_alikes_page.py``)."""

    wiring._window.look_alikes_controller.open_tool()


def measuring_page[Page: MeasuringPage](wiring: ToolsWiring, kind: type[Page], kept: str) -> Page:
    """The window's page of a measuring tool, built and wired when it is first opened. ``kept``
    is the workspace's own place for it: the workspace asks the page there whether it writes,
    and closes it with the window."""

    window = wiring._window
    window.lazy_pages.ensure(Workspace.TOOLS)
    workspace = window.tools_workspace
    found = getattr(workspace, kept)
    if isinstance(found, kind):
        return found
    build = cast("Callable[..., Page]", kind)
    page = build(
        workspace._page_service_factory,
        confirm=workspace._confirm,
        session_factory=window._session_factory,
    )
    _wire_measuring_page(wiring, page)
    setattr(workspace, kept, page)
    return page


def _wire_measuring_page(wiring: ToolsWiring, page: MeasuringPage) -> None:
    from beatneat.ui.addon_setup import open_addon_setup

    window = wiring._window
    workspace = window.tools_workspace

    def play(path: Path, start: float, seconds: float) -> None:
        window._playback_surface = "library"
        player = window._desktop_playback()
        if seconds > 0:
            player.play_part(path, start, seconds)
        else:
            player.play(path)

    page.play_requested.connect(play)
    page.stop_requested.connect(window._stop_playback)
    window._desktop_playback().status_changed.connect(
        lambda _message, active: page.set_playback(active)
    )
    page.wrote.connect(lambda: workspace._wrote(page.key))
    page.activity_requested.connect(lambda: window._open_apply_history())
    page.addons_requested.connect(open_addon_setup)
    window.register_tool_job(page.job)


def open_audio_leveling(
    wiring: ToolsWiring,
    origin: Workspace = Workspace.TOOLS,
    *,
    method: str | None = None,
    named: tuple[Path, ...] = (),
) -> None:
    """Open Audio leveling with the Library selection when it has one. It opens read-only too;
    Measure and Apply ask to switch to writing. ``origin`` is where Back leads; the page takes
    it from the workspace that is shown now."""

    from beatneat.ui.leveling_workbench import LevelingWorkbench

    paths, count = (named, len(named)) if named else wiring._selected_audio_scope()
    window = wiring._window

    def show(page: LevelingWorkbench) -> None:
        if origin != Workspace.TOOLS:
            window.navigation.setCurrentRow(origin)
        wiring.show_tool_form(page)
        page.open_selection(paths, window._user_settings, selection_count=count)
        if method is not None:
            page.choose_method(method)

    window.lazy_pages.ensure(Workspace.TOOLS)
    workspace = window.tools_workspace
    if not window._defer_startup_work or workspace._audio_leveling_page is not None:
        show(measuring_page(wiring, LevelingWorkbench, "_audio_leveling_page"))
        return

    from PySide6.QtCore import QTimer

    from beatneat.ui.messages_tools_shared import OPEN_LEVELING

    back = workspace._opened_from
    ticket = workspace._opening_leveling = object()
    start = window.navigation.currentRow(), workspace.pages.currentWidget()
    notice = OPEN_LEVELING()
    window.status_label.setText(notice)
    shown = window.status_label.text()  # cleared at the end, unless another message came

    def build() -> Iterator[LevelingWorkbench]:
        page = LevelingWorkbench(
            workspace._page_service_factory,
            confirm=workspace._confirm,
            session_factory=window._session_factory,
            staged=True,
        )
        page.setParent(workspace.pages)
        yield page
        for _ in page.build_steps():
            yield page

    steps = build()
    partial: LevelingWorkbench | None = None

    def advance() -> None:
        nonlocal partial
        if workspace._closed:
            return
        active = workspace._opening_leveling is ticket
        if not active or start != (window.navigation.currentRow(), workspace.pages.currentWidget()):
            if partial is not None:
                partial.deleteLater()
        elif (built := next(steps, None)) is not None:
            partial = built
            QTimer.singleShot(5, workspace, advance)
            return
        elif partial is not None:
            ready = partial
            _wire_measuring_page(wiring, ready)
            workspace._audio_leveling_page = ready
            workspace._open_own_page(lambda: show(ready), back)
        if active:
            workspace._opening_leveling = None
        if workspace._opening_leveling is None and window.status_label.text() == shown:
            window.status_label.setText("")

    QTimer.singleShot(5, workspace, advance)


def open_audio_trim(wiring: ToolsWiring, *, named: tuple[Path, ...] = ()) -> None:
    """0.9.1: Trim song starts and ends. It offers the Library selection beside the whole
    Library. 0.9.8 (owner ruling): it opens read-only too; a click that writes asks."""

    window = wiring._window
    paths, count = (named, len(named)) if named else wiring._selected_audio_scope()
    back = wiring.tool_origin()
    window.navigation.setCurrentRow(Workspace.TOOLS)
    window.lazy_pages.ensure(Workspace.TOOLS)
    window.tools_workspace.show_audio_trim(
        paths, window._user_settings, selection_count=count, origin=back, explicit=bool(named)
    )
    page = window.tools_workspace._audio_trim_page
    if page is not None:
        connect_tool_page(wiring, page)


def open_tempo_key(
    wiring: ToolsWiring, origin: Workspace = Workspace.TOOLS, *, named: tuple[Path, ...] = ()
) -> None:
    """Open BPM and key with the current Library selection. 0.9.8 (owner ruling): it opens
    read-only too; Measure and Apply ask to switch to writing."""

    window = wiring._window
    paths, count = (named, len(named)) if named else wiring._selected_audio_scope()
    page = _tempo_key_page(wiring)
    if origin != Workspace.TOOLS:
        window.navigation.setCurrentRow(origin)
    wiring.show_tool_form(page)
    page.open_selection(paths, window._user_settings, selection_count=count)


def open_tempo_key_run(wiring: ToolsWiring, run_id: str) -> None:
    """0.8.64: BPM and key on one measurement's suggestions (Home's overnight
    suggestions to review), with Back to Home."""

    window = wiring._window
    page = _tempo_key_page(wiring)
    window.navigation.setCurrentRow(Workspace.HOME)
    wiring.show_tool_form(page)
    page.show_settings(window._user_settings)
    page.open_run(run_id)


def _tempo_key_page(wiring: ToolsWiring) -> TempoKeyWorkbench:
    from beatneat.ui.tempo_key_workbench import TempoKeyWorkbench

    return measuring_page(wiring, TempoKeyWorkbench, "_tempo_key_page")


def _mood_page(wiring: ToolsWiring) -> MoodPage:
    """The Mood tool's page. The window keeps one, so its readings are there the next time."""

    from beatneat.ui.addon_setup import open_addon_setup
    from beatneat.ui.mood_page import MoodPage
    from beatneat.ui.tool_catalog import TOOLS_BY_KEY

    window = wiring._window
    window.lazy_pages.ensure(Workspace.TOOLS)
    workspace = window.tools_workspace
    if workspace._mood_page is not None:
        return workspace._mood_page
    entry = TOOLS_BY_KEY["mood"]
    page = MoodPage(
        workspace._page_service_factory,
        title=entry.name,
        help_topic=entry.help_topic,
        confirm=workspace._confirm,
        session_factory=window._session_factory,
    )
    page.wrote.connect(lambda: workspace._wrote("mood"))
    page.activity_requested.connect(lambda: window._open_apply_history())
    page.addons_requested.connect(open_addon_setup)

    def play(path: Path, _start: float, _seconds: float) -> None:
        window._playback_surface = "library"
        window._desktop_playback().play(path)

    page.play_requested.connect(play)
    window.register_tool_job(page.job)
    # The workspace closes this page with the window, and asks it whether it writes.
    workspace._mood_page = page
    return page


def open_mood(wiring: ToolsWiring, *, named: tuple[Path, ...] = ()) -> None:
    """0.9.10: Mood on the Library selection. Back returns to where it was opened."""

    window = wiring._window
    paths, count = (named, len(named)) if named else wiring._selected_audio_scope()
    page = _mood_page(wiring)
    wiring.show_tool_form(page)
    page.open_selection(paths, window._user_settings, selection_count=count)


def open_mood_readings(wiring: ToolsWiring) -> None:
    """0.9.10: every saved mood reading, from Review's Mood measurements. Back returns there."""

    page = _mood_page(wiring)
    wiring.show_tool_form(page)
    page.open_saved()


def open_integrity_check(
    wiring: ToolsWiring,
    *,
    filters: Mapping[str, Any] | None = None,
    origin: tuple[str, Callable[[], None]] | None = None,
) -> None:
    """0.9.10: one page for the integrity audit and Check files again, whose key starts with
    the files an older version checked. The page returns to where the window is (``origin``)."""

    wiring._window.open_integrity_check(str((filters or {}).get("scope") or ""))


def open_flagged_repairs(wiring: ToolsWiring, paths: tuple[Path, ...]) -> None:
    """Carry the exact displayed songs, independently of the current Library selection."""
    if paths:
        wiring._open_scoped_audio_tool(
            "repair_files", filters={"scope": SELECTED, "integrity_paths": paths}
        )


def open_changed_files(wiring: ToolsWiring) -> None:
    wiring._window.open_changed_files()


def open_decode_verify(wiring: ToolsWiring) -> None:
    wiring._window.shell.open_decode_verify()


# The group's tools on the shared tool page (``tool_catalog.ADAPTERS``).
AUDIO_TOOLS: Final[tuple[Any, ...]] = (BackupCompareTool(),)

# What the other keys of the group open.
AUDIO_OPENERS: Final[dict[str, Callable[..., object]]] = {
    "look_alikes": lambda wiring: wiring.open_look_alikes(),
    "lossless": lambda wiring: wiring.open_format_conversion(),
    "integrity": open_integrity_check,
    "changed_files": open_changed_files,
    "decode_verify": open_decode_verify,
    "loudness_tags": lambda wiring: wiring.open_loudness_dialog(),
    "audio_leveling": lambda wiring: wiring.open_audio_leveling(),
    "audio_leveling_tags": lambda wiring: wiring.open_audio_leveling(method="tags"),
    "audio_trim": lambda wiring: wiring.open_audio_trim(),
    "tempo_key": lambda wiring: wiring.open_tempo_key(),
    "mood": open_mood,
}
