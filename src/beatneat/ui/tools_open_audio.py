"""What Tools opens for audio files (0.9.9).

``*_TOOLS`` are the group's adapters on the shared tool page. ``*_OPENERS`` say what every other
key opens; each opener is a function of the window's ``ToolsWiring``, which keeps the pages and
jobs. One file for each group, so tools of different groups can move to the redesigned page side
by side: change the opener of your tool here, not in ``tools_wiring.py``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from beatneat.ui.backup_compare_tool import BackupCompareTool
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.repair_files_tool import FLAGGED, ONLY, SELECTED, RepairFilesTool

if TYPE_CHECKING:
    from beatneat.domain.sound_chain import StepKind
    from beatneat.ui.measuring_page import MeasuringPage
    from beatneat.ui.mood_page import MoodPage
    from beatneat.ui.sound_samples_panel import SoundSamplesPanel
    from beatneat.ui.sound_workshop import SoundWorkshop, WorkshopPage
    from beatneat.ui.split_album_page import SplitAlbumPage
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

    from beatneat.ui.tool_defaults import repair_checks

    options = {
        "kinds": repair_checks(wiring._window._user_settings) if only is None else (str(only),)
    }
    adapter = RepairFilesTool(
        tuple(paths), count, service_factory=service, blocker=blocker, **options
    )
    adapter.targeted = only is not None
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


def open_format_conversion(
    wiring: ToolsWiring, origin: Workspace = Workspace.TOOLS, *, named: tuple[Path, ...] = ()
) -> None:
    """The Sound workshop, with saving in another format as its goal."""

    from beatneat.domain.sound_chain import StepKind

    open_sound_workshop(wiring, origin, step=StepKind.SAVE, named=named)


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
        parent=workspace.pages,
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
    page.settings_requested.connect(window.navigation_controller.setup_open_settings)
    window.register_tool_job(page.job)


def open_audio_leveling(
    wiring: ToolsWiring,
    origin: Workspace = Workspace.TOOLS,
    *,
    method: str | None = None,
    named: tuple[Path, ...] = (),
) -> None:
    """The Sound workshop, with the same loudness as its goal."""

    from beatneat.domain.sound_chain import StepKind
    from beatneat.ui.sound_workshop import SoundLeveling

    open_sound_workshop(wiring, origin, step=StepKind.LOUDNESS, named=named)
    # What runs is shown first, and a copy of the songs has its method on another page.
    page = _sound_workshop(wiring).page
    if method is not None and isinstance(page, SoundLeveling):
        page.choose_method(method)


def open_sound_workshop(
    wiring: ToolsWiring,
    origin: Workspace = Workspace.TOOLS,
    *,
    step: StepKind | None = None,
    named: tuple[Path, ...] = (),
) -> None:
    """0.9.11: the Sound workshop with the Library selection when it has one, and with ``step``
    chosen for one of the older names (Format conversion, Audio leveling, Trim). It opens
    read-only too; Check and Apply ask to switch to writing. ``origin`` is where Back leads."""

    window = wiring._window
    paths, count = (named, len(named)) if named else wiring._selected_audio_scope()
    shop = _sound_workshop(wiring)
    switching = (
        origin == Workspace.TOOLS
        and window.navigation.currentRow() == Workspace.TOOLS
        and window.tools_workspace.pages.currentWidget() in shop.pages.values()
    )
    if origin != Workspace.TOOLS:
        window.navigation.setCurrentRow(origin)
    shop.open_selection(
        paths,
        window._user_settings,
        selection_count=count,
        step=step,
        marked=origin == Workspace.TOOLS,
        explicit=bool(named),
        switching=switching,
        revision=window.inventory_model.inventory_revision,
    )
    from beatneat.domain.sound_chain import StepKind
    from beatneat.ui.guide_tasks import TASK_TOPICS

    shop.page.help_topic = (
        {
            StepKind.SAVE: "lossless-conversion",
            StepKind.LOUDNESS: TASK_TOPICS["audio_leveling"],
            StepKind.CUT: "trim-songs",
        }.get(step, TASK_TOPICS["sound_workshop"])
        if step is not None
        else TASK_TOPICS["sound_workshop"]
    )


def prepare_sound_steps(wiring: ToolsWiring) -> None:
    """Build the workshop's page of the songs out of view. Songs and reads wait for the click."""

    from beatneat.ui.sound_steps import SoundSteps

    measuring_page(wiring, SoundSteps, "_sound_steps_page")


def _sound_workshop(wiring: ToolsWiring) -> SoundWorkshop:
    """The window's workshop. Its pages are built when their steps are first chosen."""

    from beatneat.domain.sound_chain import SoundPage
    from beatneat.ui.sound_steps import SoundSteps
    from beatneat.ui.sound_workshop import SoundLeveling, SoundWorkshop

    window = wiring._window
    window.lazy_pages.ensure(Workspace.TOOLS)
    workspace = window.tools_workspace
    if workspace._sound_workshop is not None:
        return workspace._sound_workshop

    def show(page: WorkshopPage) -> None:
        front = workspace.pages.currentWidget()
        inside = window.navigation.currentRow() == Workspace.TOOLS
        if inside and front is not None and front in shop.pages.values():
            # From one page of the workshop to another: Back leads where it led before.
            workspace.show_tool_form(page, workspace._job_origins.get(front))
        else:
            wiring.show_tool_form(page)

    def steps() -> SoundSteps:
        page = measuring_page(wiring, SoundSteps, "_sound_steps_page")

        def listen() -> None:
            panel = _listening(wiring)
            page.set_listening(panel)
            # It came after the page: its buttons get their icons now.
            workspace.widgets_built.emit(panel)

        page.bring_listening = listen
        return page

    shop = workspace._sound_workshop = SoundWorkshop(
        window,
        {
            SoundPage.STEPS: steps,
            SoundPage.LEVELING: lambda: measuring_page(
                wiring, SoundLeveling, "_sound_leveling_page"
            ),
            SoundPage.TRIM: workspace.trim_page,
        },
        show,
        workspace._page_service_factory,
        confirm=workspace._confirm,
    )
    return shop


def _listening(wiring: ToolsWiring) -> SoundSamplesPanel:
    """Before and after, played with the window's own player."""

    from beatneat.automation.sound_listening import ListeningRoom
    from beatneat.platform_paths import AppPaths
    from beatneat.ui.sound_samples_panel import SoundSamplesPanel

    window = wiring._window
    cache = window._cache_dir or AppPaths.from_platform().cache_dir
    room = ListeningRoom(window._session_factory, cache, lambda: window._user_settings)
    return SoundSamplesPanel(window._desktop_playback(), room)


def open_audio_trim(wiring: ToolsWiring, *, named: tuple[Path, ...] = ()) -> None:
    """The Sound workshop, with cutting silence as its goal."""

    from beatneat.domain.sound_chain import StepKind

    open_sound_workshop(wiring, step=StepKind.CUT, named=named)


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


def open_split_album(
    wiring: ToolsWiring, origin: Workspace = Workspace.TOOLS, *, named: tuple[Path, ...] = ()
) -> None:
    """0.9.13: Split albums into songs. With one file from Library it opens on that album."""

    page = _split_album_page(wiring)
    if origin != Workspace.TOOLS:
        wiring._window.navigation.setCurrentRow(origin)
    wiring.show_tool_form(page)
    if named:
        page.open_selection(named)


def _split_album_page(wiring: ToolsWiring) -> SplitAlbumPage:
    from beatneat.ui.split_album_page import SplitAlbumPage

    window = wiring._window
    window.lazy_pages.ensure(Workspace.TOOLS)
    workspace = window.tools_workspace
    if workspace._split_album_page is not None:
        return workspace._split_album_page
    page = SplitAlbumPage(
        workspace._page_service_factory,
        confirm=workspace._confirm,
        session_factory=window._session_factory,
    )
    page.wrote.connect(lambda: workspace._wrote(page.key))
    page.activity_requested.connect(lambda: window._open_apply_history())
    window.register_tool_job(page.job)
    # The workspace closes this page with the window, and asks it whether it writes.
    workspace._split_album_page = page
    return page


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
    "sound_workshop": open_sound_workshop,
    "split_album": open_split_album,
    "audio_leveling": lambda wiring: wiring.open_audio_leveling(),
    "audio_leveling_tags": lambda wiring: wiring.open_audio_leveling(method="tags"),
    "audio_trim": lambda wiring: wiring.open_audio_trim(),
    "tempo_key": lambda wiring: wiring.open_tempo_key(),
    "mood": open_mood,
}
