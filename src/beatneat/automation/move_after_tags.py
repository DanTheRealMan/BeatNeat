"""After an Apply with Navidrome on: let it read the new tags, then move the files (0.8.67).

Navidrome loses a song's plays and ratings when its tags and its place both change between two of
its scans. So Apply writes the tags where the file is (``metadata_mutation.tags_before_move``), one
scan follows, and only then the confirmed moves, as Rename only… makes them. Nothing is stored: if
the run ends in between, the files stay where they are and Rename only… offers them."""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from itertools import groupby
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from beatneat.application.home_overview import plural
from beatneat.db.navidrome_moves import SongKey, song_key

if TYPE_CHECKING:
    from beatneat.application.bulk_metadata_mutation import BulkMutationMember
    from beatneat.application.companion_files import ConfirmedCompanionMoves
    from beatneat.application.filename_rename import FilenameRenamePlan
    from beatneat.application.mutation_plan import SourceIdentity
    from beatneat.audio.id3_writer import ManagedID3Values
    from beatneat.automation.service import AutomationService

_LOG = logging.getLogger(__name__)
# What happens to the files when Navidrome doesn't answer, chosen before Apply.
type WhenUnread = Literal["leave", "move"]
MOVE_ANYWAY = "Move the files even if Navidrome doesn't answer (their plays can be lost)"
_LARGEST_PLAN = 256
RENAME_LATER = "Use Review > More > Rename only… to try again."


def when_unread(value: object) -> WhenUnread:
    if value == "leave" or value == "move":
        return "move" if value == "move" else "leave"
    raise ValueError("navidrome_unread is leave or move.")


def moves_waiting(members: Iterable[BulkMutationMember]) -> dict[Path, Path]:
    """A batch's files that move after its tags, each with its confirmed place."""

    return {
        member.manifest.target_path: member.moves_after_navidrome
        for member in members
        if member.moves_after_navidrome is not None
    }


def moves_confirmation(confirmation_id: str, moves: Mapping[Path, Path]) -> str:
    """The confirmation also covers the places the files move to."""

    if not moves:
        return confirmation_id
    places = sorted((str(path), str(target)) for path, target in moves.items())
    return hashlib.sha256(json.dumps([confirmation_id, places]).encode()).hexdigest()


def tag_write_confirmation(base_id: str, pending: Iterable[Path], write_now: bool) -> str:
    """An earlier preview never accepts a loss of plays, even on the same manifest."""
    if not isinstance(write_now, bool):
        raise ValueError("navidrome_write_now must be true or false.")
    if not write_now:
        return base_id
    names = sorted(str(path) for path in pending)
    if not names:
        raise ValueError("There are no unread moves. Preview again without Write now.")
    return hashlib.sha256(json.dumps(["navidrome_write_now", base_id, names]).encode()).hexdigest()


def unread_move_preview(paths: Iterable[Path], total: int, write_now: bool) -> dict[str, Any]:
    names = sorted(str(path) for path in paths)
    if not names:
        return {}
    count = len(names)
    message = f"{count:,} of {plural(total, 'song')} " + (
        "waits until Navidrome has read its move."
        if count == 1
        else "wait until Navidrome has read their move."
    )
    return {
        "navidrome_unread_moves": names,
        "navidrome_wait_note": message
        + (
            " Write now. Navidrome loses the plays of these songs."
            if write_now
            else " If it cannot finish, the whole group waits."
        ),
        "navidrome_write_now": write_now,
    }


def moves_note(moves: Mapping[Path, Path], copies: int = 0) -> str | None:
    """What a confirmation says about the moves that wait. ``copies``: how many stay, because
    Navidrome may still know a removed file with the same tags."""

    if not moves:
        return None
    note = (
        "The file moves after Navidrome has read its new tags."
        if len(moves) == 1
        else f"{plural(len(moves), 'file')} move after Navidrome has read their new tags."
    )
    return f"{note} {copies_words(copies)}" if copies else note


def copies_words(count: int) -> str:
    """Why songs with a removed copy stay where they are, and what helps."""

    return (
        f"{plural(count, 'song')} {'has' if count == 1 else 'have'} the same tags as a file that "
        f"was removed. Navidrome can give {'its' if count == 1 else 'their'} plays to that file, "
        f"so {'it stays' if count == 1 else 'they stay'} in place. Delete the removed files "
        "under Missing files in Navidrome first, or choose to move the files anyway."
    )


def planned_songs(members: Iterable[BulkMutationMember]) -> dict[Path, SongKey | None]:
    """The songs of a plan that move, by the tags the plan writes."""

    return {
        member.manifest.target_path: planned_song(member.manifest.managed_values)
        for member in members
        if member.moves_after_navidrome is not None
    }


def planned_song(values: ManagedID3Values) -> SongKey:
    return song_key(
        values.album_artist,
        values.artist,
        values.album,
        values.disc_number,
        values.track_number,
        values.title,
    )


def _plans(moves: Mapping[Path, Path], together: int) -> Iterator[dict[Path, Path]]:
    """Whole folders, so an album's pictures go with it; small ones share one rename."""

    plan: dict[Path, Path] = {}
    ordered = sorted(moves.items(), key=lambda item: (str(item[0].parent), item[0].name))
    for _folder, items in groupby(ordered, key=lambda item: item[0].parent):
        folder = list(items)
        for start in range(0, len(folder), _LARGEST_PLAN):
            part = dict(folder[start : start + _LARGEST_PLAN])
            if plan and len(plan) + len(part) > together:
                yield plan
                plan = {}
            plan |= part
    if plan:
        yield plan


def move_after_tags(
    service: AutomationService,
    moves: Mapping[Path, Path],
    *,
    unread: WhenUnread = "leave",
    applied: Mapping[Path, str] | None = None,
    synchronize_plex: bool = True,
    by_album: bool = False,
    filename_only: Mapping[Path, SourceIdentity] | None = None,
    confirmed_companions: Mapping[str, ConfirmedCompanionMoves] | None = None,
    review_paths: Callable[[FilenameRenamePlan], set[Path]] | None = None,
    naming_template: str | None = None,
    path_update_mode: Literal["standardized", "keep_current"] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    """Move files whose new tags were just written to the places their Apply confirmed.

    ``applied``: each file's Apply, so its Undo finds the move again. ``by_album``: one
    rename, with its own Undo, per folder. Full Auto also supplies its approved companions
    and source identities for files that did not need a tag write."""

    def cancelled() -> bool:
        return is_cancelled is not None and is_cancelled()

    total = len(moves)

    def say(done: int, words: str) -> None:
        if progress is not None:
            progress(done, total, words)

    def move(plan: dict[Path, Path]) -> list[dict[str, str]]:
        receipt = service.rename_after_tags(
            plan,
            applied=applied or {},
            filename_only=filename_only or {},
            confirmed_companions=confirmed_companions or {},
            review_paths=review_paths,
            naming_template=naming_template,
            path_update_mode=path_update_mode,
            is_cancelled=cancelled,
        )
        return [
            {**change, "operation_id": receipt["operation_id"]} for change in receipt["changes"]
        ]

    navidrome = service.media_server_operations.navidrome
    say(0, "Waiting for Navidrome to read the new tags")
    began = time.monotonic()
    problem = None if navidrome is None else navidrome.read_before_moving(is_cancelled=cancelled)
    waited = time.monotonic() - began
    moved: list[dict[str, str]] = []
    reasons: list[str] = []
    copies: frozenset[Path] = frozenset()
    if navidrome is not None and unread == "leave" and problem is None:
        copies = navidrome.removed_copies(dict.fromkeys(moves))
        moves = {path: place for path, place in moves.items() if path not in copies}
    stopped = cancelled()
    if not stopped and (problem is None or unread == "move"):
        waiting = list(_plans(moves, 1 if by_album else _LARGEST_PLAN))
        while waiting and not stopped:
            plan = waiting.pop(0)
            say(len(moved), "Moving the files")
            if cancelled():
                stopped = True
                break
            try:
                moved.extend(move(plan))
            except Exception as error:
                # The tags are written: whatever stops a move is said, never raised.
                _LOG.info("A move after new tags was refused.", exc_info=True)
                # One album that can't move never holds back the others.
                albums = list(_plans(plan, 1))
                if len(albums) > 1:
                    waiting[:0] = albums
                else:
                    reasons.append(str(error))
            stopped = cancelled()
    left = total - len(moved)
    say(len(moved), "Done")
    if moved and synchronize_plex:
        plex_sync = service.synchronize_moved_files(
            [(Path(change["source"]), Path(change["target"])) for change in moved]
        )
    else:
        plex_sync = None
    return {
        "status": "moved"
        if not left
        else "cancelled"
        if stopped
        else "partly"
        if moved
        else "left",
        "moved_count": len(moved),
        "left_count": left,
        "moves": moved,
        "message": _message(
            len(moved),
            left,
            problem=problem,
            held=unread == "leave",
            stopped=stopped,
            copies=len(copies),
        ),
        "removed_copy_count": len(copies),
        "reasons": reasons[:20],
        "waited_seconds": round(waited, 2),
        **({} if plex_sync is None else {"plex_sync": plex_sync}),
    }


def _message(
    moved: int, left: int, *, problem: str | None, held: bool, stopped: bool, copies: int
) -> str:
    if not left:
        if problem is None:
            return f"{plural(moved, 'file')} moved after Navidrome read the new tags."
        return (
            f"{plural(moved, 'file')} moved. {problem} "
            f"{'Its' if moved == 1 else 'Their'} plays can be lost."
        )
    said = f"New tags written to {plural(left, 'song')}. "
    said += "Its file wasn't moved" if left == 1 else "Their files weren't moved"
    if stopped:
        return f"{said}, because you cancelled. {RENAME_LATER}"
    if problem is not None and held:
        from beatneat.application.navidrome_scans import NavidromeScanWorker

        if problem == NavidromeScanWorker.problem("scan_error")["message"]:
            return f"{said}. {problem} {RENAME_LATER} To move anyway, choose “{MOVE_ANYWAY}”."
        return f"{said}. {problem} {RENAME_LATER}"
    if copies == left:
        return f"{said}. {copies_words(copies)} {RENAME_LATER}"
    return f"{said}, because the new place can't be used now. {RENAME_LATER}"


__all__ = [
    "MOVE_ANYWAY",
    "RENAME_LATER",
    "WhenUnread",
    "copies_words",
    "move_after_tags",
    "moves_confirmation",
    "moves_note",
    "moves_waiting",
    "planned_songs",
    "when_unread",
]
