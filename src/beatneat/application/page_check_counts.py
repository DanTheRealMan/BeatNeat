"""What a tool's page saves of a check, for a check that runs without the page (0.9.9).

The deep check-up reads the same files and the same Plex library as the pages of the tools, and
its result takes the place of theirs in Tools. So it has to count as they do: ``found`` is what
the tool can put right, ``unread`` is what got no answer and ``unsolved`` is what is not right and
can't be put right there. Any of the last two takes the all-clear away.

The pages (``ui/whole_check_tool.py`` and its neighbors) count from the rows they build, and those
need Qt, which a server does not load. The rules are written here once more, on the services'
results. ``tests/ui/test_v099_honest_checkup.py`` runs both on the same libraries and compares them.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Final

from beatneat.application.folder_art import UNREAD_FINDINGS
from beatneat.db.ui_state_repository import ToolAuditRecord


@dataclass(frozen=True, slots=True)
class PageCounts:
    """The numbers of one check and its English headline, as the page saves them."""

    found: int
    headline: str
    unread: int = 0
    unsolved: int = 0
    # What the unsolved ones are in the summary, and numbers that a tool names beside these three.
    unsolved_words: str = ""
    apart: Mapping[str, int] = field(default_factory=dict)

    @property
    def summary(self) -> str:
        """The headline, and what the check leaves open. "Nothing to repair" stands only where
        nothing is left open."""

        left_open = self.unread or self.unsolved
        return " · ".join(
            part
            for part in (
                self.headline if self.found or not left_open else "",
                self.unsolved_words
                or (f"{self.unsolved:,} can't be put right here" if self.unsolved else ""),
                f"{self.unread:,} not checked" if self.unread else "",
            )
            if part
        )

    def record(self, at: datetime) -> ToolAuditRecord:
        return ToolAuditRecord(
            at, self.found, self.summary, unread=self.unread, unsolved=self.unsolved
        )

    def plus(self, more: PageCounts) -> PageCounts:
        """The numbers of two parts of one check."""

        return replace(
            more,
            found=self.found + more.found,
            unread=self.unread + more.unread,
            unsolved=self.unsolved + more.unsolved,
        )


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _entries(value: object) -> list[Mapping[str, Any]]:
    items = value if isinstance(value, (list, tuple)) else ()
    return [item for item in items if isinstance(item, Mapping)]


def _codes(value: object) -> set[str]:
    return {str(entry.get("code")) for entry in _entries(value)}


def _things(count: int, noun: str) -> str:
    return f"{count:,} {noun}" if count == 1 else f"{count:,} {noun}s"


def left_out_count(document: object) -> int:
    """How many files the last scan left out of a check's scope and that it can't answer for."""

    return _count(_mapping(document).get("count"))


# The files BeatNeat wrote ------------------------------------------------------------------------
# What somebody changed and a scan has seen since (``changed_since_write``) is no open question.


def _release_ids(summary: Mapping[str, Any]) -> tuple[int, int, int]:
    by_status = _mapping(summary.get("by_status"))
    return (
        _count(by_status.get("set_release")) + _count(by_status.get("remove_stale")),
        _count(by_status.get("changed_since_scan")) + _count(by_status.get("unreadable")),
        _count(by_status.get("unverified")),
    )


def _credits(summary: Mapping[str, Any]) -> tuple[int, int, int]:
    by_status = _mapping(summary.get("by_status"))
    unread = ("changed_since_scan", "unreadable", "unverifiable")
    return (
        _count(by_status.get("lost")),
        sum(_count(by_status.get(status)) for status in unread),
        _count(summary.get("beyond_repair")),
    )


def _comment_frames(summary: Mapping[str, Any]) -> tuple[int, int, int]:
    by_status, by_reason = _mapping(summary.get("by_status")), _mapping(summary.get("by_reason"))
    # A comment of the person's own is no copy, so nothing about it is unproven.
    own = _count(by_reason.get("different_comment")) + _count(by_reason.get("not_a_copied_comment"))
    unread = ("changed_since_scan", "unreadable", "unproven")
    return (
        _count(summary.get("repairable")),
        max(0, sum(_count(by_status.get(status)) for status in unread) - own),
        # The setting that puts the old comment back is off.
        _count(_mapping(summary.get("not_repaired")).get("trailer_comment_emptied")),
    )


_WRITTEN_FILES: Final[Mapping[str, Callable[[Mapping[str, Any]], tuple[int, int, int]]]] = {
    "release_ids": _release_ids,
    "credits": _credits,
    "comment_frames": _comment_frames,
}
WRITTEN_FILES_TOOLS: Final = tuple(_WRITTEN_FILES)


def written_files_counts(key: str, result: Mapping[str, Any]) -> PageCounts:
    """One call of a ``whole`` audit of the files BeatNeat wrote (Release IDs, Credits, Copied
    comments). A call that goes on after a stop has its own files only."""

    found, unread, unsolved = _WRITTEN_FILES[key](_mapping(result.get("summary")))
    offset = _count(result.get("offset"))
    left_out = left_out_count(result.get("left_out"))
    total = _count(result.get("written_files_total"))
    if not offset:
        unread += left_out
    if not result.get("cancelled"):
        # A check that ended without a stop has read every file; one it did not get to is open.
        unread += max(0, total - offset - _count(result.get("scanned")))
    return PageCounts(
        found, written_files_headline(found, total + left_out), unread=unread, unsolved=unsolved
    )


def written_files_headline(found: int, files: int) -> str:
    if found:
        return f"{_things(found, 'file')} to repair"
    return "Nothing to repair" if files else "No file to check"


# The rest of the Library's files -----------------------------------------------------------------


def content_mismatch_counts(result: Mapping[str, Any]) -> PageCounts:
    """Files named as another format."""

    counts = _mapping(result.get("counts"))
    left_out = left_out_count(counts.get("left_out"))
    checked = _count(counts.get("checked"))
    files = left_out + (_count(counts.get("files")) or checked)
    found = _count(counts.get("to_rename"))
    named = _count(counts.get("mismatched")) + _count(counts.get("mka_names"))
    unread = (
        left_out
        + _count(counts.get("unreadable"))
        + _count(_mapping(counts.get("mka_left_out")).get("tracks_unreadable"))
        + _count(counts.get("unrecognized"))
    )
    headline = (
        f"{_things(found, 'file')} to rename"
        if found
        else "No file to rename"
        if files
        else "No file to check"
    )
    return PageCounts(found, headline, unread=unread, unsolved=max(0, named - found))


def folder_art_counts(answers: Mapping[str, int], *, unread: int = 0) -> PageCounts:
    """Folder artwork. ``answers`` counts the folders by ``folder_art.folder_finding``, and those
    whose covers were compared by ``folder_covers.FolderCovers``. ``unread``: folders without
    either, such as a library folder that is away."""

    def count(*names: str) -> int:
        return sum(answers.get(name, 0) for name in names)

    found = count("shared", "to_look_at")
    looked_at = count("shared", "to_look_at", "right", "nothing", "not_repairable")
    return PageCounts(
        found,
        f"{_things(found, 'folder')} to look at"
        if looked_at
        else "No folder here has an image file",
        unread=unread + count("unread", *UNREAD_FINDINGS),
        unsolved=count("not_repairable"),
    )


# The files that a check of the artists' names did not compare.
_NAMES_LEFT_OUT: Final = (
    "files_unread",
    "out_of_reach_count",
    "manual_lane_rows_excluded",
    "files_with_several_artists",
)


def _artist_answer(item: Mapping[str, Any]) -> str:
    """The page's groups of an artist: to put right, kept apart for a reason, or a spelling that
    has to stay (``ui/artist_names_tool._group``, with its boxes as they are at first)."""

    status, classes = item.get("status"), set(item.get("classes") or ())
    if status == "needs_decision":
        return "found"
    if status == "keep_separate":
        return "apart"
    listed_twice = any(
        entry.get("role") == "duplicate" for entry in _entries(item.get("plex_artists"))
    )
    if "review" in classes or (
        item.get("canonical") and (classes & {"auto", "featured"} or listed_twice)
    ):
        return "found"
    return "apart" if "keep_separate" in classes else "stays"


def artist_names_counts(
    items: Iterable[Mapping[str, Any]], sources: Mapping[str, Any]
) -> PageCounts:
    """Artist names. ``items``: every artist of the check; ``sources``: what it compared."""

    answers = Counter(_artist_answer(item) for item in items)
    found = answers["found"]
    unread = int(_mapping(sources.get("plex")).get("status") == "error") + sum(
        _count(sources.get(name)) for name in _NAMES_LEFT_OUT
    )
    files = _count(sources.get("library_rows")) - _count(sources.get("files_with_several_artists"))
    if found:
        verb = "artist is" if found == 1 else "artists are"
        headline = f"{found:,} {verb} spelled more than one way"
    elif files <= 0:
        headline = "No file was checked"
    elif answers["apart"]:
        headline = f"No spelling to change in the {_things(files, 'file')} checked"
    else:
        headline = "Every artist has one spelling"
    return PageCounts(found, headline, unread=unread, unsolved=answers["stays"])


def backup_compare_counts(result: Mapping[str, Any]) -> PageCounts:
    """What is missing, and beside it what the comparison leaves open. The songs that BeatNeat
    removed count apart: with one of them the result is not "all clear"."""

    by_class = _mapping(result.get("by_class"))
    found, removed = _count(by_class.get("unexpected")), _count(result.get("removed_in_app"))
    gone = _count(by_class.get("before_first_scan"))
    unread = _count(by_class.get("not_compared"))
    if not (result.get("clear") or found or removed or gone or unread):
        unread = 1  # a whole folder has no backup copy, or probably the wrong one
    return PageCounts(
        found,
        "Files that are missing or changed, compared with their backup copies"
        if found
        else "Nothing is missing from the Library",
        unread,
        removed + gone,
        unsolved_words=" · ".join(
            f"{count:,} {what}"
            for count, what in (
                (removed, "removed in BeatNeat"),
                (gone, "gone before their first scan"),
            )
            if count
        ),
        apart={"removed_in_app": removed},
    )


# Plex --------------------------------------------------------------------------------------------

# With one of these the tracks of an item could not all be compared: nobody knows what it needs.
_UNKNOWN_TRACKS: Final = frozenset(
    {"no_inventory_tracks", "unknown_tracks_present", "membership_unreadable"}
)


def plex_artist_counts(
    items: Iterable[Mapping[str, Any]], *, sorted_wrong: int, partly: int, total: int
) -> PageCounts:
    """Plex artist items. ``items`` are those of every class but "ok"; of the others,
    ``sorted_wrong`` can be repaired and ``partly`` more have tracks that could not be compared.
    ``total`` is every item Plex has."""

    found, unread, unsolved = sorted_wrong, partly, 0
    merged: set[str] = set()
    for item in items:
        merge = _mapping(item.get("merge"))
        if item.get("class") == "duplicate_items" and merge:
            # Several items of one artist are one result.
            if (identity := str(merge.get("identity_id"))) in merged:
                continue
            merged.add(identity)
            right = bool(merge.get("mergeable"))
            codes = _codes(merge.get("blockers")) | _codes(merge.get("refused"))
        else:
            right = bool(item.get("repairable"))
            codes = _codes(_mapping(item.get("plan")).get("blockers"))
            if item.get("class") == "empty":
                codes = set()
            elif item.get("class") == "unknown_tracks":
                codes |= _UNKNOWN_TRACKS
        if right:
            found += 1
        elif codes & _UNKNOWN_TRACKS:
            unread += 1
        else:
            unsolved += 1
    headline = (
        f"{_things(found, 'artist')} to repair or merge"
        if found
        else "Every artist item agrees with its tags"
        if total
        else "Plex has no artist to check"
    )
    return PageCounts(found, headline, unread=unread, unsolved=unsolved)


def _merges(item: Mapping[str, Any]) -> bool:
    """Whether a merge has something to do with the copies of an album."""

    parts = item.get("same_folder_parts")
    if isinstance(parts, Mapping):
        return bool(_entries(parts.get("merged")))
    return any(copy.get("role") == "primary" for copy in _entries(item.get("containers")))


def album_duplicate_counts(
    items: Iterable[Mapping[str, Any]], *, albums: int, without_artist: int
) -> PageCounts:
    """Duplicate albums, with the copies of each compared (``details``)."""

    found, unread, unsolved = 0, without_artist, 0
    for item in items:
        codes = {str(code) for code in item.get("keep_separate_reasons") or ()}
        if item.get("status") == "consolidate" and _merges(item):
            found += 1
        elif "container_unreadable" in codes:
            unread += 1
        elif "too_many_containers" in codes:
            unsolved += 1
    headline = (
        f"{_things(found, 'album')} to put right"
        if found
        else "No duplicate album"
        if albums
        else "Plex has no album to check"
    )
    return PageCounts(found, headline, unread=unread, unsolved=unsolved)


__all__ = [
    "WRITTEN_FILES_TOOLS",
    "PageCounts",
    "album_duplicate_counts",
    "artist_names_counts",
    "backup_compare_counts",
    "content_mismatch_counts",
    "folder_art_counts",
    "left_out_count",
    "plex_artist_counts",
    "written_files_counts",
    "written_files_headline",
]
