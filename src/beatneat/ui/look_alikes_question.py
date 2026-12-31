"""The question before Fingerprint look-alikes moves copies (0.9.10), from the removal preview
that Duplicates uses too: a damaged copy that stays, every copy that goes, what goes along with it
(playlist places, ratings, plays, files beside it), what is lost, and what Undo can bring back."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from beatneat.application.duplicate_recycle import RemovalDestination
from beatneat.application.look_alikes import ChosenGroup
from beatneat.config import UserSettings
from beatneat.domain.plex_user_data import ALWAYS_USER_KINDS
from beatneat.messages import Message
from beatneat.ui import review_messages as msg
from beatneat.ui.duplicate_refusals import display_reasons
from beatneat.ui.duplicates_controller import follow_rows
from beatneat.ui.duplicates_presenter import stars
from beatneat.ui.playlist_file_confirmation import (
    playlist_removal_dialog_fields,
    playlist_removal_rows,
)
from beatneat.ui.window_text import folder_and_name
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

# Reasons that mean the group is not what the page showed: its marks are taken off.
_CHANGED: Final[Mapping[str, Message]] = {
    "not_a_group": msg.LOOK_ALIKES_LEFT_GROUP,
    "copy_changed": msg.LOOK_ALIKES_LEFT_COPY,
    "keep_changed": msg.LOOK_ALIKES_LEFT_KEEP,
    "same_file": msg.LOOK_ALIKES_LEFT_SAME,
    "same_file_as_kept": msg.LOOK_ALIKES_LEFT_SAME,
    "changed_since_scan": msg.LOOK_ALIKES_LEFT_COPY,
    "unavailable": msg.LOOK_ALIKES_LEFT_COPY,
}
# What a copy that goes loses, by the reason why it can't be passed on.
_LOST: Final[Mapping[str, Message]] = {
    "target_format_keeps_no_frames": msg.LOOK_ALIKES_LOST_TAG,
    "user_data_write_refused": msg.LOOK_ALIKES_LOST_TAG,
    "user_data_target_not_in_plex": msg.LOOK_ALIKES_LOST_NO_PLEX,
}
# How many files a list names before it only counts them.
_NAMED: Final = 3


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _entries(value: object) -> list[Mapping[str, Any]]:
    return [each for each in value if isinstance(each, Mapping)] if isinstance(value, list) else []


def group_key(group: Mapping[str, Any]) -> str:
    """The page's group that a group of the preview stands for."""

    return str(_mapping(group.get("refusal_detail")).get("chosen") or "")


def reason_words(code: str) -> str:
    known = _CHANGED.get(code)
    return known() if known is not None else display_reasons.get(code, code).rstrip(". ")


def left_out(preview: Mapping[str, Any]) -> tuple[dict[str, str], dict[str, str]]:
    """The groups that this removal leaves out, each with the reason in words: first those that
    changed after the check, then those that stay marked because something else is in the way."""

    changed: dict[str, str] = {}
    held: dict[str, str] = {}
    for each in _entries(preview.get("chosen_refused")):
        changed[str(each["key"])] = reason_words(str(each["reason"]))
    for group in _entries(preview.get("refused")):
        codes = [str(entry.get("code")) for entry in _entries(group.get("refused"))]
        code = next(iter(codes), "not_a_group")
        (changed if code in _CHANGED else held)[group_key(group)] = reason_words(code)
    return changed, held


def left_out_problems(reasons: Iterable[str], waiting: int = 0) -> tuple[str, ...]:
    """How many groups were left out for each reason, and how many wait for the next removal."""

    lines = [
        msg.LOOK_ALIKES_CONFIRM_LEFT(n=count, why=why) for why, count in Counter(reasons).items()
    ]
    if waiting:
        lines.append(msg.LOOK_ALIKES_CONFIRM_WAITING(n=waiting))
    return tuple(lines)


def place_words(destination: RemovalDestination) -> str:
    return (
        msg.LOOK_ALIKES_PLACE_RECOVERY()
        if destination == "managed_recovery"
        else msg.LOOK_ALIKES_PLACE_BIN()
    )


def _damaged_lines(groups: Iterable[Mapping[str, Any]]) -> list[str]:
    """A person may keep a damaged copy. The question says so first."""

    names: list[str] = []
    for group in groups:
        kept = [member for member in _entries(group.get("members")) if member.get("kept")]
        if kept and all(member.get("integrity") == "damaged" for member in kept):
            names.append(folder_and_name(str(kept[0]["path"])))
    lines = [msg.LOOK_ALIKES_STAYS_DAMAGED(name=name) for name in names[:_NAMED]]
    if len(names) > _NAMED:
        lines.append(msg.LOOK_ALIKES_STAYS_DAMAGED_MORE(n=len(names) - _NAMED))
    return lines


def _lost_in_plex(carry: Mapping[str, Any], lost: dict[str, list[str]]) -> None:
    plex = _mapping(carry.get("plex"))
    before = _mapping(carry.get("plex_target"))
    rating = _mapping(plex.get("rating")).get("after") or before.get("user_rating")
    counted = int(before.get("view_count") or 0) + int(plex.get("plays_to_add") or 0)
    names: list[str] = [
        str(name)
        for kind, values in _mapping(plex.get("tags_not_carried")).items()
        if kind in ALWAYS_USER_KINDS
        for name in values
    ]
    for source in _entries(plex.get("sources")):
        if source.get("shared_identity"):
            continue
        what = lost.setdefault(str(source.get("path")), [])
        if (own := source.get("user_rating")) and own != rating:
            what.append(msg.LOOK_ALIKES_LOST_RATING(stars=stars(own)))
        if (played := int(source.get("view_count") or 0)) > counted:
            what.append(msg.LOOK_ALIKES_LOST_PLAYS(n=played - counted))
        if skipped := int(source.get("skip_count") or 0):
            what.append(msg.LOOK_ALIKES_LOST_SKIPS(n=skipped))
        if names:
            what.append(msg.LOOK_ALIKES_LOST_TAGS(names=", ".join(names)))
            names = []


def _lost_lines(preview: Mapping[str, Any], settings: UserSettings) -> list[str]:
    """What the copies that go have and the copies that stay do not get."""

    lost: dict[str, list[str]] = {}
    for group in _entries(preview.get("groups")):
        unread = bool(_mapping(group.get("refusal_detail")).get("user_data_notes"))
        for carry in _entries(group.get("user_data")):
            removed = [str(path) for path in carry.get("removed_paths") or ()]
            _lost_in_plex(carry, lost)
            for each in _entries(_mapping(carry.get("file_frames")).get("not_carried")):
                if each.get("path"):
                    lost.setdefault(str(each["path"]), []).append(msg.LOOK_ALIKES_LOST_TAG())
            for note in _entries(carry.get("notes")):
                words = _LOST.get(str(note.get("code")), msg.LOOK_ALIKES_LOST_UNREAD)()
                holders = [str(path) for path in note.get("removed_paths") or ()]
                for path in holders or (
                    [str(note["path"])] if note.get("path") in removed else removed
                ):
                    lost.setdefault(path, []).append(words)
        if unread:
            for path in group.get("remove_paths") or ():
                lost.setdefault(str(path), []).append(msg.LOOK_ALIKES_LOST_UNREAD())
    named = [(path, list(dict.fromkeys(what))) for path, what in lost.items() if what]
    lines = [
        msg.LOOK_ALIKES_LOST(name=folder_and_name(path), what=", ".join(what))
        for path, what in named[:_NAMED]
    ]
    if len(named) > _NAMED:
        lines.append(msg.LOOK_ALIKES_LOST_MORE(n=len(named) - _NAMED))
    if _mapping(preview.get("user_data")).get("status") == "off":
        lines.append(msg.LOOK_ALIKES_LOST_OFF())
    if not settings.plex_enabled and settings.plex_library_key:
        lines.append(msg.LOOK_ALIKES_LOST_PLEX_OFF())
    if not settings.playlist_files_follow_changes:
        lines.append(msg.LOOK_ALIKES_LOST_FILES())
    return lines


def removal_question(
    preview: Mapping[str, Any],
    chosen: Sequence[ChosenGroup],
    settings: UserSettings,
    *,
    problems: tuple[str, ...] = (),
) -> WriteConfirmationSpec:
    destinations = _mapping(preview.get("removal_destinations"))
    planned = {group_key(group): group for group in _entries(preview.get("groups"))}
    rows: list[ChangeRow] = []
    for group in chosen:
        kept = [file.path for file in group.stays]
        for path in planned.get(group.key, {}).get("remove_paths") or ():
            rows.append(
                ChangeRow(
                    track=Path(path).name,
                    file=str(path),
                    field=msg.LOOK_ALIKES_CONFIRM_KEPT(name=kept[0].name),
                    before=str(Path(path).parent),
                    after=place_words(destinations[path]),
                    tooltip="\n".join(
                        [
                            str(path),
                            *(msg.LOOK_ALIKES_CONFIRM_KEPT(name=str(each)) for each in kept),
                        ]
                    ),
                )
            )
    count = len(rows)
    along, has_plex, has_playlist = follow_rows(preview)
    used = set(destinations.values())
    managed, binned = "managed_recovery" in used, "windows_recycle_bin" in used
    if managed and binned:
        summary = msg.LOOK_ALIKES_CONFIRM_BOTH(
            first=msg.LOOK_ALIKES_PLACE_BIN(), second=msg.LOOK_ALIKES_PLACE_RECOVERY()
        )
    else:
        summary = msg.LOOK_ALIKES_CONFIRM_ALL(n=count, place=place_words(next(iter(used))))
    steps = [msg.LOOK_ALIKES_STEP_CHECK()]
    if has_plex or has_playlist:
        steps.append(msg.LOOK_ALIKES_STEP_PLEX())
    steps.extend(str(note) for note in preview.get("media_server_notes") or ())
    undo = []
    if managed:
        steps.append(msg.LOOK_ALIKES_STEP_RECOVERY())
        undo.append(msg.LOOK_ALIKES_UNDO_RECOVERY())
    if binned:
        steps.append(msg.LOOK_ALIKES_STEP_BIN())
        undo.append(msg.LOOK_ALIKES_UNDO_BIN())
    if has_playlist:
        undo.append(msg.LOOK_ALIKES_UNDO_PLAYLISTS())
    steps.append(msg.LOOK_ALIKES_STEP_RECORD())
    capacity = _mapping(preview.get("recovery_capacity"))
    low = str(capacity.get("message") or "") if capacity.get("low_disk_warning") else ""
    said = (
        *_damaged_lines(planned.values()),
        *_lost_lines(preview, settings),
        *problems,
        *((low,) if low else ()),
    )
    return WriteConfirmationSpec(
        title=msg.LOOK_ALIKES_CONFIRM_TITLE(n=count),
        summary=summary,
        rows=(*rows, *along, *playlist_removal_rows(preview)),
        steps=tuple(steps),
        **playlist_removal_dialog_fields(preview, said),
        unchanged=(msg.DUP_CONFIRM_AUDIO(), msg.DUP_RESTORE_OTHER()),
        reversibility=" ".join(undo),
        # What has no Undo here is said in view, not in the details.
        no_undo=binned or has_playlist,
        can_undo=managed,
        kind="remove",
        item_heading=msg.LOOK_ALIKES_CONFIRM_ITEM(),
    ).for_files(row.file for row in rows)


__all__ = [
    "group_key",
    "left_out",
    "left_out_problems",
    "place_words",
    "reason_words",
    "removal_question",
]
