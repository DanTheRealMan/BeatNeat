"""The Undo of written covers, of names after the format, of folder images and of Plex artist items
(0.9.9): its question, its work and what it did.

The tool that made the change offers it while its page knows the change, Activity for as long as it
can be taken back. Both ask and answer here, in the same words.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import PureWindowsPath
from typing import Any, Final

from beatneat.application.activity_feed import (
    COVER_UNDO,
    FOLDER_IMAGE_UNDO,
    FORMAT_RENAME,
    PLEX_ARTIST_UNDO,
    TOOL_UNDO_OPERATIONS,
    ActivityChunk,
    ActivityEntry,
)
from beatneat.application.restored_file import shown_notices
from beatneat.automation.desktop_server import DesktopServerUnavailable
from beatneat.automation.plex_artist_repair_operations import artist_difference
from beatneat.ui import messages_activity as activity
from beatneat.ui import review_messages as words
from beatneat.ui.plex_details import forget_plex_lists, unchanged
from beatneat.ui.program_undo import UndoAnswer
from beatneat.ui.repair_undo_words import undo_result
from beatneat.ui.tool_common import entries
from beatneat.ui.tool_server_service import NoAnswer
from beatneat.ui.window_text import folder_and_name
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

NAMES_UNDO: Final = TOOL_UNDO_OPERATIONS[FORMAT_RENAME]
CHANGE_UNDOS: Final = frozenset({COVER_UNDO, NAMES_UNDO, FOLDER_IMAGE_UNDO, PLEX_ARTIST_UNDO})


# The question ------------------------------------------------------------------------------------


def change_undo_question(entry: ActivityEntry, scope: str) -> WriteConfirmationSpec:
    """Activity's one confirmation: the question of the tool's page, and which change it is."""

    count = entry.undo_targets
    if entry.undo_operation == COVER_UNDO:
        from beatneat.ui.cover_only_dialog import cover_undo_spec

        spec = cover_undo_spec(count)
        # A cover can have come with images in its album's folder.
        spec = replace(
            spec,
            summary=f"{spec.summary} {words.FOLDER_ART_COMPANIONS()}",
            problems=(
                *spec.problems,
                *(activity.CHANGE_UNAVAILABLE(path=part.title) for part in entry.excluded_covers),
            ),
        )
    elif entry.undo_operation == NAMES_UNDO:
        spec = names_question(count)
    elif entry.undo_operation == FOLDER_IMAGE_UNDO:
        spec = image_move_question(images_question(), entry.image_restores)
    else:
        from beatneat.ui import messages_tools_plex as text

        spec = replace(
            artists_question(count),
            summary=text.ACTIVITY_ARTIST_BACK(),
            rows=tuple(
                ChangeRow(part.title, text.ACTIVITY_ARTIST_NAME(), None, part.title)
                for part in entry.undo_parts
            ),
        )
    if entry.at_least:  # the row is the newest part of a longer series: Undo takes back only it
        spec = replace(spec, problems=(words.ACTIVITY_SERIES_STAY(), *spec.problems))
    return replace(spec, scope=scope)


def names_question(count: int) -> WriteConfirmationSpec:
    title = words.TOOL_ADAPTER_UNDO_FILES(n=max(1, count))
    return WriteConfirmationSpec(
        title=title,
        summary=words.TOOL_ADAPTER_UNDO_NAME(),
        rows=(),
        steps=(
            words.TOOL_ADAPTER_UNDO_CHECK_NAME(),
            words.TOOL_ADAPTER_UNDO_RESTORE_NAME(),
            words.TOOL_ADAPTER_UNDO_LOG(),
        ),
        confirm_label=title,
        unchanged=(
            words.TOOL_ADAPTER_AUDIO(),
            words.TOOL_ADAPTER_TAGS(),
            words.TOOL_ADAPTER_FOLDERS(),
        ),
    )


def image_move_question(
    spec: WriteConfirmationSpec, moves: tuple[tuple[str, str], ...]
) -> WriteConfirmationSpec:
    """Use the wrapping filename comparison and a selectable plain-text copy."""
    rows = tuple(
        ChangeRow(
            PureWindowsPath(before).name,
            words.FOLDER_ART_LOCATION(),
            before,
            after,
            tooltip=f"{before}\n→ {after}",
        )
        for before, after in moves
    )
    return replace(
        spec,
        rows=rows,
        filename_notes=(),
        other_files="\n".join(row.tooltip for row in rows),
        other_files_name=words.CHANGE_FILE_LIST(),
    )


def images_question() -> WriteConfirmationSpec:
    return WriteConfirmationSpec(
        words.FOLDER_ART_RECOVER_BACK(),
        words.FOLDER_ART_RESTORE(),
        (),
        (words.FOLDER_ART_VERIFY_COPIES(), words.FOLDER_ART_PUT_BACK()),
        reversibility=words.FOLDER_ART_BIN_RESTORE(),
    )


def artists_question(count: int) -> WriteConfirmationSpec:
    title = words.TOOL_PLEXPLAN_UNDO_TITLE(n=max(1, count))
    return WriteConfirmationSpec(
        title=title,
        kind="change",
        eyebrow=words.TOOL_PLEXPLAN_CHANGES(),
        summary=words.TOOL_PLEXPLAN_UNDO_SUMMARY(),
        rows=(),
        steps=(
            words.TOOL_PLEXPLAN_UNDO_VERIFY(),
            words.TOOL_PLEXPLAN_UNDO_RESTORE(),
            words.TOOL_PLEXPLAN_UNDO_JOURNAL(),
        ),
        unchanged=unchanged(),
        confirm_label=title,
    )


# The work ----------------------------------------------------------------------------------------


def undo_covers(
    parts: Sequence[ActivityChunk],
    undo: Callable[[str], object],
    progress: Callable[[int, int, str], None],
    cancelled: Callable[[], bool],
) -> object:
    """Each cover has its own Undo: one after the other, newest first, and Cancel in between. A
    song that refuses (it changed since, or its backup is gone) keeps no other one back."""

    results: list[dict[str, Any]] = []
    for done, part in enumerate(parts):
        name = PureWindowsPath(part.title).name
        progress(done, len(parts), name)
        waiting = [rest.title for rest in parts[done:]]
        if cancelled():
            return {"results": results, "waiting": waiting, "cancelled": True}
        try:
            answer = undo(part.operation_id)
        except DesktopServerUnavailable as error:
            if not results:
                raise
            results.extend(_refused(rest, str(error)) for rest in parts[done:])
            break
        except (OSError, RuntimeError, ValueError) as error:
            results.append(_refused(part, f"{name}: {error}" if name else str(error)))
            continue
        if isinstance(answer, NoAnswer):
            return answer
        if isinstance(answer, Mapping) and answer.get("cancelled"):
            return {**answer, "results": results, "waiting": waiting}
        results.append(_result(part, "UNDONE"))
    return {"results": results}


def _refused(part: ActivityChunk, reason: str) -> dict[str, Any]:
    return {**_result(part, "REFUSED"), "error": reason}


def _result(part: ActivityChunk, state: str) -> dict[str, Any]:
    return {"state": state, "operation_id": part.operation_id, "song": part.title}


# The answer --------------------------------------------------------------------------------------


def change_undo_answer(entry: ActivityEntry, result: Mapping[str, Any]) -> UndoAnswer:
    """What Activity says of an Undo that came back with ``result``."""

    if entry.undo_operation == COVER_UNDO:
        undone = undo_result(result)
        return UndoAnswer(undone.words, "open" if undone.left else "done")
    if entry.undo_operation == FOLDER_IMAGE_UNDO:
        return UndoAnswer(images_back(result), "open" if result["blocked_count"] else "done")
    if entry.undo_operation == PLEX_ARTIST_UNDO:
        forget_plex_lists()
        items = _asked(entry, result)
        said, again = artists_back(items)
        if again:
            why = next(str(item.get("message") or "") for item in items if item.get("can_retry"))
            said += [
                words.ACTIVITY_TRIM_PARTIAL_REASON(n=again, reason=why.rstrip(".")),
                words.ACTIVITY_UNDO_REST(),
            ]
        whole = all(item.get("outcome") == "undone" for item in items)
        return UndoAnswer(" ".join(said), "done" if whole else "open")
    return UndoAnswer(words.ACTIVITY_WRITE_NAMES())


def taken_back(entry: ActivityEntry, result: Mapping[str, Any]) -> tuple[str, ...]:
    """The changes that are back now, so that no page offers their Undo a second time."""

    if entry.undo_operation == COVER_UNDO:
        return tuple(
            str(item.get("operation_id"))
            for item in entries(result.get("results"))
            if item.get("state") == "UNDONE"
        )
    if entry.undo_operation == PLEX_ARTIST_UNDO and any(
        item.get("can_retry") for item in _asked(entry, result)
    ):
        return ()
    if result.get("blocked_count") or entry.undo_operation_id is None:
        return ()
    return (entry.undo_operation_id,)


def _asked(entry: ActivityEntry, result: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The artist items this Undo was for: a run's Undo also names those that were back before."""

    wanted = {part.operation_id for part in entry.undo_parts}
    return [
        item
        for item in entries(result.get("items"))
        if not wanted or item.get("operation_id") in wanted
    ]


# How many images a sentence names before it only counts them.
_NAMED: Final = 3


def images_back(result: Mapping[str, Any]) -> str:
    """What a restore of folder images did, and which images stay away, with the reason."""

    restores = result.get("restores") or ()
    kept = [str(notice) for restore in restores for notice in restore.get("notices") or ()]
    back, stays = result["restored_count"], result["blocked_count"]
    said = (
        words.FOLDER_ART_RESTORED(n=back) if back or not stays else "",
        words.FOLDER_ART_BLOCKED(n=stays) if stays else "",
        _images_named([each for restore in restores for each in restore.get("blocked") or ()]),
        str(result.get("recycle_bin_note") or ""),
        *shown_notices(kept),
    )
    return " ".join(filter(None, said))


def _images_named(blocked: Sequence[Mapping[str, Any]]) -> str:
    """0.9.10: the first images that could not be put back, each with its reason."""

    if not blocked:
        return ""
    reasons = {
        label.text: label
        for label in (
            words.FOLDER_ART_TAKEN,
            words.IMAGE_RECEIPT,
            words.IMAGE_MISSING,
            words.IMAGE_ALTERED,
            words.IMAGE_FOLDER,
            words.IMAGE_VERIFY,
            words.IMAGE_KEPT,
        )
    }
    named = []
    for each in blocked[:_NAMED]:
        why = str(each.get("message") or "")
        if label := reasons.get(why):
            why = label()
        name = folder_and_name(str(each.get("path") or ""))
        named.append(words.LOOK_ALIKES_NOT_BACK(name=name, why=why.rstrip(". ")))
    if len(blocked) > _NAMED:
        named.append(words.LOOK_ALIKES_NOT_BACK_MORE(n=len(blocked) - _NAMED))
    return f"{'; '.join(named)}."


def artists_back(items: Sequence[Mapping[str, Any]]) -> tuple[list[str], int]:
    """What an Undo of these artist items did, and how many it can still take back later."""

    back = sum(item.get("outcome") == "undone" for item in items)
    changed = sum(item.get("outcome") == "refused" for item in items)
    again = sum(bool(item.get("can_retry")) for item in items)
    said = [words.PLEX_ARTISTS_UNDONE(n=back)] if back else []
    if changed:
        said.append(words.PLEX_ARTISTS_UNDO_FAILED(n=changed))
    partial = 0
    for item in items:
        if detail := artist_difference(item):
            said.append(detail)
            partial += item.get("outcome") != "refused"
    if gone := len(items) - back - again - changed - partial:
        said.append(words.PLEX_ARTISTS_UNDO_GONE(n=gone))
    return said, again


__all__ = [
    "CHANGE_UNDOS",
    "NAMES_UNDO",
    "artist_difference",
    "artists_back",
    "artists_question",
    "change_undo_answer",
    "change_undo_question",
    "image_move_question",
    "images_back",
    "images_question",
    "names_question",
    "taken_back",
    "undo_covers",
]
