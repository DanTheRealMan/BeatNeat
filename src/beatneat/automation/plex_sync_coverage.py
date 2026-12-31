"""What a Plex comparison could not compare (0.9.9).

"Plex already matches" is true only of what was really compared. A comparison therefore names
what went without an answer, each with its reason: a file that the last scan could not read, had
not read yet, did not find or could not reach, a cover that the file or Plex did not give, a Plex
artist that Plex said nothing about, a saved folder that no scan read whole by the current rules,
and after an update a track that was not read back.

A compared item carries its own (``not_compared``: ``{check: reason}``), so a later read of the
same track replaces it. ``not_compared`` sums them up for a result: one entry for each check and
reason, with the files (or folders) and what to do.
"""

from __future__ import annotations

import os
from collections.abc import Collection, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application.home_overview import plural
from beatneat.application.library_coverage import rescan_status
from beatneat.db.inventory_scope import UNREACHABLE_AT_SCAN_REASON, normalize_path
from beatneat.db.left_out_files import in_folders, left_out_scope, left_out_sql
from beatneat.db.models import InventoryRecordModel
from beatneat.ui.messages_tools_plex import PLEX_SYNC_WHY_ALBUM_UNREAD

TAGS: Final = "tags"
ARTWORK: Final = "artwork"
ARTIST: Final = "artist"
FOLDER: Final = "folder"
TRACK: Final = "track"

# What the state of a file in the library says of its tags there.
_FILE_STATES: Final[Mapping[str, str]] = {
    "error": "unreadable",
    "pending": "not_scanned",
    "unavailable": "not_found",
}
# {(check, reason): what happened and what to do}, in the order a result lists them.
MESSAGES: Final[Mapping[tuple[str, str], str]] = {
    (TAGS, "unreadable"): (
        "The last scan could not read the file, so its tags were not compared. Scan it again."
    ),
    (TAGS, "not_scanned"): (
        "The file was not scanned yet, so its tags were not compared. Scan it first."
    ),
    (TAGS, "not_found"): (
        "The last scan did not find the file, so it was not compared. Scan its folder again if "
        "the file is back."
    ),
    (TAGS, "not_reached"): (
        "The last scan could not reach the file, because its drive, share or folder did not "
        "answer, so it was not compared. Connect it, then scan its folder again."
    ),
    (ARTWORK, "membership_unread"): PLEX_SYNC_WHY_ALBUM_UNREAD.text,
    (ARTWORK, "no_answer"): (
        "The cover in the file or the one in Plex could not be read, so the two were not "
        "compared. Compare again later."
    ),
    (ARTIST, "no_answer"): (
        "Plex gave no answer about the artist that it lists the track under. Compare again later."
    ),
    (FOLDER, "not_scanned"): (
        "No scan has read the whole folder yet, or not by the current scan rules, so songs can "
        "be missing from the comparison. Scan it first."
    ),
    (TRACK, "not_read_back"): (
        "The update ended before the track was read back from Plex. Compare again to see it."
    ),
}


def tags_unread(status: object, error_message: str | None = None) -> str:
    """Why the library does not know a file's tags as they are ("": it does)."""

    if status == "unavailable" and error_message == UNREACHABLE_AT_SCAN_REASON:
        return "not_reached"
    return _FILE_STATES.get(str(status), "")


def tags_unknown(status: object) -> bool:
    """Whether the library's empty tags say nothing of the file: they were never read."""

    return tags_unread(status) in {"unreadable", "not_scanned"}


def item_not_compared(
    status: object, item: Mapping[str, Any], *, covers: bool, error_message: str | None = None
) -> dict[str, str]:
    """``{check: reason}`` of one compared track, whose file has ``status`` in the library.

    ``covers``: this comparison looks at the pictures too."""

    found = {TAGS: reason} if (reason := tags_unread(status, error_message)) else {}
    expected, differences = item.get("expected"), item.get("differences")
    if (
        covers
        and item.get("status") != "not_in_plex"
        and item.get("artwork_content_status") == "presence_only"
        and isinstance(expected, Mapping)
        and expected.get("artwork") == "present"
        and not (isinstance(differences, Mapping) and ARTWORK in differences)
    ):
        found[ARTWORK] = "no_answer"
    if covers and item.get("artwork_content_status") == "membership_unread":
        found[ARTWORK] = "membership_unread"
    return found


def without_artist_answer(comparison: dict[str, Any], paths: Collection[str]) -> dict[str, Any]:
    """``comparison`` whose items at ``paths`` say that Plex gave no answer about their artist."""

    if not paths:
        return comparison
    return comparison | {
        "items": [
            item | {"not_compared": {**(item.get("not_compared") or {}), ARTIST: "no_answer"}}
            if str(item.get("source_path", "")) in paths
            else item
            for item in comparison.get("items", [])
        ]
    }


def folders_left_out(session: Session, roots: Sequence[Path]) -> dict[str, list[str]]:
    """The files of these saved folders that no comparison sees, by reason (0.9.10): the rule is
    that of every check of the Library (``db/left_out_files``)."""

    row = InventoryRecordModel
    rule = left_out_sql(session, in_scope=True)
    scope = (*left_out_scope(session), in_folders(roots))
    return {
        reason: list(
            session.scalars(
                select(row.path).where(rule.every, kind, *scope).order_by(row.normalized_path)
            )
        )
        for reason, kind in (("not_found", rule.gone), ("not_reached", rule.unreachable))
    }


def folder_gaps(session: Session, roots: Sequence[Path]) -> list[dict[str, Any]]:
    """What a comparison of these saved folders leaves out, as ``not_compared`` says it: files that
    the last scan did not find or could not reach, and folders no scan read whole by today's
    rules."""

    covered = {
        normalize_path(Path(root["path"])): bool(root["covered"])
        for root in rescan_status(session)["roots"]
    }
    return not_compared(
        (),
        **folders_left_out(session, roots),
        folders=[str(root) for root in roots if not _covered_by_scan(root, covered)],
    )


def _covered_by_scan(folder: Path, scanned: Mapping[str, bool]) -> bool:
    """Whether a whole scan walked ``folder``. ``scanned`` says it of the saved folders, but
    of one inside another only through the outer one, which is scanned with its folders."""

    key = normalize_path(folder)
    if key in scanned:
        return scanned[key]
    return any(
        whole and key.startswith(root.rstrip("\\/") + os.sep) for root, whole in scanned.items()
    )


def not_compared(
    items: Iterable[Mapping[str, Any]],
    *,
    artists: Iterable[str] = (),
    not_found: Iterable[str] = (),
    not_reached: Iterable[str] = (),
    folders: Iterable[str] = (),
    asked: Sequence[Any] = (),
    fields: Collection[str] | None = None,
) -> list[dict[str, Any]]:
    """What a comparison, or the read-back of an update, has no answer about.

    ``artists``: the files whose Plex artist was not read; ``not_found`` and ``not_reached``: files
    of the compared folders that were gone at the last scan, or that it could not reach
    (``folders_left_out``); ``folders``: compared folders that no scan read whole; ``asked``: every
    file to read back; ``fields``: the only fields that count."""

    groups: dict[tuple[str, str], dict[str, None]] = {key: {} for key in MESSAGES}
    read: set[str] = set()
    for item in items:
        path = str(item.get("source_path", ""))
        if asked:
            read.add(normalize_path(path))
        for check, reason in (item.get("not_compared") or {}).items():
            if check != ARTWORK or fields is None or ARTWORK in fields:
                groups.setdefault((check, reason), {})[path] = None
    groups[ARTIST, "no_answer"].update(dict.fromkeys(artists))
    groups[TAGS, "not_found"].update(dict.fromkeys(not_found))
    groups[TAGS, "not_reached"].update(dict.fromkeys(not_reached))
    groups[FOLDER, "not_scanned"].update(dict.fromkeys(folders))
    groups[TRACK, "not_read_back"].update(
        dict.fromkeys(str(path) for path in asked if normalize_path(path) not in read)
    )
    return [
        {
            "check": check,
            "reason": reason,
            "count": len(paths),
            "paths": list(paths),
            "message": MESSAGES.get((check, reason), ""),
        }
        for (check, reason), paths in groups.items()
        if paths
    ]


def not_read_back_note(gaps: Iterable[Mapping[str, Any]]) -> str:
    """How many tracks an update could not read back, to end its Activity row with ("": none)."""

    paths = {path for gap in gaps for path in gap["paths"]}
    if not paths:
        return ""
    return f" {plural(len(paths), 'track')} could not be read back from Plex in full."


def accepted_note(
    *,
    updates: int = 0,
    covers: int = 0,
    artists: int = 0,
    merges: int = 0,
    scans: int = 0,
    library_scans: int = 0,
    still: int = 0,
) -> str:
    """A finished update for its Activity row, in plain words (0.9.10): "Plex accepted 12 changes
    and 5 covers. It scanned 1 folder. 3 tracks still differ or are missing."."""

    sent = [f"{updates:,} {'change' if updates == 1 else 'changes'}"]
    if covers:
        sent.append(plural(covers, "cover"))
    if merges:
        sent.append(plural(merges, "merged album"))
    if artists:
        sent.append(plural(artists, "artist refresh", "artist refreshes"))
    said = "Plex accepted " + " and ".join(filter(None, (", ".join(sent[:-1]), sent[-1]))) + "."
    if library_scans:
        said += " It scanned the whole library."
    elif scans:
        said += f" It scanned {plural(scans, 'folder')}."
    if still:
        said += (
            f" {plural(still, 'track')} still {'differs or is' if still == 1 else 'differ or are'}"
            " missing."
        )
    return said


def received_note(
    *,
    scans: int = 0,
    updates: int = 0,
    refreshes: int = 0,
    merges: int = 0,
    failed: int = 0,
    broken_off: bool = False,
) -> str:
    """What Plex already has of an update that ended early, to end its Activity row with.

    ``failed``: the requests without a good answer. Plex may still have carried them out.
    ``broken_off``: an unexpected error ended the update, so requests that were under way are not
    counted, and Plex may have more than the counts say."""

    counts = (
        (scans, "scan", None),
        (updates, "direct metadata update", None),
        (refreshes, "artwork refresh", "artwork refreshes"),
        (merges, "duplicate album container merge", None),
    )
    accepted = ", ".join(plural(count, one, many) for count, one, many in counts if count)
    note = f" Before that Plex accepted {accepted}." if accepted else ""
    more = f" Plex may have received {'more' if note else 'some'} of the changes."
    return (
        note
        + failed_note(failed)
        + (more if broken_off else "")
        + (" Compare again to see what is left." if failed or note or broken_off else "")
    )


def albums_note(albums: Mapping[str, Any]) -> str:
    """What became of the albums that an update took apart, for its Activity row ("": none)."""

    together = sum(bool(split["together"]) for split in albums["album_splits"])
    pieces = [split for split in albums["album_splits"] if not split["together"]]
    dated = sum(bool(split["needs_one_date"]) for split in pieces)
    alone = sum(bool(song["needs_one_date"]) for song in albums["songs_apart"])
    said = ""
    if together:
        one = together == 1
        said += (
            f" Plex split {plural(together, 'album')} when {'its' if one else 'their'} artist or "
            f"title changed; BeatNeat put {'it' if one else 'them'} back together."
        )
    if other := len(pieces) - dated:
        said += (
            f" Plex split {plural(other, 'album')}. Compare again to put "
            f"{'it' if other == 1 else 'them'} together."
        )
    if dated:
        one = dated == 1
        said += (
            f" Plex split {plural(dated, 'album')}. BeatNeat doesn't merge "
            f"{'it' if one else 'them'}, because the dates of {'its' if one else 'their'} songs "
            f"differ or are missing. Give {'them' if one else 'the songs of each album'} one date, "
            "then compare again."
        )
    if songs := len(albums["songs_apart"]) - alone:
        said += (
            f" Plex keeps {plural(songs, 'song')} in an album of "
            f"{'its' if songs == 1 else 'their'} own. Compare again to put "
            f"{'it with its album' if songs == 1 else 'them together'}."
        )
    if alone:
        one = alone == 1
        said += (
            f" Plex keeps {plural(alone, 'song')} in an album of {'its' if one else 'their'} own. "
            f"BeatNeat doesn't put {'it with its' if one else 'them with their'} album, because "
            f"the dates differ or are missing. Give {'them' if one else 'the songs of each album'} "
            "one date, then compare again."
        )
    return said


def failed_note(failed: int) -> str:
    """How many requests of an update got no good answer, for its Activity row ("": none)."""

    return f" {plural(failed, 'request')} to Plex failed." if failed else ""


__all__ = [
    "ARTIST",
    "ARTWORK",
    "FOLDER",
    "MESSAGES",
    "TAGS",
    "TRACK",
    "accepted_note",
    "albums_note",
    "failed_note",
    "folder_gaps",
    "folders_left_out",
    "item_not_compared",
    "not_compared",
    "not_read_back_note",
    "received_note",
    "tags_unknown",
    "tags_unread",
    "without_artist_answer",
]
