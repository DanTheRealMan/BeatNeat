"""The question before an Undo that is not one of files, and what it did (0.9.9).

JRiver's playlist repair, a change of a Plex playlist, Plex playlist repeats and Give back lost
approvals are undone on their page and in Activity. Both ask and answer here, in the same words.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal

from beatneat.application.program_activity import PROGRAM_UNDO_OPERATIONS, ProgramChange
from beatneat.messages import display_date, display_time
from beatneat.ui import review_messages as msg
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

PROGRAM_UNDOS: Final = frozenset(PROGRAM_UNDO_OPERATIONS.values())
_REPAIR: Final = PROGRAM_UNDO_OPERATIONS["jriver_playlists"]
_APPROVALS: Final = PROGRAM_UNDO_OPERATIONS["approval_restore"]
_REMOVED_COPIES: Final = PROGRAM_UNDO_OPERATIONS["plex_removed_copies"]
_ARGUMENTS: Final = {
    _REPAIR: "operation_id",
    _REMOVED_COPIES: "operation_id",
    _APPROVALS: "run_id",
}


# ``done``: all of it is back. ``open``: some of it is not. ``said``: only told, because it was
# cancelled or there was nothing to put back.
type _End = Literal["done", "open", "said"]


@dataclass(frozen=True, slots=True)
class UndoAnswer:
    text: str
    end: _End = "done"


def undo_arguments(operation: str, change_id: str) -> dict[str, str]:
    return {_ARGUMENTS.get(operation, "change_id"): change_id}


# The question ------------------------------------------------------------------------------------


def undo_question(change: ProgramChange) -> WriteConfirmationSpec:
    """Activity's one confirmation of the Undo of ``change``."""

    if change.source == "jriver_playlists":
        when = change.first_at.astimezone()
        return jriver_question(
            f"{display_date(when.date())}, {display_time(when)}",
            ((name, places, not places) for name, places in change.items),
        )
    if change.source == "jriver_copy":
        return jriver_copy_question(change.name)
    if change.source == "plex_repeats":
        return repeats_question(change.name)
    if change.source == "approval_restore":
        return approvals_question(change.count)
    if change.source == "plex_removed_copies":
        names = ", ".join(name for name, _places in change.items)
        return playlist_question(names, file=False, new=False)
    file = change.source == "playlist_file"
    new = change.made_file if file else change.before is None
    return playlist_question(change.name, file=file, new=new)


def jriver_question(when: str, playlists: Iterable[tuple[str, int, bool]]) -> WriteConfirmationSpec:
    """``playlists``: each name, how many places changed, and whether songs are missing in it."""

    return WriteConfirmationSpec(
        title=msg.TOOL_JRIVER_UNDO(),
        eyebrow=msg.TOOL_JRIVER_CHANGES(),
        kind="change",
        scope=msg.JRIVER_UNDO_WHEN(when=when) if when else "",
        summary=msg.TOOL_JRIVER_UNDO_NOTE(),
        item_heading=msg.KODI_PLAYLIST(),
        rows=tuple(
            ChangeRow(
                name,
                msg.JRIVER_UNDO_FIELD(),
                msg.JRIVER_UNDO_SHORT() if short else msg.JRIVER_UNDO_NOW(n=places),
                msg.JRIVER_UNDO_AFTER(),
            )
            for name, places, short in playlists
        ),
        steps=(msg.TOOL_JRIVER_UNDO_READ(), msg.TOOL_JRIVER_UNDO_REBUILD()),
        unchanged=(msg.TOOL_JRIVER_MEDIA(), "Smartlists"),
        confirm_label=msg.TOOL_JRIVER_UNDO_CONFIRM(),
    )


def jriver_copy_question(name: str) -> WriteConfirmationSpec:
    """0.9.12: the old list of a playlist that BeatNeat filled in JRiver comes back."""

    return WriteConfirmationSpec(
        title=msg.JRIVER_COPY_UNDO(),
        eyebrow=msg.TOOL_JRIVER_CHANGES(),
        kind="change",
        summary=name,
        rows=(),
        steps=(msg.TOOL_JRIVER_UNDO_READ(), msg.TOOL_JRIVER_UNDO_REBUILD()),
        unchanged=(msg.TOOL_JRIVER_MEDIA(), "Smartlists"),
        confirm_label=msg.JRIVER_COPY_UNDO(),
    )


def repeats_question(title: str) -> WriteConfirmationSpec:
    return WriteConfirmationSpec(
        title=msg.TOOL_REPEAT_RESTORE(),
        summary=msg.TOOL_REPEAT_RESTORE_SUMMARY(),
        rows=(
            ChangeRow(
                title,
                msg.TOOL_REPEAT_PLAYLIST_ORDER(),
                msg.TOOL_REPEAT_AFTER(),
                msg.TOOL_REPEAT_ORIGINAL(),
            ),
        ),
        kind="change",
        steps=(msg.TOOL_REPEAT_RESTORE_VERIFY(),),
        unchanged=(msg.LISTS_ASK_STAYS_FILES(),),
        eyebrow=msg.TOOL_REPEAT_CHANGES(),
        scope=title,
    )


def approvals_question(count: int) -> WriteConfirmationSpec:
    return WriteConfirmationSpec(
        kind="change",
        eyebrow=msg.EFFECT_BEATNEAT(),
        title=msg.TOOL_META_GIVE_UNDO(n=count),
        summary=msg.TOOL_META_GIVE_REVERSE(n=count),
        rows=(),
        steps=(msg.TOOL_META_GIVE_UNDO_CHECK(), msg.TOOL_META_GIVE_UNDO_PUT()),
        confirm_label=msg.TOOL_META_GIVE_UNDO(n=count),
        unchanged=(msg.TOOL_META_UNCHANGED_ALL(), msg.TOOL_ADAPTER_TAGS()),
    )


def playlist_question(name: str, *, file: bool, new: bool) -> WriteConfirmationSpec:
    """``file``: a playlist file with this path. ``new``: the change made the playlist, so its Undo
    removes it."""

    return WriteConfirmationSpec(
        title=msg.PLAYLIST_FILE_REMOVE()
        if new and file
        else msg.M3U_REMOVE()
        if new
        else msg.RECIPE_EDITOR_UNDO_FILE()
        if file
        else msg.RECIPE_EDITOR_UNDO_PLEX(),
        summary=name,
        rows=(ChangeRow("", msg.RECIPE_EDITOR_PLAYLIST(), name, None),) if new else (),
        steps=(msg.M3U_UNDO() if new else msg.RECIPE_EDITOR_VERIFY_RESTORE(),),
        confirm_label=msg.RECIPE_EDITOR_UNDO(),
        kind="write" if file else "change",
        eyebrow=msg.RECIPE_EDITOR_CHANGES_FILE() if file else msg.RECIPE_EDITOR_CHANGES_PLEX(),
    )


# The answer --------------------------------------------------------------------------------------


def undo_answer(change: ProgramChange, result: Mapping[str, Any]) -> UndoAnswer:
    """What Activity says of an Undo that came back with ``result``."""

    if result.get("cancelled"):
        paused = result.get("desktop_paused_run_id")
        return UndoAnswer(
            (msg.ACTIVITY_NOTICE_PAUSED if paused else msg.ACTIVITY_NOTICE_CANCELLED)(), "said"
        )
    if change.source == "jriver_playlists":
        return jriver_answer(result)
    if change.source == "plex_repeats":
        return UndoAnswer(repeats_answer(result))
    if change.source == "approval_restore":
        text, left = approvals_answer(result)
        return UndoAnswer(text, "open" if left else "done")
    if change.source == "plex_removed_copies":
        return _entries_answer(result)
    if change.source in {"plex_arranged", "jriver_copy"}:
        from beatneat.ui.playlist_arrange_model import playlist_words

        said = (playlist_words(str(result.get(part) or "")) for part in ("message", "help"))
        words = " ".join(part for part in said if part)
        return UndoAnswer(words, "done" if result.get("status") == "undone" else "open")
    if change.made_file and result.get("file_path"):
        return UndoAnswer(msg.PLAYLIST_FILE_REMOVED())
    return playlist_answer(result, new=change.before is None, m3u=change.source == "m3u_playlist")


def _entries_answer(result: Mapping[str, Any]) -> UndoAnswer:
    """The Undo of the entries that pointed to removed copies."""

    status = result.get("status")
    if status == "nothing_to_undo":
        return UndoAnswer(msg.JRIVER_UNDO_DONE(), "said")
    if status == "completed":
        return UndoAnswer(msg.RECIPE_EDITOR_RESTORED())
    reasons = dict.fromkeys(
        str(item.get("message"))
        for item in result.get("items") or ()
        if item.get("result") == "undo_failed" and item.get("message")
    )
    return UndoAnswer(" ".join((msg.JRIVER_UNDO_OPEN(), *reasons)), "open")


def jriver_answer(result: Mapping[str, Any]) -> UndoAnswer:
    status, text = result.get("status"), jriver_restored(result)
    if status == "stopped":
        text += " " + msg.JRIVER_UNDO_OPEN()
    return UndoAnswer(text, "done" if status in {"undone", "already_undone"} else "open")


def jriver_restored(result: Mapping[str, Any]) -> str:
    """How many playlists are as they were, and how many the Undo left alone."""

    text = (
        msg.JRIVER_UNDO_DONE()
        if result.get("status") == "already_undone"
        else msg.JRIVER_RESTORED(n=int(result.get("undone_count") or 0))
    )
    left = len(result.get("left_alone") or ())
    return f"{text} {msg.JRIVER_LEFT(n=left)}" if left else text


def repeats_answer(result: Mapping[str, Any]) -> str:
    return msg.PLEX_REPEATS_RESTORED(n=int(result["restored_count"]))


def approvals_answer(result: Mapping[str, Any]) -> tuple[str, tuple[str, ...]]:
    """The words, and each file whose approval stays with why."""

    left = tuple(
        f"{item.get('path')}: {item.get('message')}"
        for item in result.get("results") or ()
        if isinstance(item, Mapping) and item.get("state") == "left"
    )
    text = msg.LOST_APPROVALS_UNDONE(n=int(result.get("undone_count") or 0))
    return f"{text} {msg.LOST_APPROVALS_STAYED(n=len(left))}" if left else text, left


def playlist_answer(result: Mapping[str, Any], *, new: bool, m3u: bool) -> UndoAnswer:
    """``new`` as for the question; ``m3u``: a change that imported an M3U file."""

    status = result.get("status")
    if status == "cancelled" or result.get("unconfirmed"):
        text = str(result.get("unconfirmed") or msg.RECIPE_EDITOR_CANCELLED())
        return UndoAnswer(text, "said")
    if result.get("check_new_playlist_in_plex") or (m3u and status == "abandoned"):
        return UndoAnswer(msg.RECIPE_EDITOR_CHECK_NAME(), "said")
    if result.get("kept_other_entries"):
        return UndoAnswer(msg.PLAYLIST_KEPT_OTHER_ENTRIES())
    if status == "gone":
        return UndoAnswer(msg.M3U_GONE(), "said")
    if status == "kept":
        return UndoAnswer(msg.M3U_KEPT())
    if result.get("file_path"):
        return UndoAnswer(msg.RECIPE_EDITOR_FILE_RESTORED())
    return UndoAnswer(msg.M3U_REMOVED() if new else msg.RECIPE_EDITOR_RESTORED())


__all__ = [
    "PROGRAM_UNDOS",
    "UndoAnswer",
    "approvals_answer",
    "approvals_question",
    "jriver_answer",
    "jriver_copy_question",
    "jriver_question",
    "jriver_restored",
    "playlist_answer",
    "playlist_question",
    "repeats_answer",
    "repeats_question",
    "undo_answer",
    "undo_arguments",
    "undo_question",
]
