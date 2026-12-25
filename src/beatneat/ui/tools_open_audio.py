"""What Tools opens for audio files (0.9.9).

``*_TOOLS`` are the group's adapters on the shared tool page. ``*_OPENERS`` say what every other
key opens; each opener is a function of the window's ``ToolsWiring``, which keeps the pages and
jobs. One file for each group, so tools of different groups can move to the redesigned page side
by side: change the opener of your tool here, not in ``tools_wiring.py``.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from beatneat.ui.backup_compare_tool import BackupCompareTool
from beatneat.ui.navigation_map import Workspace

if TYPE_CHECKING:
    from beatneat.ui.tools_wiring import ToolsWiring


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


def open_format_conversion(wiring: ToolsWiring, origin: Workspace = Workspace.TOOLS) -> None:
    # 0.9.8 (owner ruling): it opens read-only too; its preview and writes ask.
    window = wiring._window
    paths, count = wiring._selected_audio_scope()
    window.navigation.setCurrentRow(Workspace.TOOLS)
    window.lazy_pages.ensure(Workspace.TOOLS)
    back = None
    if origin == Workspace.LIBRARY:
        back = ("Library", lambda: window.navigation.setCurrentRow(origin))
    window.tools_workspace.show_format_conversion(
        paths, window._user_settings, origin=back, selection_count=count
    )


def open_look_alikes(wiring: ToolsWiring) -> None:
    window = wiring._window
    window.lazy_pages.ensure(Workspace.DUPLICATES)
    window.duplicates_workspace.show_look_alikes(True)


def open_audio_leveling(
    wiring: ToolsWiring, origin: Workspace = Workspace.TOOLS, *, method: str | None = None
) -> None:
    """Open the leveling workflow with the Library selection when it has one. 0.9.8 (owner
    ruling): it opens read-only too; Measure, Preview and Write ask to switch to writing."""
    window = wiring._window
    paths, count = wiring._selected_audio_scope()
    window.navigation.setCurrentRow(Workspace.TOOLS)
    window.lazy_pages.ensure(Workspace.TOOLS)
    back = None
    if origin == Workspace.LIBRARY:
        back = ("Library", lambda: window.navigation.setCurrentRow(Workspace.LIBRARY))
    window.tools_workspace.show_audio_leveling(
        paths, window._user_settings, origin=back, method=method, selection_count=count
    )


def open_audio_trim(wiring: ToolsWiring) -> None:
    """0.9.1: Trim song starts and ends. It offers the Library selection beside the whole
    Library. 0.9.8 (owner ruling): it opens read-only too; a click that writes asks."""

    window = wiring._window
    paths, count = wiring._selected_audio_scope()
    window.navigation.setCurrentRow(Workspace.TOOLS)
    window.lazy_pages.ensure(Workspace.TOOLS)
    window.tools_workspace.show_audio_trim(paths, window._user_settings, selection_count=count)


def open_tempo_key(
    wiring: ToolsWiring, origin: Workspace = Workspace.TOOLS, *, mood: bool = False
) -> None:
    """Open a musical tag tool with the current Library selection. 0.9.8 (owner ruling): it
    opens read-only too; Measure, Preview and Apply ask to switch to writing."""
    window = wiring._window
    paths, count = wiring._selected_audio_scope()
    window.navigation.setCurrentRow(Workspace.TOOLS)
    window.lazy_pages.ensure(Workspace.TOOLS)
    back = None
    if origin == Workspace.LIBRARY:
        back = ("Library", lambda: window.navigation.setCurrentRow(Workspace.LIBRARY))
    window.tools_workspace.show_tempo_key(
        paths, window._user_settings, selection_count=count, mood=mood, origin=back
    )


def open_tempo_key_run(wiring: ToolsWiring, run_id: str) -> None:
    """0.8.64: BPM and key on one measurement's suggestions (Home's overnight
    suggestions to review), with Back to Home."""

    window = wiring._window
    window.navigation.setCurrentRow(Workspace.TOOLS)
    window.lazy_pages.ensure(Workspace.TOOLS)
    window.tools_workspace.show_tempo_key(
        (),
        window._user_settings,
        selection_count=0,
        origin=("Home", lambda: window.navigation.setCurrentRow(Workspace.HOME)),
        run_id=run_id,
    )


def open_mood_review_preview(wiring: ToolsWiring, path: Path, sha256: str) -> None:
    window = wiring._window
    window.navigation.setCurrentRow(Workspace.TOOLS)
    window.lazy_pages.ensure(Workspace.TOOLS)
    window.tools_workspace.show_tempo_key(
        [path],
        window._user_settings,
        selection_count=1,
        mood=True,
        origin=("Review", lambda: window.navigation.setCurrentRow(Workspace.REVIEW)),
        recorded_mood=(path, sha256),
    )


def open_integrity_recheck(wiring: ToolsWiring) -> None:
    """0.8.63: the files an older version of the integrity audit checked."""

    wiring._window.open_integrity_recheck()


def open_changed_files(wiring: ToolsWiring) -> None:
    wiring._window.open_changed_files()


def open_decode_verify(wiring: ToolsWiring) -> None:
    wiring._window.shell.open_decode_verify()


# The group's tools on the shared tool page (``tool_catalog.ADAPTERS``).
AUDIO_TOOLS: Final[tuple[Any, ...]] = (BackupCompareTool(),)

# What the other keys of the group open.
AUDIO_OPENERS: Final[dict[str, Callable[[ToolsWiring], object]]] = {
    "look_alikes": lambda wiring: wiring.open_look_alikes(),
    "lossless": lambda wiring: wiring.open_format_conversion(),
    "integrity_recheck": open_integrity_recheck,
    "changed_files": open_changed_files,
    "decode_verify": open_decode_verify,
    "loudness_tags": lambda wiring: wiring.open_loudness_dialog(),
    "audio_leveling": lambda wiring: wiring.open_audio_leveling(),
    "audio_leveling_tags": lambda wiring: wiring.open_audio_leveling(method="tags"),
    "audio_trim": lambda wiring: wiring.open_audio_trim(),
    "tempo_key": lambda wiring: wiring.open_tempo_key(),
    "mood": lambda wiring: wiring.open_tempo_key(mood=True),
}
