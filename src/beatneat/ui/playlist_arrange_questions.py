"""What the Playlists page asks before a change, and how it says what became of it (0.9.11).

The answers come from the program that wrote: "The new order was read back" stands here only when
the writer said so, and "Nothing was changed" only when the record shows no step of the change.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

from beatneat.application.playlist_contract import Document
from beatneat.ui import review_messages as words
from beatneat.ui.playlist_arrange_client import LOST
from beatneat.ui.playlist_arrange_history import shown_name
from beatneat.ui.playlist_arrange_model import (
    ReadPlaylist,
    ShownPlaylist,
    change_words,
    notice_text,
    playlist_words,
    song_name,
)
from beatneat.ui.program_undo import jriver_copy_question
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

type Tone = Literal["neutral", "ok", "danger"]
# The question names this many of the repeats that leave.
_NAMED: Final = 50
# What the programs say about the change stands in view up to this many different sentences.
_TOLD: Final = 2


def _eyebrow(programs: set[str]) -> str:
    if len(programs) > 1:
        return words.LISTS_ASK_CHANGES()
    files = programs == {"file"}
    return (words.RECIPE_EDITOR_CHANGES_FILE if files else words.RECIPE_EDITOR_CHANGES_PLEX)()


def _kind(programs: set[str]) -> Literal["write", "change"]:
    return "write" if "file" in programs else "change"


def _songs(count: int) -> str:
    return words.PLEX_PLAYLISTS_SONGS(n=count)


def _leaving(items: Sequence[ShownPlaylist]) -> str:
    """The repeats that leave, by name: the person sees them before saying yes."""

    lines: list[str] = []
    total = sum(item.leaves for item in items)
    for item in items:
        entries = item.playlist.entries
        for place, _stays in item.arranged.leaves:
            if len(lines) == _NAMED:
                break
            lines.append(words.LISTS_ASK_SONG_AT(song=song_name(entries[place]), place=place + 1))
    if total > len(lines):
        lines.append(words.LISTS_ASK_MORE(n=total - len(lines)))
    return "\n".join(lines)


def change_question(
    items: Sequence[tuple[ShownPlaylist, Document]],
    left_out: Sequence[tuple[str, Mapping[str, Any]]],
    copy_name: str | None,
) -> WriteConfirmationSpec:
    """The one question before the change. ``items``: what will change, with its preview."""

    shown = [item for item, _preview in items]
    first = shown[0]
    rows: list[ChangeRow] = []
    for item in shown:
        name, before, after = item.playlist.name, item.before, item.after
        if copy_name is not None:
            rows.append(ChangeRow(copy_name, words.LISTS_ASK_SONGS(), None, str(after.songs)))
            continue
        rows.append(ChangeRow(name, words.LISTS_ASK_SONGS(), str(before.songs), str(after.songs)))
        if item.leaves:
            rows.append(ChangeRow(name, words.LISTS_ASK_LEAVE(), None, str(item.leaves)))
        rows.append(ChangeRow(name, words.LISTS_ASK_MOVE(), None, str(item.moved)))
        if len(shown) == 1:
            sides = (str(before.side_by_side), str(after.side_by_side))
            rows.append(ChangeRow(name, words.LISTS_ASK_BESIDE(), *sides))
    if copy_name is not None:
        title, button = words.LISTS_ASK_COPY(name=copy_name), words.LISTS_ASK_COPY_BUTTON()
        summary = _songs(first.after.songs)
        steps = [words.LISTS_ASK_STEP_COPY(name=first.playlist.name)]
    else:
        title = (
            words.LISTS_ASK_CHANGE(name=first.playlist.name)
            if len(shown) == 1
            else words.LISTS_ASK_CHANGE_MANY(n=len(shown))
        )
        button = (
            words.LISTS_ASK_CHANGE_BUTTON_ONE()
            if len(shown) == 1
            else words.LISTS_ASK_CHANGE_BUTTON(n=len(shown))
        )
        summary = f"{change_words(shown)}."
        if len(shown) == 1:
            sides = (_songs(first.before.songs), _songs(first.after.songs))
            summary += " " + words.LISTS_ASK_NOW_AFTER(before=sides[0], after=sides[1])
        steps = [words.LISTS_ASK_STEP_CHECK()]
    # How each program is changed, in the writer's own words. It also says when an older Undo has
    # to wait, so it stands in view and not under "How this is done".
    told = tuple(dict.fromkeys(playlist_words(str(preview["message"])) for _item, preview in items))
    if len(told) <= _TOLD:
        summary = "\n".join([summary, *told])
    else:
        steps += told
        summary = f"{summary}\n{words.LISTS_ASK_OLDER()}"
    if any(preview.get("method") == "refill" for _item, preview in items):
        # A song added in the moment between emptying and filling could be lost.
        alone = words.LISTS_ASK_ALONE if len(shown) == 1 else words.LISTS_ASK_ALONE_MANY
        summary = f"{summary}\n{alone()}"
    programs = {item.playlist.program for item in shown}
    return WriteConfirmationSpec(
        title=title,
        summary=summary,
        rows=tuple(rows),
        steps=tuple(step for step in steps if step),
        problems=tuple(
            words.LISTS_ASK_LEFT_OUT(name=name, reason=notice_text(notice))
            for name, notice in left_out
        )
        + tuple(f"{item.playlist.name} · {line}" for item in shown for line in item.moved_pins),
        unchanged=(words.LISTS_ASK_STAYS_FILES(), words.LISTS_ASK_STAYS_PLAYS()),
        reversibility=words.LISTS_ASK_UNDO() if copy_name is None else words.LISTS_ASK_UNDO_COPY(),
        confirm_label=button,
        kind=_kind(programs),
        eyebrow=_eyebrow(programs),
        extra_details=_leaving(shown) if copy_name is None else "",
        extra_details_name=words.LISTS_ASK_WHO_LEAVES(),
        item_heading=words.LISTS_PLAYLIST(),
    )


def settle_question(change: Mapping[str, Any], choice: str) -> WriteConfirmationSpec | None:
    """The question before Undo, Put the old order back, or Keep. Continue finishes what was
    confirmed before, so it asks nothing."""

    if choice == "continue":
        return None
    name, copied = shown_name(change), bool(change.get("copy_name"))
    eyebrow = _eyebrow({str(change["program"])})
    if choice == "keep":
        return WriteConfirmationSpec(
            title=words.LISTS_ASK_KEEP_TITLE(name=name),
            summary=words.LISTS_ASK_KEEP_NOTE(),
            rows=(),
            steps=(),
            confirm_label=words.LISTS_ASK_KEEP_BUTTON(),
            kind="change",
            eyebrow=eyebrow,
        )
    if change.get("copy_program") == "jriver":
        return jriver_copy_question(name)
    if copied:
        return WriteConfirmationSpec(
            title=words.LISTS_ASK_REMOVE_TITLE(name=name),
            summary=words.LISTS_ASK_STEP_COPY(name=str(change["name"])),
            rows=(ChangeRow(name, words.LISTS_PLAYLIST(), name, None),),
            steps=(words.LISTS_ASK_UNDO_STEP(),),
            confirm_label=words.LISTS_ASK_REMOVE_BUTTON(),
            kind="remove",
            eyebrow=eyebrow,
            item_heading=words.LISTS_PLAYLIST(),
        )
    title = words.LISTS_ASK_UNDO_TITLE if choice == "undo" else words.LISTS_ASK_PUT_BACK_TITLE
    return WriteConfirmationSpec(
        title=title(name=name),
        summary=words.LISTS_ASK_OLD_ORDER(),
        rows=(),
        steps=(words.LISTS_ASK_UNDO_STEP(),),
        unchanged=(words.LISTS_ASK_STAYS_FILES(), words.LISTS_ASK_STAYS_PLAYS()),
        confirm_label=words.LISTS_ASK_PUT_BACK_BUTTON(),
        kind=_kind({str(change["program"])}),
        eyebrow=eyebrow,
    )


# ---- what became of it ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Ending:
    """``finished``: every picked playlist is as it was wanted. ``some``: at least one is."""

    text: str
    tone: Tone
    finished: bool
    some: bool


_GOOD: Final = frozenset({"applied", "undone", "kept"})


def _said(row: Mapping[str, Any]) -> str:
    """The writer's own sentence about one playlist."""

    return " ".join(
        playlist_words(str(part)) for part in (row.get("message"), row.get("help")) if part
    )


def _line(row: Mapping[str, Any]) -> str:
    name, status, said = shown_name(row), row["status"], _said(row)
    if status == "applied":
        done = words.LISTS_DONE_COPY if row.get("copy_name") else words.LISTS_DONE
        return f"{done(name=name)} {said}".strip()
    if status == "undone":
        if row.get("copy_program") == "jriver":
            return words.LISTS_UNDONE_JRIVER(name=name)
        if row.get("copy_name"):
            return words.LISTS_UNDONE_COPY(name=name)
        return f"{words.LISTS_UNDONE(name=name)} {said}".strip()
    if status == "kept":
        return f"{words.LISTS_KEPT(name=name)} {said}".strip()
    if status == LOST:
        return " ".join(part for part in (words.LISTS_LOST(name=name), said) if part)
    if status == "interrupted":
        return words.LISTS_LINE(name=name, text=said or words.LISTS_HISTORY_OPEN_STATE())
    if status == "stopped":
        return words.LISTS_LINE(name=name, text=said or words.LISTS_CANCELLED())
    if row.get("choices") and said:
        # A way on was refused: the playlist still is as the change before left it, so only the
        # writer can say what that is.
        return words.LISTS_LINE(name=name, text=said)
    return words.LISTS_LINE(name=name, text=f"{words.LISTS_NOT_ANY()} {said}".strip())


def ending(
    rows: Sequence[Mapping[str, Any]], left_out: Sequence[tuple[str, Mapping[str, Any]]] = ()
) -> Ending:
    """One sentence for one playlist; for several, how many are done, then each other one.
    ``left_out``: the picked playlists that could not be changed, with their notices."""

    good = [row for row in rows if row["status"] in _GOOD]
    others = [row for row in rows if row["status"] not in _GOOD]
    finished = bool(rows) and not others and not left_out
    # A step that was stopped is no alarm, unless the change before it is still half done.
    calm = all(
        row["status"] == "stopped" and not set(row.get("choices") or ()) - {"undo"}
        for row in others
    )
    tone: Tone = "ok" if finished else "neutral" if calm else "danger"
    if len(rows) == 1 and not left_out:
        return Ending(_line(rows[0]), tone, finished, bool(good))
    if finished:
        text = f"{words.LISTS_DONE_MANY(n=len(rows))} {words.LISTS_DONE_UNDO_EACH()}"
        return Ending(text, tone, finished, True)
    lines = [words.LISTS_DONE_SOME(done=len(good), total=len(rows) + len(left_out))]
    lines += [_line(row) for row in others]
    lines += [words.LISTS_LINE(name=name, text=notice_text(notice)) for name, notice in left_out]
    return Ending("\n".join(lines), tone, finished, bool(good))


def as_change(row: Mapping[str, Any]) -> Document | None:
    """A written playlist as History has it, while something can still be done about it. An Undo
    that was refused left the change as it was: done. The same Undo is refused again, so it waits
    in History."""

    choices = set(row.get("choices") or ())
    if not row.get("change_id") or not choices:
        return None
    if row["status"] == "refused" and choices == {"undo"}:
        return None
    state = "done" if row["status"] == "applied" else "open"
    return {**row, "state": state}


def refusal(rows: Sequence[tuple[ReadPlaylist, Mapping[str, Any]]]) -> str:
    """Why the preview gave nothing to confirm."""

    lines = [
        words.LISTS_LINE(name=playlist.name, text=notice_text(notice)) for playlist, notice in rows
    ]
    if any(notice["code"] == "open_change" for _playlist, notice in rows):
        return "\n".join(lines)  # an earlier change did change something
    return "\n".join([words.LISTS_NOT_ANY(), *lines])


__all__ = [
    "Ending",
    "Tone",
    "as_change",
    "change_question",
    "ending",
    "refusal",
    "settle_question",
]
