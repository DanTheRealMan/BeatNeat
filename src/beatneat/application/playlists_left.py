"""The playlists that an Undo leaves as they are (0.9.10).

A song comes back although a playlist can't get its line back: something else saved the playlist
since and has no line of the song any more, or it is gone. That playlist stays exactly as it is, and
the result, Activity and the API name it. The other playlists of the same change get their lines
back. A removed song has no line that could be found: when nobody can tell its place, it goes beside
its former neighbor, and that playlist is named, too (``playlist_placed``).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal, cast

if TYPE_CHECKING:
    from beatneat.application.playlist_file_updates import PlaylistEdit

type LeftCode = Literal[
    "playlist_changed",
    "playlist_missing",
    "playlist_copy_missing",
    "playlist_out_of_reach",
    # 0.9.13: its lines and the saved version name the folder that moved.
    "playlist_folder_moved",
    # It has the song's line again, but nobody can tell whether at its former place.
    "playlist_placed",
    # Another program saved it since. It has this change's lines again, and nothing else changed.
    "playlist_own_lines",
    # 0.9.10: another program saved it while an Apply in parts was moving the songs in it.
    "playlist_old_names",
    # None of its lines is this file's any more. Nothing to say to anybody.
    "playlist_not_needed",
]
LEFT_REASONS: Final[Mapping[LeftCode, str]] = {
    "playlist_changed": (
        "Another program changed the playlist. BeatNeat left it as it is. "
        "Check the song's path in your playlist editor."
    ),
    "playlist_missing": "The playlist is not in its place any more.",
    "playlist_copy_missing": (
        "The saved copy of the playlist is gone. The playlist was left as it is."
    ),
    "playlist_out_of_reach": (
        "The playlist's folder is not in the Library now. It was left as it is."
    ),
    "playlist_folder_moved": (
        "The music folder moved since. The playlist was left as it is. Add the song to it again."
    ),
    "playlist_placed": (
        "The playlist was changed by something else since. The song is back beside its former "
        "neighbor. Check its place."
    ),
    "playlist_own_lines": (
        "Another program saved this playlist meanwhile. BeatNeat changes only its own lines there. "
        "Activity can bring back the version before."
    ),
    "playlist_old_names": (
        "Another program changed this playlist during the Apply, or it could not be read. It was "
        "left as it is, so it can still name songs at their old places. With the playlist index "
        "on, Check for new playlists now in Settings > Tags and names > File and folder names "
        "finds it, and Home lists it under Playlists to catch up."
    ),
    "playlist_not_needed": "The playlist has no line of this song any more.",
}
# These playlists have the song's line again. A person has to know of them all the same.
CHANGED_TOO: Final[frozenset[str]] = frozenset({"playlist_placed", "playlist_own_lines"})
# 0.9.10: for a removal, after the reason. BeatNeat doesn't look for the line of a removed song.
REMOVED_SONG_STAYS: Final = (
    "If it still names the removed song, take that line out in the program that saved the playlist."
)
# Not one that is left: its lines can come back once it can be reached, so the whole Undo waits.
PLAYLIST_BUSY: Final = (
    'The playlist "{path}" can\'t be opened now. Another program may be using it. Close it, then '
    "try again."
)
PLAYLIST_FOLDER_AWAY: Final = (
    'The library folder of the playlist "{path}" can\'t be reached now. Connect it and scan it, '
    "then try again."
)
# The journal's name for them on a finished removal, restore or Undo.
PLAYLISTS_LEFT: Final = "playlists_left"
# 0.9.10: songs of an Apply in parts whose new name another file took meanwhile.
NAMES_KEPT: Final = "names_kept"
NAME_KEPT: Final = "It has its new tags and kept its name. Another file has the new name now."
_NAMED_PLAYLISTS: Final = 3


@dataclass(frozen=True, slots=True)
class PlaylistLeft:
    """A playlist that an Undo leaves as it is, although the song in it comes back."""

    path: Path
    code: LeftCode
    songs: str = ""
    kept_copy: str = ""

    def with_songs(self, edits: Iterable[PlaylistEdit]) -> PlaylistLeft:
        """Add display names from the plan without changing the journal's evidence."""
        if self.code != "playlist_changed" or self.songs:
            return self
        names = dict.fromkeys(
            f'"{text}"'
            for edit in edits
            if edit.path == self.path
            for entry in edit.entries
            for text in (entry.before, entry.after)
            if text
        )
        return replace(self, songs=", ".join(names))

    def document(self) -> dict[str, str]:
        if self.code == "playlist_changed" and self.songs:
            if self.kept_copy:
                return {
                    **self.record(),
                    "songs": self.songs,
                    "kept_copy": self.kept_copy,
                    "message": (
                        "This playlist changed since BeatNeat updated it. "
                        "It still plays the kept copy wherever it is listed. "
                        f"Open it in your playlist editor and check {self.songs}."
                    ),
                }
            return {
                **self.record(),
                "songs": self.songs,
                "message": (
                    "BeatNeat couldn't tell which entries to change. "
                    f"Open the playlist in your playlist editor and check {self.songs}."
                ),
            }
        return {**self.record(), "message": LEFT_REASONS[self.code]}

    def record(self) -> dict[str, str]:
        """For the journal: without the words."""

        return {"path": str(self.path), "code": self.code}


def playlists_left_from(value: object) -> tuple[PlaylistLeft, ...]:
    """The playlists that a journal entry names (``PLAYLISTS_LEFT``). A removal's names only
    their paths."""

    if value is None:
        return ()
    if not isinstance(value, list):
        raise ValueError("The playlists that an Undo left are malformed.")
    left = []
    for each in value:
        if isinstance(each, str):
            each = {"path": each, "code": "playlist_changed"}
        if (
            not isinstance(each, dict)
            or not {"path", "code"}
            <= set(each)
            <= {"path", "code", "message", "songs", "kept_copy"}
            or not isinstance(each.get("kept_copy", ""), str)
            or ("kept_copy" in each and "songs" not in each)
            or not isinstance(each["path"], str)
            or not isinstance(each.get("songs", ""), str)
            or each["code"] not in LEFT_REASONS
        ):
            raise ValueError("The playlists that an Undo left are malformed.")
        item = PlaylistLeft(
            Path(each["path"]),
            cast(LeftCode, each["code"]),
            each.get("songs", ""),
            each.get("kept_copy", ""),
        )
        if "songs" in each and each != item.document():
            raise ValueError("The playlists that an Undo left are malformed.")
        left.append(item)
    return tuple(left)


def playlists_result(
    planned: Iterable[PlaylistEdit], left: Sequence[PlaylistLeft]
) -> dict[str, list[Any]]:
    """What an Undo's result says of its playlists: those that have their lines back, and those
    that stay as they are, with the reason. Nothing for a change without playlists."""

    names: dict[Path, list[PlaylistEdit]] = {}
    for edit in planned:
        names.setdefault(edit.path, []).append(edit)
    if not names:
        return {}
    stay = {each.path: each.with_songs(names.get(each.path, ())) for each in left}
    named = worth_naming(stay.values())
    return {
        "restored_playlist_paths": [
            str(path) for path in names if path not in stay or stay[path].code in CHANGED_TOO
        ],
        **({PLAYLISTS_LEFT: [each.document() for each in named]} if named else {}),
    }


def worth_naming(left: Iterable[PlaylistLeft]) -> tuple[PlaylistLeft, ...]:
    """The playlists that a person has to know of."""

    return tuple(each for each in left if each.code != "playlist_not_needed")


def playlists_left_in(results: Iterable[Mapping[str, Any]]) -> dict[str, list[Any]]:
    """What the results of several Undos say of the playlists that stay as they are, once each.
    Nothing when every playlist has its lines back."""

    left = {each["path"]: each for result in results for each in result.get(PLAYLISTS_LEFT) or ()}
    return {PLAYLISTS_LEFT: list(left.values())} if left else {}


def removal_left_document(left: Iterable[Path]) -> dict[str, list[dict[str, str]]]:
    """0.9.10: what a removal's answer says of the playlists that something else saved while the
    song left its folder. Nothing when every playlist has its change."""

    named = [PlaylistLeft(path, "playlist_changed").document() for path in left]
    for each in named:
        each["message"] = f"{each['message']} {REMOVED_SONG_STAYS}"
    return {PLAYLISTS_LEFT: named} if named else {}


def playlists_left_text(paths: Sequence[Path | str]) -> str:
    """Which playlists were left as another program saved them."""

    named = ", ".join(f'"{path}"' for path in paths[:_NAMED_PLAYLISTS])
    more = len(paths) - _NAMED_PLAYLISTS
    return (
        "Another program changed a playlist in the meantime, so BeatNeat left it as it is: "
        f"{named}{f' and {more:,} more' if more > 0 else ''}."
    )


def playlists_left_sentences(left: Iterable[PlaylistLeft]) -> str:
    """The playlists that stay as they are, each with its reason: the first ones by name."""

    every = worth_naming(left)
    said = [f'"{each.path}": {LEFT_REASONS[each.code]}' for each in every[:_NAMED_PLAYLISTS]]
    if more := len(every) - _NAMED_PLAYLISTS if len(every) > _NAMED_PLAYLISTS else 0:
        said.append(f"{more:,} more {'playlist stays' if more == 1 else 'playlists stay'} as is.")
    return " ".join(said)
