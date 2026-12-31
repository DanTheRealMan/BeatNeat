"""Present exact local playlist changes and the explicit removal decision."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, TypedDict

from PySide6.QtWidgets import QAbstractButton, QMessageBox, QWidget

from beatneat.application.playlist_file_updates import (
    LEAVE_PLAYLISTS_UNCHANGED,
    is_folder_problem_document,
    playlist_folder_line,
    search_stopped_early,
)
from beatneat.application.removal_playlists import (
    PLAYLIST_REMOVAL_CHOICES,
    PlaylistRemovalChoice,
)
from beatneat.ui.notices import show_notice
from beatneat.ui.write_confirmation import ChangeRow


class _PlaylistProblemDetails(TypedDict):
    problems: tuple[str, ...]
    extra_details: str
    extra_details_name: str
    required_acknowledgement: str
    details_problem: str


def playlist_problem_line(
    count: int,
    *,
    chosen: bool = False,
    folders: int = 0,
    more_folders: bool = False,
    stopped_early: bool = False,
) -> str:
    """0.8.62: the problems line for ``count`` local playlists that cannot be updated (the
    confirmation links it to their list and asks for "Leave these playlists unchanged";
    ``chosen``: that was already chosen, so nothing is asked).

    0.8.64: ``folders`` library folders the playlist search could not look in are named in an
    information line (:func:`playlist_folder_line`) that asks for nothing; before, one saved
    folder that no longer existed held every Apply until the box was ticked."""

    folder_line = (
        playlist_folder_line(folders, more=more_folders, stopped_early=stopped_early)
        if folders or more_folders
        else ""
    )
    if not count:
        return folder_line
    playlists = f"{count:,} local playlist{'' if count == 1 else 's'} can't be updated"
    if chosen:
        stays = "it stays" if count == 1 else "they stay"
        line = f"{playlists}: as you chose, {stays} unchanged."
    else:
        them = "it" if count == 1 else "them"
        line = f"{playlists}: tick “{LEAVE_PLAYLISTS_UNCHANGED}” to apply without changing {them}."
    return f"{line} {folder_line}" if folder_line else line


def playlist_problem_count(entries: Iterable[Mapping[str, str | None]]) -> int:
    """0.8.62: how many playlists the problem entries name (a playlist with several problems
    counts once; an entry without a path counts as one; a library folder is not a playlist,
    ``playlist_problem_folders``)."""

    listed = tuple(entries)
    return len(
        {entry["path"] for entry in listed if entry["path"] and not _is_folder(entry)}
    ) + sum(1 for entry in listed if not entry["path"] and not _is_folder(entry))


def playlist_problem_folders(entries: Iterable[Mapping[str, str | None]]) -> int:
    """How many library folders the problem entries name (a saved library folder that no longer
    exists, one that could not be listed). 0.8.63: by the ``kind`` its discovery gave it; a
    document without one (an older or another tool's) by its name: not a playlist file."""

    return len({entry["path"] for entry in entries if entry["path"] and _is_folder(entry)})


def _more_folders(entries: Iterable[Mapping[str, str | None]]) -> bool:
    """0.8.64: the line that stands for library folders past the list's limit."""

    return any(not entry["path"] and _is_folder(entry) for entry in entries)


def _is_folder(entry: Mapping[str, str | None]) -> bool:
    return is_folder_problem_document(entry)


def playlist_exception_dialog_fields(
    entries: Iterable[Mapping[str, str | None]],
    problems: tuple[str, ...] = (),
    notes: Iterable[Mapping[str, str | None]] = (),
) -> _PlaylistProblemDetails:
    """The confirmation's playlist lines. 0.8.64: ``notes`` (a preview's ``playlist_notes``,
    such as Kodi's playlist files that weren't checked) are plain lines that need no choice."""

    listed = tuple(entries)
    rows = tuple(
        f"{entry['path']} - {entry['reason']}" if entry["path"] else str(entry["reason"])
        for entry in listed
    )
    # 0.8.62: the line names how many playlists (one with several problems counts once) and
    # links to their list (``details_problem``); before, "Some local playlists cannot be updated.
    # See More for the details." named neither the number nor the choice the button waits for.
    count = playlist_problem_count(listed)
    folders = playlist_problem_folders(listed)
    more = _more_folders(listed)
    # 0.8.64: the search's limit of folder entries is said plainly (it stopped early).
    line = (
        playlist_problem_line(
            count, folders=folders, more_folders=more, stopped_early=search_stopped_early(listed)
        )
        if rows
        else ""
    )
    problems = (*problems, *(str(note["reason"]) for note in notes))
    return {
        "problems": (*problems, line) if rows else problems,
        "extra_details": "\n".join(rows),
        # 0.8.63: the list's title names what it lists.
        "extra_details_name": (
            "Library folders the playlist search could not look in"
            if (folders or more) and not count
            else "Local playlists and library folders that cannot be updated or searched"
            if folders or more
            else "Local playlists that cannot be updated"
        ),
        # 0.8.64: only a playlist that cannot be read or changed asks for the choice; library
        # folders the search could not look in are information.
        "required_acknowledgement": LEAVE_PLAYLISTS_UNCHANGED if count else "",
        "details_problem": line,
    }


def playlist_removal_dialog_fields(
    preview: Mapping[str, Any], problems: tuple[str, ...] = ()
) -> _PlaylistProblemDetails:
    entries = tuple(preview.get("playlist_problems", ()))
    # 0.8.64: the preview's plain notes are shown too; they need no choice.
    fields = playlist_exception_dialog_fields(entries, problems, preview.get("playlist_notes", ()))
    if preview.get("playlist_removal_choice") == "leave_playlists" and fields["details_problem"]:
        # Already chosen: nothing to tick, and the line says so (0.8.62).
        fields["required_acknowledgement"] = ""
        line = playlist_problem_line(
            playlist_problem_count(entries),
            chosen=True,
            folders=playlist_problem_folders(entries),
            more_folders=_more_folders(entries),
            stopped_early=search_stopped_early(entries),
        )
        fields["problems"] = tuple(
            line if problem == fields["details_problem"] else problem
            for problem in fields["problems"]
        )
        fields["details_problem"] = line
    return fields


def playlist_removal_arguments(preview: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key in ("playlist_removal_choice", "playlist_exception_confirmation_id")
        if (value := preview.get(key)) is not None
    }


def choose_playlist_removal(parent: QWidget, paths: Iterable[str]) -> PlaylistRemovalChoice | None:
    dialog = show_notice("box", parent)
    dialog.setWindowTitle("Choose how to handle local playlists")
    dialog.setText("Activity Undo needs a verified audio backup to restore playlist entries.")
    dialog.setInformativeText("Choose how to remove this selection, then review the exact changes.")
    dialog.setDetailedText("\n".join(paths))
    buttons: dict[QAbstractButton, PlaylistRemovalChoice] = {
        dialog.addButton(label, QMessageBox.ButtonRole.ActionRole): choice
        for choice, label in PLAYLIST_REMOVAL_CHOICES
    }
    dialog.addButton(QMessageBox.StandardButton.Cancel)
    dialog.setDefaultButton(QMessageBox.StandardButton.Cancel)
    dialog.setEscapeButton(QMessageBox.StandardButton.Cancel)
    dialog.exec()
    clicked = dialog.clickedButton()
    return None if clicked is None else buttons.get(clicked)


def playlist_change_rows(preview: Mapping[str, Any]) -> tuple[ChangeRow, ...]:
    """0.9.9: the lines a tool's preview lists under ``playlist_changes`` (Artist names). A
    preview lists only so many: one row says how many more lines of a playlist change."""

    rows: list[ChangeRow] = []
    for playlist in preview.get("playlist_changes") or ():
        name = Path(playlist["path"]).name
        rows.extend(
            ChangeRow(
                name,
                f"Playlist line {line['line']}",
                line["before"],
                line["after"],
                tooltip=playlist["path"],
                kind="playlists",
            )
            for line in playlist["lines"]
        )
        listed = len(playlist["lines"])
        if more := playlist["line_count"] - listed:
            lines = f"{'and ' if listed else ''}{more:,} {'more ' if listed else ''}"
            rows.append(
                ChangeRow(
                    name,
                    "Playlist lines",
                    f"{lines}{'line' if more == 1 else 'lines'}",
                    "The same change, not listed here",
                    tooltip=playlist["path"],
                    kind="playlists",
                )
            )
    return tuple(rows)


def playlist_removal_rows(preview: Mapping[str, Any]) -> tuple[ChangeRow, ...]:
    if preview.get("playlist_removal_choice") == "leave_playlists":
        return tuple(
            ChangeRow(Path(path).name, "Playlist", path, "Keep existing entries")
            for path in preview.get("affected_playlist_paths", ())
        )
    return tuple(
        ChangeRow(
            Path(edit["original"]["identity"]["path"]).name,
            f"Playlist line {entry['line']}",
            entry["before"],
            "Removed entry" if entry["after"] is None else entry["after"],
            tooltip=edit["original"]["identity"]["path"],
        )
        for edit in preview.get("playlist_edits", ())
        for entry in edit["entries"]
    )
