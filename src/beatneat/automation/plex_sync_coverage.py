"""What a Plex comparison could not compare (0.9.9).

"Plex already matches" is true only of what was really compared. A comparison therefore names
what went without an answer, each with its reason: a file that the last scan could not read, had
not read yet or did not find, a cover that the file or Plex did not give, a Plex artist that Plex
said nothing about, a saved folder that no scan read whole by the current rules, and after an
update a track that was not read back.

A compared item carries its own (``not_compared``: ``{check: reason}``), so a later read of the
same track replaces it. ``not_compared`` sums them up for a result: one entry for each check and
reason, with the files (or folders) and what to do.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any, Final

from beatneat.application.home_overview import plural
from beatneat.db.inventory_scope import normalize_path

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


def tags_unread(status: object) -> str:
    """Why the library does not know a file's tags as they are ("": it does)."""

    return _FILE_STATES.get(str(status), "")


def tags_unknown(status: object) -> bool:
    """Whether the library's empty tags say nothing of the file: they were never read."""

    return tags_unread(status) in {"unreadable", "not_scanned"}


def item_not_compared(status: object, item: Mapping[str, Any], *, covers: bool) -> dict[str, str]:
    """``{check: reason}`` of one compared track, whose file has ``status`` in the library.

    ``covers``: this comparison looks at the pictures too."""

    found = {TAGS: reason} if (reason := tags_unread(status)) else {}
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


def not_compared(
    items: Iterable[Mapping[str, Any]],
    *,
    artists: Iterable[str] = (),
    not_found: Iterable[str] = (),
    folders: Iterable[str] = (),
    asked: Sequence[Any] = (),
    fields: Collection[str] | None = None,
) -> list[dict[str, Any]]:
    """What a comparison, or the read-back of an update, has no answer about.

    ``artists``: the files whose Plex artist was not read; ``not_found``: files of the compared
    folders that were gone at the last scan; ``folders``: compared folders that no scan read
    whole; ``asked``: every file to read back; ``fields``: the only fields that count."""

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
    "failed_note",
    "item_not_compared",
    "not_compared",
    "not_read_back_note",
    "received_note",
    "tags_unknown",
    "tags_unread",
    "without_artist_answer",
]
