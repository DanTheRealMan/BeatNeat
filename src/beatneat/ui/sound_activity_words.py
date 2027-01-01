"""The Sound workshop's words in Activity: the Undo of one of its files (0.9.11)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from beatneat.application.activity_feed import ActivityEntry
from beatneat.application.sound_activity import SOUND_COPY, SOUND_COPY_TAGS, SOUND_REPLACED
from beatneat.messages import Message
from beatneat.ui import messages_tools_audio as words
from beatneat.ui import review_messages as msg
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec


@dataclass(frozen=True, slots=True)
class _Undo:
    summary: Message
    before: Message
    after: Message
    step: Message
    confirm: Message
    done: Message


_UNDO: Final[Mapping[str, _Undo]] = {
    SOUND_COPY: _Undo(
        words.SOUND_UNDO_COPY,
        words.SOUND_WAS_COPY,
        words.SOUND_TO_RECOVERY,
        words.SOUND_UNDO_COPY_STEP,
        words.SOUND_CONFIRM_COPY,
        words.SOUND_COPY_UNDONE,
    ),
    SOUND_REPLACED: _Undo(
        words.SOUND_UNDO_REPLACED,
        words.SOUND_WAS_NEW,
        msg.ACTIVITY_FRAME_ORIGINAL,
        msg.ACTIVITY_FILE_RESTORE,
        words.SOUND_CONFIRM_NEW,
        msg.ACTIVITY_NOTICE_ORIGINAL,
    ),
    SOUND_COPY_TAGS: _Undo(
        words.SOUND_UNDO_TAGS,
        words.SOUND_WAS_TAGS,
        words.SOUND_TO_EARLIER,
        words.SOUND_UNDO_TAGS_STEP,
        words.SOUND_CONFIRM_TAGS,
        words.SOUND_TAGS_UNDONE,
    ),
}


def sound_undo_target(source: str) -> str:
    """What one file is after its Undo, for the confirmation's row."""

    return _UNDO[source].after()


def sound_undo_done(source: str) -> str:
    return _UNDO[source].done()


def sound_undo_spec(entry: ActivityEntry, *, title: str, scope: str) -> WriteConfirmationSpec:
    """The confirmation of the Undo of one file of a workshop run."""

    said = _UNDO[entry.source]
    return WriteConfirmationSpec(
        title=title,
        summary=said.summary(),
        rows=tuple(
            ChangeRow(
                track.title,
                msg.ACTIVITY_FILE_FIELD(),
                said.before(),
                said.after(),
                track.path or "",
                kind="tags",
            )
            for track in entry.tracks[:50]
        ),
        steps=(words.SOUND_UNDO_CHECK(), said.step(), msg.ACTIVITY_FILE_RECORD()),
        confirm_label=said.confirm(),
        unchanged=(msg.ACTIVITY_FILE_UNCHANGED(), msg.ACTIVITY_FILE_COPIES()),
        reversibility=msg.ACTIVITY_FILE_REVERSIBILITY(),
        scope=scope,
    )


__all__ = ["sound_undo_done", "sound_undo_spec", "sound_undo_target"]
