"""Tools > Plex > Duplicate albums: the adapter of its page.

Plex keeps one album per folder, so an album in several folders, or with tags that disagree,
shows more than once under one artist. A compilation whose tracks Plex files under their own
artists shows once per artist (a Various Artists split).

* **Check** reads the album catalog and compares the copies of every album listed more than once
  (``plex.album_duplicates.audit``), a page of groups at a time, so Pause keeps what was found.
  With the check box it also reads every Plex track for splits
  (``plex.various_artists_splits.audit``).
* The chosen chip says what **Apply** does: merge the ticked albums
  (``plex.album_duplicates.consolidate.*``), or file the ticked folders under Various Artists
  (``plex.various_artists_splits.repair.*``). Neither has an Undo; the confirmation says so,
  and no row starts ticked.
* After Apply only the albums and folders it was about are read again (``recheck``). A row that
  comes back is never ticked and says why (``LookAgain``).

Only Plex changes. ``ui/plex_details.py`` writes the full account that the detail pane folds.
"""

from __future__ import annotations

import ntpath
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from itertools import combinations
from pathlib import Path
from typing import Any, ClassVar, Final

from beatneat.application.plex_album_duplicates import parse_group_id
from beatneat.application.plex_check import is_generic
from beatneat.domain.plex_album_duplicates import artist_identity_key
from beatneat.messages import Message
from beatneat.ui import messages_tools_plex as notes
from beatneat.ui import review_messages as words
from beatneat.ui.absent_names import absent_row, instead, why_absent
from beatneat.ui.audit_controls import AuditInterrupted
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.plex_details import (
    ALBUM_OUTCOME_LABELS,
    LookAgain,
    album_group_details_text,
    artist_library,
    artist_names,
    artist_scope,
    forget_plex_lists,
    plan_as_shown,
    unchanged,
    undo_note,
)
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import entries, mapping, plural, short_id, status_note
from beatneat.ui.tool_left_open import SETTING, UNREADABLE
from beatneat.ui.tool_model import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolAction,
    ToolFilter,
    ToolOption,
    ToolRow,
    Why,
)
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

# The column that says why an album is listed, and why it came back after a change.
_WHY: Final = 3
_MERGE: Final = "merge"
_SEPARATE: Final = "separate"
_SPLITS: Final = "splits"
# 0.9.10: everything a check of typed names answers, and the artists of it that are right or that
# Plex doesn't have.
_NAMED_CHIP: Final = "named"
_RIGHT: Final = "right"
_ABSENT: Final = "absent"
_CHIPS: Final[tuple[tuple[str, Message], ...]] = (
    (_NAMED_CHIP, words.TOOL_ANSWERS_ALL),
    (_MERGE, words.ALBUM_DUPLICATES_MERGE),
    (_SEPARATE, words.ALBUM_DUPLICATES_SEPARATE),
    (_SPLITS, words.ALBUM_DUPLICATES_SPLITS),
)
_CAUSES: Final[dict[str, Message]] = {
    "album_artist_tag_differs": words.ALBUM_DUPLICATES_CAUSE_ARTIST,
    "title_spelling_differs": words.ALBUM_DUPLICATES_CAUSE_TITLE,
    "disc_suffix_differs": words.ALBUM_DUPLICATES_CAUSE_DISC,
    "edition_differs": words.ALBUM_DUPLICATES_CAUSE_EDITION,
    "year_differs": words.ALBUM_DUPLICATES_CAUSE_YEAR,
    "year_missing": words.ALBUM_DUPLICATES_CAUSE_NO_YEAR,
    "same_agent_match_folders_only": words.ALBUM_DUPLICATES_CAUSE_FOLDERS,
    "folders_only_no_agent_match": words.ALBUM_DUPLICATES_CAUSE_FOLDERS,
}
_REASONS: Final[dict[str, Message]] = {
    "placeholder_title": words.ALBUM_DUPLICATES_KEEP_TITLE,
    "different_agent_releases": words.ALBUM_DUPLICATES_KEEP_RELEASE,
    "album_artist_conflict": words.ALBUM_DUPLICATES_KEEP_ARTIST,
    "edition_conflict": words.ALBUM_DUPLICATES_KEEP_EDITION,
    "release_group_conflict": words.ALBUM_DUPLICATES_KEEP_ALBUM,
    "year_conflict_unproven": words.ALBUM_DUPLICATES_KEEP_YEAR,
    "various_artists_unproven": words.ALBUM_DUPLICATES_KEEP_VARIOUS,
    "too_many_containers": words.ALBUM_DUPLICATES_KEEP_MANY,
    "container_unreadable": words.ALBUM_DUPLICATES_KEEP_UNREAD,
    "not_a_duplicate_group": words.ALBUM_DUPLICATES_KEEP_GONE,
}
_FIELDS: Final[dict[str, Message]] = {
    "album_artist": words.ALBUM_DUPLICATES_FIELD_ARTIST,
    "album": words.ALBUM_DUPLICATES_FIELD_ALBUM,
    "year": words.ALBUM_DUPLICATES_FIELD_YEAR,
}
# The copies are compared a page of groups at a time; a stop takes effect between two pages.
ALBUM_PAGE: Final = 100
SPLIT_PAGE: Final = 5_000
# A Continue compares this many groups at a time with the ones it has, by their IDs only.
LIST_PAGE: Final = 500
# The operation takes at most this many artist names.
MAX_ARTISTS: Final = 100
# The detail pane names at most this many folders, values and artists.
_NAMED: Final = 5
# Why the check has no answer: albums without an artist, and tracks whose files the look for splits
# could not compare.
_NO_ARTIST: Final = "no_artist"
_TRACKS: Final = "tracks"


def _copies(item: Mapping[str, Any]) -> tuple[str, frozenset[str]]:
    return str(item.get("group_id")), frozenset(
        str(copy.get("rating_key")) for copy in entries(item.get("containers"))
    )


def _kind(row: ToolRow) -> str:
    return str(mapping(row.payload).get("kind") or "")


def _in_chip(row: ToolRow, value: str) -> bool:
    return _kind(row) == value


def _named(row: ToolRow, text: str) -> bool:
    needle = " ".join(text.split()).casefold()
    return not needle or any(needle in cell.casefold() for cell in row.cells[:2])


def _count(value: object) -> int:
    return int(value) if isinstance(value, int) else 0


def _tracks(value: object) -> str:
    return words.TOOL_PLEXPLAN_TRACKS(n=_count(value))


def _reason(codes: Sequence[str]) -> str:
    """The first reason the page has words for."""

    known = next((_REASONS[code] for code in codes if code in _REASONS), None)
    return (known or words.ALBUM_DUPLICATES_KEEP_OTHER)()


def _match(copy: Mapping[str, Any]) -> str:
    matched = copy.get("agent_matched")
    return (words.ALBUM_DUPLICATES_MATCHED if matched else words.ALBUM_DUPLICATES_LOCAL)()


def _folder_of(path: object) -> str:
    """The folder of a Windows path, and of any other computer's."""

    return ntpath.dirname(str(path)).casefold()


def _merges(item: Mapping[str, Any]) -> list[tuple[str, list[str]]]:
    """What a merge would do with the copies: the one that stays and the ones that join it.

    An album is one merge. When several of its copies share a folder and others don't, each
    folder is its own, and the other copies stay (``same_folder_parts``)."""

    parts = item.get("same_folder_parts")
    if isinstance(parts, Mapping):
        return [
            (
                str(part.get("primary_rating_key")),
                [str(key) for key in part.get("duplicate_rating_keys") or []],
            )
            for part in entries(parts.get("merged"))
        ]
    if item.get("status") != "consolidate":
        return []
    keys: dict[str, list[str]] = {"primary": [], "duplicate": []}
    for copy in entries(item.get("containers")):
        keys.setdefault(str(copy.get("role")), []).append(str(copy.get("rating_key")))
    return [(stays, keys["duplicate"]) for stays in keys["primary"][:1]]


# A copy as it is shown: how many tracks it has, and their folders.
_Copy = tuple[int, frozenset[str], tuple[Mapping[str, Any], ...]]
# What the person saw, or what the plan holds now: each merge, every copy in it, and the copies
# that stay.
_Shown = tuple[frozenset[tuple[str, frozenset[str]]], dict[str, _Copy], frozenset[str]]


def _folders(copy: Mapping[str, Any]) -> frozenset[str]:
    return frozenset(str(folder) for folder in copy.get("folders") or [])


def _copy(copy: Mapping[str, Any]) -> _Copy:
    return _count(copy.get("track_count")), _folders(copy), tuple(entries(copy.get("songs")))


def _shown(item: Mapping[str, Any]) -> _Shown:
    copies = {str(copy.get("rating_key")): _copy(copy) for copy in entries(item.get("containers"))}
    merges = _merges(item)
    taken = {key for stays, joins in merges for key in (stays, *joins)}
    return (
        frozenset((stays, frozenset(joins)) for stays, joins in merges),
        {key: copies[key] for key in taken if key in copies},
        frozenset(copies) - taken,
    )


def _planned(groups: Sequence[Mapping[str, Any]]) -> dict[str, _Shown]:
    """The plan of each album, one entry of the service for each of its folders."""

    found: dict[str, tuple[set[tuple[str, frozenset[str]]], dict[str, _Copy], set[str]]] = {}
    for group in groups:
        merges, taken, others = found.setdefault(str(group.get("group_id")), (set(), {}, set()))
        copies = [mapping(group.get("primary")), *entries(group.get("duplicates"))]
        keys = [str(copy.get("rating_key")) for copy in copies]
        merges.add((keys[0], frozenset(keys[1:])))
        taken.update(zip(keys, map(_copy, copies), strict=True))
        others.update(str(key) for key in mapping(group.get("part")).get("other_containers") or [])
    return {
        key: (frozenset(merges), taken, frozenset(others - set(taken)))
        for key, (merges, taken, others) in found.items()
    }


def _across(group: Mapping[str, Any]) -> bool:
    """Whether a merge joins copies that share no folder, so the same tracks can be in it twice.
    The discs of one album each have their own folder and hold other tracks."""

    copies = [_folders(mapping(group.get("primary"))), *map(_folders, _joining(group))]
    return group.get("cause") != "disc_suffix_differs" and any(
        one and other and not one & other for one, other in combinations(copies, 2)
    )


def _year(copy: Mapping[str, Any]) -> str:
    return str(copy.get("year") or "") or words.ALBUM_DUPLICATES_NO_YEAR()


def _right_row(about: Mapping[str, Any]) -> ToolRow:
    """A typed artist whose albums Plex lists once each."""

    title, albums = str(about.get("title") or about.get("name") or ""), _count(about.get("albums"))
    return ToolRow(
        key=f"artist:{str(about.get('name')).casefold()}",
        cells=(
            words.ALBUM_DUPLICATES_N_ALBUMS(n=albums),
            title,
            "",
            words.ALBUM_DUPLICATES_ONCE(),
            "",
        ),
        why="",
        selectable=False,
        payload={"kind": _RIGHT, "albums": albums},
        answer="right",
    )


def _absent_row(about: Mapping[str, Any], names: Sequence[str]) -> ToolRow:
    cells = (
        words.ALBUM_DUPLICATES_N_ALBUMS(n=0),
        str(about.get("name") or ""),
        "",
        words.PLEX_ARTISTS_ABSENT_SHORT(),
        instead(about),
    )
    return absent_row(about, names, cells, kind=_ABSENT)


def _short_list(values: Sequence[str]) -> str:
    named = list(values[:_NAMED])
    if (more := len(values) - len(named)) > 0:
        named.append(words.ALBUM_DUPLICATES_MORE(n=more))
    return ", ".join(named)


@dataclass
class _Read:
    """What a check read, beside its rows."""

    albums: int = 0
    total: int = 0
    # What it could not look at, by reason.
    unread: dict[str, int] = field(default_factory=dict)
    # How many artists the person named.
    names: int = 0
    # None: it did not look for splits.
    split_tracks: int | None = None
    # The folders with undecided tags that are not listed, because there are too many.
    undecided: int = 0


def _artist_keys(
    service: Any, values: Mapping[str, Any], cancelled: Callable[[], bool]
) -> dict[str, str]:
    """Resolve all tokens together when even one was picked. Never widen a missing ID."""
    chosen = artist_scope(service, values)
    if not chosen:
        return {}
    current, source = service._artist_names().plex_artists(cancelled)
    if cancelled():
        raise AuditInterrupted
    if source.get("status") != "read" or artist_library(service._settings()) != chosen[0].library:
        raise ValueError(words.PICK_AGAIN())
    names = {item.rating_key: item.title for item in current}
    by_name: dict[str, list[str]] = {}
    for key, name in names.items():
        by_name.setdefault(artist_identity_key(name), []).append(key)
    selected = {choice.position: choice.key for choice in chosen}
    wanted: dict[str, str] = {}
    for i, part in enumerate(str(values["artists"]).split(";")):
        text = part.strip()
        if not text:
            continue
        if i in selected:
            key = selected[i]
            if names.get(key) != text:
                raise ValueError(words.PICK_AGAIN())
        else:
            matches = by_name.get(artist_identity_key(text), [])
            if len(matches) != 1:
                raise ValueError(words.PICK_AGAIN())
            key = matches[0]
        wanted[key] = names[key]
    if not wanted or len(wanted) > MAX_ARTISTS:
        raise ValueError(words.PICK_AGAIN())
    return wanted


class AlbumDuplicatesTool:
    """The same album listed more than once under one Plex artist, merged into one."""

    key = "album_duplicates"
    name = "Duplicate albums"
    page_style = "scope"
    touches = ("plex", "no_undo")
    # A Plex merge has no automatic Undo.
    has_undo = False
    apply_kind = "change"
    apply_style = "write"
    apply_progress = words.ALBUM_DUPLICATES_RUNNING.text
    subtitle = words.ALBUM_DUPLICATES_SUBTITLE.text
    description = words.ALBUM_DUPLICATES_START.text
    start_text = words.ALBUM_DUPLICATES_START.text
    help_topic = "plex"
    columns = (
        words.ALBUM_DUPLICATES_COL_ALBUM.text,
        words.ALBUM_DUPLICATES_COL_ARTIST.text,
        words.ALBUM_DUPLICATES_COL_TIMES.text,
        words.ALBUM_DUPLICATES_COL_WHY.text,
        words.ALBUM_DUPLICATES_COL_PROPOSAL.text,
    )
    column_widths = (140, 120, 80, 160, 200)
    change_column = words.ALBUM_DUPLICATES_COL_PROPOSAL.text
    right_column = words.ALBUM_DUPLICATES_COL_WHY.text
    item_heading = words.ALBUM_DUPLICATES_COL_ALBUM.text
    why_column = ""  # the detail pane says why
    reason_words: ClassVar[Mapping[str, Message]] = {
        _NO_ARTIST: words.ALBUM_DUPLICATES_NO_ARTIST,
        _TRACKS: words.ALBUM_DUPLICATES_UNCOMPARED,
    }
    noun = "album"
    cancellable = True
    resumable = True
    # A Continue returns the whole list: it starts over when Plex lists other albums by then.
    continue_replaces = True
    preview_cancellable = True
    preview_progress = True
    has_full_tool = False
    takes_query = True
    rows_are_files = False
    filters = (
        ToolFilter(
            # Library opens this page with the selected artist in this field.
            "artists",
            words.ALBUM_DUPLICATES_ARTISTS.text,
            placeholder=words.ALBUM_DUPLICATES_ARTISTS_HINT.text,
            tooltip=words.ALBUM_DUPLICATES_ARTISTS_TIP.text,
        ),
        ToolFilter(
            "show",
            words.ALBUM_DUPLICATES_SHOW.text,
            kind="chips",
            choices=tuple((label.text, value) for value, label in _CHIPS),
            notes=("", "", "", words.ALBUM_DUPLICATES_SPLITS_NOTE.text),
            named=_NAMED_CHIP,
            match=_in_chip,
        ),
        ToolFilter(
            "find",
            words.ALBUM_DUPLICATES_FIND.text,
            placeholder=words.ALBUM_DUPLICATES_FIND.text,
            live=True,
            match=_named,
        ),
    )
    options = (
        ToolOption(
            _SPLITS,
            words.ALBUM_DUPLICATES_SPLITS_TOO.text,
            words.ALBUM_DUPLICATES_SPLITS_TIP.text,
        ),
    )
    actions = (
        ToolAction(
            "journal",
            words.ALBUM_DUPLICATES_JOURNAL.text,
            words.ALBUM_DUPLICATES_JOURNAL_TIP.text,
            progress_text=words.ALBUM_DUPLICATES_JOURNAL_READING.text,
            reads_only=True,
        ),
    )

    def __init__(self) -> None:
        # What a stopped check had compared, for its Continue.
        self._stopped: tuple[tuple[ToolRow, ...], _Read] = ((), _Read())
        # What the last check read: its heading depends on it.
        self._read = _Read()
        # The compilation folders of the last plan: their rows, and the files Plex listed there.
        # They are read again alone.
        self._folder_rows: dict[str, ToolRow] = {}
        self._files: dict[str, list[str]] = {}
        # The albums that were merged within their folders: other folders hold copies too.
        self._by_folder: set[str] = set()
        self._again = LookAgain()

    # Scope and check ---------------------------------------------------------------------------

    def scope_text(self, query: Mapping[str, Any]) -> str:
        named = artist_names(mapping(query).get("artists"))
        return "; ".join(named or ()) or words.ALBUM_DUPLICATES_LIBRARY()

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        offset: int = 0,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        values = mapping(query)
        named = artist_names(values.get("artists"))
        if named is not None and len(named) > MAX_ARTISTS:
            raise ValueError(words.ALBUM_DUPLICATES_TOO_MANY(n=MAX_ARTISTS))
        with_splits = bool(values.get(_SPLITS)) and named is None
        refresh = bool(values.get("refresh", True)) and offset == 0
        self._again.new_check()
        self._by_folder.clear()
        # The albums and the groups are known once the catalog is read.
        known, read = self._stopped if offset else ((), _Read())
        rows: list[ToolRow] = list(known)

        def report(done: int, count: int | None, _phase: str) -> None:
            # Only the catalog reports here, before a page is compared.
            if is_cancelled():
                raise AuditInterrupted
            progress(done, count or 0, words.ALBUM_DUPLICATES_READING())

        try:
            with long_lived_build():
                wanted = _artist_keys(service, values, is_cancelled)
                exact = {"artist_rating_keys": list(wanted)} if wanted else {}
                if offset and (wanted or not self._goes_on(service, known, offset, named, report)):
                    offset, rows = 0, []
                following: int | None = offset
                while following is not None:
                    if is_cancelled():
                        raise AuditInterrupted
                    result = mapping(
                        service.audit_plex_album_duplicates(
                            artists=named,
                            **exact,
                            limit=ALBUM_PAGE,
                            offset=following,
                            refresh=refresh,
                            progress=report,
                        )
                    )
                    refresh = False
                    for item in entries(result.get("items")):
                        if wanted:
                            artist = mapping(item.get("artist"))
                            key = str(artist.get("rating_key"))
                            if key not in wanted or wanted[key] != artist.get("title"):
                                raise ValueError(words.PICK_AGAIN())
                        rows.append(self._group_row(item))
                    read.albums = _count(result.get("albums_total"))
                    read.total = _count(result.get("total"))
                    if named is None:
                        read.unread[_NO_ARTIST] = _count(result.get("albums_without_artist"))
                    done = following + len(entries(result.get("items")))
                    after = result.get("next_offset")
                    # The splits come last: a stop there goes on behind the last group.
                    offset = after if isinstance(after, int) else done
                    following = after if isinstance(after, int) else None
                    if read.total:
                        progress(done, read.total, words.ALBUM_DUPLICATES_COMPARING())
                if with_splits:
                    rows.extend(self._split_rows(service, read, progress, is_cancelled))
                if wanted:
                    # Name-based counts include namesakes. Keep only the groups from
                    # the ID-filtered listing, without claiming a per-artist count.
                    read.names = len(wanted)
                elif named is not None:
                    rows = self._answers(service, rows, named, is_cancelled)
                    read.names = len(named)
        except AuditInterrupted:
            self._stopped = (tuple(rows), read)
            return self._outcome(rows, read, stopped_at=offset)
        return self._outcome(rows, read)

    @staticmethod
    def _goes_on(
        service: Any,
        known: Sequence[ToolRow],
        offset: int,
        named: list[str] | None,
        report: Callable[[int, int | None, str], None],
    ) -> bool:
        """Whether Plex still lists the albums compared so far, in the same order: BeatNeat keeps
        the list for ten minutes, and a merge or another window can change it before that."""

        if len(known) != offset:
            return False
        for start in range(0, offset, LIST_PAGE):
            rows = known[start : start + LIST_PAGE]
            report(start, offset, "")
            page = mapping(
                service.audit_plex_album_duplicates(
                    artists=named,
                    limit=len(rows),
                    offset=start,
                    details=False,
                    refresh=False,
                    progress=report,
                )
            )
            if [_copies(item) for item in entries(page.get("items"))] != [
                _copies(mapping(mapping(row.payload).get("item"))) for row in rows
            ]:
                return False
        return True

    def _outcome(
        self, rows: Sequence[ToolRow], read: _Read, *, stopped_at: int | None = None
    ) -> AuditOutcome:
        self._read = read
        found = self.found_in(rows)
        read_note = words.ALBUM_DUPLICATES_READ(n=read.albums)
        counts = {value: sum(_in_chip(row, value) for row in rows) for value in (_MERGE, _SEPARATE)}
        if read.split_tracks is not None:
            read_note = words.ALBUM_DUPLICATES_READ_SPLITS(
                albums=read_note, tracks=_tracks(read.split_tracks)
            )
            counts[_SPLITS] = sum(_in_chip(row, _SPLITS) for row in rows) + read.undecided
        elif stopped_at is None:
            read_note = " · ".join((read_note, words.ALBUM_DUPLICATES_NO_SPLITS()))
        if read.names:
            counts |= {_NAMED_CHIP: len(rows), _SPLITS: 0}
            read_note = " · ".join((words.TOOL_ANSWERS_NAMES(n=read.names), read_note))
        # Albums without an artist are albums already; tracks come on top.
        extra = read.unread.get(_TRACKS, 0)
        groups = sum(row.unread for row in rows)
        stopped = stopped_at is not None
        return AuditOutcome(
            rows=tuple(rows),
            # The saved record of the last check stays in English.
            headline=f"{plural(found, 'album')} to put right" if found else self._none().text,
            read_note=read_note,
            found=found,
            cancelled=stopped,
            next_offset=stopped_at,
            read=stopped_at if stopped_at is not None else read.albums + extra,
            total=(
                max(read.total, stopped_at + 1) if stopped_at is not None else read.albums + extra
            ),
            counts=counts,
            unread_reasons={UNREADABLE: groups, **read.unread},
            unsolved=sum(row.unsolved for row in rows) + read.undecided,
            unsolved_reasons={
                SETTING: sum(bool(mapping(row.payload).get("setting")) for row in rows)
            },
            named=bool(read.names),
            names=read.names,
        )

    @staticmethod
    def _answers(
        service: Any,
        rows: Sequence[ToolRow],
        names: Sequence[str],
        is_cancelled: Callable[[], bool],
    ) -> list[ToolRow]:
        """The results in the order of the typed names, with a line for each name that has none:
        its albums are all there once, or Plex doesn't have it."""

        found = service._plex_album_duplicates().artists_named(names, is_cancelled=is_cancelled)
        if is_cancelled() or len(found) < len(names):
            raise AuditInterrupted
        by_artist: dict[str, list[ToolRow]] = {}
        for row in rows:
            by_artist.setdefault(artist_identity_key(row.cells[1]), []).append(row)
        listed: list[ToolRow] = []
        for name, about in zip(names, found, strict=True):
            own = by_artist.pop(key := artist_identity_key(name), None)
            if own is not None:
                listed += own
                by_artist[key] = []  # another spelling of the same name has its answer
            elif about.get("albums"):
                listed.append(_right_row(about))
            else:
                listed.append(_absent_row(about, names))
        return listed + [row for own in by_artist.values() for row in own]

    @staticmethod
    def answers_text(rows: Sequence[ToolRow], counts: Mapping[str, int]) -> str:
        """How the typed names came out, in one sentence. One artist with albums to put right has
        the heading that every check has."""

        del counts
        answers = [row for row in rows if row.answer]
        if len(rows) == 1 and answers:
            right = answers[0].answer == _RIGHT
            message = words.TOOL_ANSWERS_ONE_RIGHT if right else words.PLEX_ARTISTS_ABSENT
            return message(name=answers[0].cells[1])
        artists = len({artist_identity_key(row.cells[1]) for row in rows})
        if artists < 2:
            return ""
        parts = (
            (sum(row.selectable for row in rows), words.ALBUM_DUPLICATES_FOUND),
            (
                sum(_kind(row) == _SEPARATE and not (row.unread or row.unsolved) for row in rows),
                words.ALBUM_DUPLICATES_N_SEPARATE,
            ),
            (sum(row.answer == _RIGHT for row in rows), words.TOOL_ANSWERS_N_RIGHT),
            (sum(row.unsolved for row in rows), words.TOOL_PAGE_UNSOLVED),
            (sum(row.unread for row in rows), words.TOOL_PAGE_UNREAD_UNREADABLE),
            (sum(row.answer == _ABSENT for row in rows), words.PLEX_ARTISTS_N_ABSENT),
        )
        return words.TOOL_ANSWERS_SUM(
            checked=words.PLEX_ARTISTS_CHECKED(n=artists),
            parts=", ".join(message(n=n) for n, message in parts if n),
        )

    def found_in(self, rows: Sequence[ToolRow]) -> int:
        return sum(row.selectable for row in rows)

    def found_text(self, found: int) -> str:
        return words.ALBUM_DUPLICATES_FOUND(n=found) if found else self._none()()

    def _none(self) -> Message:
        """What nothing found means: without the look for splits only that no album is there
        twice."""

        if not self._read.albums:
            return words.ALBUM_DUPLICATES_NO_ALBUM
        if self._read.split_tracks is None:
            return words.ALBUM_DUPLICATES_NO_DUPLICATE
        return words.ALBUM_DUPLICATES_NONE

    # Results -----------------------------------------------------------------------------------

    @staticmethod
    def _group_row(item: Mapping[str, Any]) -> ToolRow:
        merges = _merges(item)
        mergeable = item.get("status") == "consolidate" and bool(merges)
        codes = [str(code) for code in item.get("keep_separate_reasons") or []]
        unread = not mergeable and "container_unreadable" in codes
        # One album all the same, but more copies than Plex merges at once.
        too_many = not mergeable and not unread and "too_many_containers" in codes
        left_out = ""
        title = str(item.get("title") or "")
        artist = str(mapping(item.get("artist")).get("title") or "")
        if mergeable:
            why = _CAUSES.get(str(item.get("cause")), words.ALBUM_DUPLICATES_CAUSE_NONE)()
            stays = next(
                (
                    copy
                    for copy in entries(item.get("containers"))
                    if str(copy.get("rating_key")) == merges[0][0]
                ),
                {},
            )
            album = " · ".join((str(stays.get("title") or title), _year(stays)))
            tracks = _tracks(stays.get("track_count"))
            proposal = words.ALBUM_DUPLICATES_INTO(album=f"{album} · {tracks}")
            if (left := _left_after(item)) > 1:
                proposal = words.ALBUM_DUPLICATES_BY_FOLDER(n=left)
        elif unread:
            why = ""  # its copies can't be compared, so nobody knows
            proposal = left_out = words.ALBUM_DUPLICATES_KEEP_UNREAD()
        elif too_many:
            why = _CAUSES.get(str(item.get("cause")), words.ALBUM_DUPLICATES_CAUSE_NONE)()
            proposal = left_out = words.ALBUM_DUPLICATES_KEEP_MANY()
        else:
            why = _reason(codes)
            proposal = words.ALBUM_DUPLICATES_SEPARATE()
        return ToolRow(
            key=str(item.get("group_id")),
            cells=(
                title,
                artist,
                words.ALBUM_DUPLICATES_TIMES(n=_count(item.get("container_count"))),
                why,
                proposal,
            ),
            why="",
            selectable=mergeable,
            starts_unchecked=True,  # a merge has no Undo: only a person ticks it
            tooltip=f"{artist} · {title}",
            payload={"kind": _MERGE if mergeable else _SEPARATE, "item": item},
            left_out=left_out,
            unread=unread,
            unsolved=too_many,
        )

    def _split_rows(
        self, service: Any, read: _Read, progress: Progress, is_cancelled: Callable[[], bool]
    ) -> list[ToolRow]:
        """One row for each folder: a repair takes whole folders, also when one holds two
        albums. The folders whose tags nobody decided yet come last."""

        def report(done: int, total: int | None, _phase: str) -> None:
            if is_cancelled():
                raise AuditInterrupted
            progress(done, total or 0, words.ALBUM_DUPLICATES_READING_TRACKS())

        report(0, 0, "")
        folders: dict[str, list[Mapping[str, Any]]] = {}
        undecided: dict[str, list[Mapping[str, Any]]] = {}
        offset, refresh, unlisted = 0, True, 0
        while True:
            result = mapping(
                service.audit_plex_various_artists_splits(
                    limit=SPLIT_PAGE,
                    offset=offset,
                    # Of the undecided folders, which only the first page lists.
                    album_limit=0 if offset else SPLIT_PAGE,
                    refresh=refresh,
                    is_cancelled=is_cancelled,
                    progress=report,
                )
            )
            if result.get("cancelled"):
                raise AuditInterrupted
            for unit in entries(result.get("items")):
                folders.setdefault(str(unit.get("folder") or "").casefold(), []).append(unit)
            if not offset:
                research = mapping(result.get("needs_research"))
                units = entries(research.get("items"))
                for unit in units:
                    undecided.setdefault(str(unit.get("folder") or "").casefold(), []).append(unit)
                unlisted = max(0, _count(research.get("unit_count")) - len(units))
            if not result.get("truncated"):
                break
            offset, refresh = offset + SPLIT_PAGE, False
        counts = mapping(result.get("counts"))
        read.split_tracks = _count(counts.get("split_tracks"))
        read.unread[_TRACKS] = sum(
            _count(counts.get(name))
            for name in ("unmapped", "not_in_inventory", "compilation_flags_unread")
        )
        read.undecided = unlisted
        off = words.ALBUM_DUPLICATES_FILE_OFF if result.get("attention") else None
        return [
            *(self._split_row(units, why_not=off) for units in folders.values()),
            *(
                self._split_row(units, why_not=words.ALBUM_DUPLICATES_FILE_UNDECIDED)
                for folder, units in undecided.items()
                if folder not in folders
            ),
        ]

    def recheck(
        self,
        service: Any,
        keys: Sequence[str],
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        query: Mapping[str, Any] | None = None,
    ) -> list[ToolRow]:
        """These albums and folders as Plex lists them now: the album lists of their artists and
        the files of the folders, never the whole library. What comes back is not ticked: its
        third column says why."""

        del query
        progress(0, len(keys), words.ALBUM_DUPLICATES_READING())
        rows: list[ToolRow] = []
        groups = [key for key in keys if not key.startswith("split:")]
        if groups:
            settings, client, mapper = service._configured_plex()
            found = service._plex_album_duplicates().artist_groups(
                client,
                mapper,
                settings,
                list(dict.fromkeys(parse_group_id(key)[0] for key in groups)),
                group_ids=groups,
            )
            rows.extend(self._group_again(item) for item in entries(found.get("items")))
        for key in (key for key in keys if key.startswith("split:")):
            if is_cancelled():
                break
            row = self._folder_again(service, key, progress, is_cancelled)
            if row is not None:
                rows.append(self._again.marked(row, _WHY))
        return rows

    def _group_again(self, item: Mapping[str, Any]) -> ToolRow:
        row = self._group_row(item)
        apart = item.get("folders_disjoint") and not item.get("same_folder_parts")
        if row.selectable and apart and row.key in self._by_folder:
            # Its question said that these copies stay: only a person decides otherwise.
            row = replace(row, needs_choice=True, why=words.ALBUM_DUPLICATES_APART_NOW())
        return self._again.marked(row, _WHY)

    def _folder_again(
        self, service: Any, key: str, progress: Progress, is_cancelled: Callable[[], bool]
    ) -> ToolRow | None:
        """None when Plex lists every file of the folder under Various Artists."""

        listed, files = self._folder_rows.get(key), self._files.get(key)
        if not files:
            # The plan had no file of it, so what Plex lists there now is not known.
            reason = words.PLEX_TOOLS_AGAIN_UNKNOWN()
            return listed and replace(listed, selectable=False, left_out=reason, unread=True)
        checked = mapping(
            service.plex_check(
                [Path(path) for path in files],
                verify_artwork=False,
                is_cancelled=is_cancelled,
                progress=progress,
            )
        )
        left = [item for item in entries(checked.get("items")) if not _under_various(item)]
        if listed is not None and not any(item.get("status") == "va_split" for item in left):
            return listed if left else None
        return self._split_row(_units_left(left)) if left else None

    @staticmethod
    def _split_row(
        units: Sequence[Mapping[str, Any]], *, why_not: Message | None = None
    ) -> ToolRow:
        folder = str(units[0].get("folder") or "")
        albums = list(dict.fromkeys(str(unit.get("album") or "") for unit in units))
        copies = sum(_count(unit.get("plex_album_count")) for unit in units)
        return ToolRow(
            key=f"split:{folder.casefold()}",
            cells=(
                _short_list(albums),
                "Various Artists",  # Plex's own name for a compilation's artist
                words.ALBUM_DUPLICATES_TIMES(n=copies),
                words.ALBUM_DUPLICATES_CAUSE_SPLIT(),
                words.ALBUM_DUPLICATES_FILE(),
            ),
            why="",
            selectable=why_not is None,
            starts_unchecked=True,  # filing merges albums too, so it has no Undo either
            tooltip=folder,
            payload={
                "kind": _SPLITS,
                "folder": folder,
                "units": list(units),
                "setting": why_not is words.ALBUM_DUPLICATES_FILE_OFF,
            },
            left_out="" if why_not is None else why_not(),
            unsolved=why_not is not None,
        )

    def why(self, row: ToolRow) -> Why:
        if row.answer == _ABSENT:
            return why_absent(row)
        if row.answer == _RIGHT:
            albums = _count(mapping(row.payload).get("albums"))
            return Why(title=row.cells[1], text=words.ALBUM_DUPLICATES_ONCE_EACH(n=albums))
        return self._why_split(row) if _kind(row) == _SPLITS else self._why_group(row)

    @staticmethod
    def _why_group(row: ToolRow) -> Why:
        item = mapping(mapping(row.payload).get("item"))
        merges = _merges(item) if row.selectable else []
        roles: dict[str, Message] = {}
        for stays, joins in merges:
            roles[stays] = words.ALBUM_DUPLICATES_STAYS
            roles |= dict.fromkeys(joins, words.ALBUM_DUPLICATES_JOINS)
        order = {key: place for place, key in enumerate(roles)}
        other = words.ALBUM_DUPLICATES_APART if merges else words.ALBUM_DUPLICATES_COPY
        facts: list[tuple[str, str]] = []
        copies = entries(item.get("containers"))
        comparison: list[tuple[str, tuple[str, ...]]] = []
        for copy in sorted(copies, key=lambda c: order.get(str(c.get("rating_key")), len(order))):
            role = roles.get(str(copy.get("rating_key")), other)
            formats = ", ".join(str(name).upper() for name in mapping(copy.get("formats")))
            about = (_year(copy), _tracks(copy.get("track_count")), formats, _match(copy))
            folders = [str(folder) for folder in copy.get("folders") or []]
            facts.append((role(), "\n".join((" · ".join(filter(None, about)), *folders[:_NAMED]))))
            songs = tuple(_song(song) for song in entries(copy.get("songs")))
            comparison.append((f"{len(comparison) + 1} · {role()} · {_year(copy)}", songs))
        differ = _differing(mapping(mapping(item.get("tag_disagreements")).get("fields")))
        notes: list[str] = []
        discs = item.get("cause") == "disc_suffix_differs"  # each disc has its own folder
        if merges and (left := _left_after(item)) > 1:
            times = words.ALBUM_DUPLICATES_TIMES(n=left)
            notes.append(words.ALBUM_DUPLICATES_NOTE_PARTS(times=times))
        elif row.selectable and item.get("folders_disjoint") and not discs:
            notes.append(words.ALBUM_DUPLICATES_NOTE_FOLDERS())
        if row.selectable and differ:
            notes.append(words.ALBUM_DUPLICATES_NOTE_TAGS())
        return Why(
            title=" · ".join(row.cells[:2]),
            comparison=tuple(comparison) if any(songs for _, songs in comparison) else (),
            comparison_name=words.ALBUM_DUPLICATES_SONGS(),
            text=(
                words.ALBUM_DUPLICATES_WHY_MERGE()
                if row.selectable
                else f"{row.left_out or row.cells[_WHY]}."
            ),
            facts=(*facts, *differ),
            note=" ".join(notes),
            technical=((words.ALBUM_DUPLICATES_ACCOUNT(), album_group_details_text(item)),),
        )

    @staticmethod
    def _why_split(row: ToolRow) -> Why:
        payload = mapping(row.payload)
        units = list(payload.get("units") or [])
        artists = sorted(
            {str(artist) for unit in units for artist in unit.get("plex_artists") or []},
            key=str.casefold,
        )
        albums = [
            f"{unit.get('album') or words.ALBUM_DUPLICATES_EMPTY()} · "
            f"{_tracks(unit.get('track_count'))}"
            for unit in units
        ]
        # The service names some of the artists, not how many there are.
        shown = ", ".join(artists[:_NAMED])
        if len(artists) > _NAMED:
            shown = words.ALBUM_DUPLICATES_OTHERS(names=shown)
        text = words.ALBUM_DUPLICATES_WHY_SPLIT()
        return Why(
            title=row.cells[0],
            path=str(payload.get("folder") or ""),
            text=f"{text} {row.left_out}" if row.left_out else text,
            facts=(
                (words.ALBUM_DUPLICATES_ALBUMS(), "\n".join(albums)),
                (words.ALBUM_DUPLICATES_ARTISTS_NOW(), shown),
            ),
        )

    # Apply -------------------------------------------------------------------------------------

    def apply_label(self, count: int, query: Mapping[str, Any]) -> str:
        filing = mapping(query).get("show") == _SPLITS
        label = words.ALBUM_DUPLICATES_APPLY_SPLITS if filing else words.ALBUM_DUPLICATES_APPLY
        return label(n=count)

    def preview(
        self,
        service: Any,
        rows: Sequence[ToolRow],
        query: Mapping[str, Any] | None = None,
        is_cancelled: Callable[[], bool] = lambda: False,
        progress: Progress | None = None,
    ) -> PreviewOutcome:
        """Plex is read again for the plan. Neither change has an Undo, so what isn't as the
        check showed it is left out and named."""

        del query
        chosen = [row for row in rows if row.selectable]
        self._again.expect(row.key for row in chosen)
        splits = [row for row in chosen if _kind(row) == _SPLITS]
        if splits:
            return self._plan_splits(service, splits, is_cancelled, progress)
        if not chosen:
            return PreviewOutcome(None, 0, words.TOOL_PLEXPLAN_UNCHECKED())
        options = {"progress": progress, "is_cancelled": is_cancelled} if progress else {}
        plan, changed = plan_as_shown(
            {row.key: _shown(mapping(mapping(row.payload).get("item"))) for row in chosen},
            lambda left: mapping(service.preview_plex_album_consolidation(list(left), **options)),
            lambda found: _planned(entries(found.get("groups"))),
            is_cancelled,
        )
        self._again.changed(changed)
        if plan is not None:
            preview = album_preview(plan, changed=len(changed))
            if isinstance(preview.context, dict):
                preview.context["tags"] = {
                    row.key: row.cells[0]
                    for row in chosen
                    if mapping(mapping(row.payload).get("item")).get("tag_disagreements")
                }
            return preview
        message = words.ALBUM_DUPLICATES_CHANGED(n=len(changed)) if changed else ""
        return PreviewOutcome(None, 0, message)

    def _plan_splits(
        self,
        service: Any,
        rows: Sequence[ToolRow],
        is_cancelled: Callable[[], bool],
        progress: Progress | None,
    ) -> PreviewOutcome:
        folders = {row.key: str(mapping(row.payload).get("folder")) for row in rows}
        seen = {
            row.key: sum(_count(unit.get("track_count")) for unit in _units(row)) for row in rows
        }
        self._folder_rows, self._files = {row.key: row for row in rows}, {}
        changed = 0
        refresh = False

        def report(_done: int, _total: int | None, _phase: str) -> None:
            if progress:
                progress(_done, _total or 0, _phase)

        while seen and not is_cancelled():
            plan = mapping(
                service.preview_plex_various_artists_splits_repair(
                    folders=[folders[key] for key in seen],
                    refresh=refresh,
                    is_cancelled=is_cancelled,
                    progress=report,
                )
            )
            if plan.get("cancelled"):
                break
            files: dict[str, list[str]] = {}
            for path in plan.get("paths") or []:
                files.setdefault(f"split:{_folder_of(path)}", []).append(str(path))
            now: Counter[str] = Counter()
            for unit in entries(plan.get("folders")):
                folder = str(unit.get("folder") or "").casefold()
                now[f"split:{folder}"] += _count(unit.get("track_count"))
            self._files |= files
            other = [key for key in seen if key not in files or now[key] != seen[key]]
            if not other:
                return split_preview(plan, changed=changed)
            if not refresh:
                # The plan came from the list BeatNeat keeps for ten minutes: read Plex once.
                refresh = True
                continue
            changed += len(other)
            self._again.changed(other)
            seen = {key: count for key, count in seen.items() if key not in other}
        message = words.ALBUM_DUPLICATES_CHANGED_FOLDERS(n=changed) if changed else ""
        return PreviewOutcome(None, 0, message)

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        context = mapping(preview.context)
        confirmation = str(context["confirmation_id"])
        try:
            if context.get("what") == _SPLITS:
                paths = [Path(str(path)) for path in context.get("paths") or []]
                result = service.execute_plex_various_artists_splits_repair(
                    paths, confirmation_id=confirmation, progress=progress
                )
                return replace(self._filed(mapping(result)), left_out=self._again.reasons())
            groups = [str(group) for group in context.get("group_ids") or []]
            result = service.execute_plex_album_consolidation(
                groups, confirmation_id=confirmation, progress=progress
            )
            by_folder = set(context.get("by_folder") or ())
            self._by_folder |= by_folder
            outcome = self._merged(mapping(result), by_folder)
            # An album that is merged and still listed has a copy that wasn't there before.
            self._again.changed(outcome.written or ())
            self._again.changed(
                str(group.get("group_id"))
                for group in entries(mapping(result).get("groups"))
                if group.get("outcome") == "changed"
            )
            self._again.forget(by_folder.intersection(outcome.written or ()))
            titles = [
                str(value)
                for key, value in mapping(context.get("tags")).items()
                if key in (outcome.written or ())
            ]
            if titles:
                outcome = replace(
                    outcome,
                    message=f"{outcome.message} {_short_list(titles)} — "
                    + words.ALBUM_DUPLICATES_NOTE_TAGS(),
                )
            return replace(outcome, left_out=self._again.reasons())
        finally:
            forget_plex_lists()

    @staticmethod
    def _merged(result: Mapping[str, Any], by_folder: set[str]) -> ApplyOutcome:
        """``by_folder``: the albums whose copies in other folders stay."""

        states: dict[str, set[str]] = {}
        for outcome in entries(result.get("groups")):
            states.setdefault(str(outcome.get("group_id")), set()).add(str(outcome.get("outcome")))
        # An album is done when every one of its folders is.
        done = [key for key, found in states.items() if found == {"verified"}]
        failed = sum("failed" in found for found in states.values())
        changed = {
            str(outcome.get("group_id")): f"{outcome.get('artist')} — {outcome.get('title')}"
            for outcome in entries(result.get("groups"))
            if outcome.get("outcome") == "changed"
        }
        unseen = sum(
            found != {"verified"} and not found & {"failed", "changed"} for found in states.values()
        )
        lines = [
            f"Merged and verified {plural(len(done), 'album')} · {unseen:,} not verified · "
            f"{failed:,} refused"
            + (f" · {len(changed):,} left out" if changed else "")
            + status_note(result.get("status"))
        ]
        for outcome in entries(result.get("groups")):
            state = str(outcome.get("outcome"))
            lines.append(
                f"  {outcome.get('artist')} — {outcome.get('title')} · "
                f"{ALBUM_OUTCOME_LABELS.get(state, state)}"
                + (f" · {outcome.get('message')}" if outcome.get("message") else "")
            )
        apart = sum(key in by_folder for key in done)
        said = [words.ALBUM_DUPLICATES_DONE(n=len(done) - apart)] if len(done) > apart else []
        if apart:
            said.append(words.ALBUM_DUPLICATES_DONE_PARTS(n=apart))
        ended = _ended(said, len(done), unseen, failed, lines)
        if changed:
            left = words.PLEX_TOOLS_CHANGED_MEANWHILE(names=_short_list(list(changed.values())))
            ended = replace(ended, problems=(left, *ended.problems))
        return replace(ended, written=tuple(done))

    @staticmethod
    def _filed(result: Mapping[str, Any]) -> ApplyOutcome:
        counts = mapping(result.get("counts"))
        filed = _count(counts.get("repaired"))
        unseen = _count(counts.get("unverified"))
        failed = _count(counts.get("failed"))
        lines = [
            f"Various Artists repair {result.get('status')}: {filed:,} filed, "
            f"{unseen:,} not verified, {failed:,} failed, "
            f"{_count(counts.get('already_under_various_artists')):,} already under Various "
            "Artists",
            f"  Activity journal for run {result.get('run_id')}",
        ]
        said = [words.ALBUM_DUPLICATES_DONE_SPLITS(n=filed)] if filed else []
        # It counts files, and a row is a folder: only the check of its files says it is done.
        return replace(_ended(said, filed, unseen, failed, lines), written=())

    def undo(self, service: Any, operation_id: str) -> str:
        return "A Plex album merge has no automatic Undo."

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        raise NotImplementedError("A Plex album merge has no automatic Undo.")

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        del service, row, value
        return ""  # nothing here is chosen by hand

    # More --------------------------------------------------------------------------------------

    def run_action(
        self, service: Any, key: str, rows: Sequence[ToolRow], query: Mapping[str, Any]
    ) -> ActionOutcome:
        del key, rows, query
        items = entries(mapping(service.plex_album_merge_journal(limit=50)).get("items"))
        lines: list[str] = []
        for item in items:
            try:
                when = (
                    datetime.fromisoformat(str(item.get("updated_at")))
                    .astimezone()
                    .strftime("%x %H:%M")
                )
            except ValueError:
                when = notes.ALBUM_NO_TIME()
            answer = (
                notes.ALBUM_MERGED_VERIFIED()
                if item.get("state") == "VERIFIED" and not item.get("interrupted")
                else notes.ALBUM_CHECK_HISTORY()
            )
            artist = item.get("artist")
            if isinstance(artist, Mapping):
                artist = artist.get("title")
            lines.append(f"{when} · {item.get('title') or '—'} · {artist or '—'} · {answer}")
        return ActionOutcome(words.ALBUM_DUPLICATES_JOURNAL_READ(n=len(items)), tuple(lines))


def _song(song: Mapping[str, Any]) -> str:
    number = _count(song.get("number"))
    seconds = _count(song.get("duration_ms")) // 1000
    title = str(song.get("title") or words.ALBUM_DUPLICATES_UNTITLED())
    length = f"{seconds // 60}:{seconds % 60:02}" if seconds else "—"
    return f"{number or '—'} · {title} · {length}"


def _differing(fields: Mapping[str, Any]) -> list[tuple[str, str]]:
    """The tags that are not the same in all files: each value and how many files have it."""

    facts: list[tuple[str, str]] = []
    for name, tag in fields.items():
        label = _FIELDS.get(str(name))
        found = [
            (str(value.get("value") or ""), _count(value.get("count")))
            for value in entries(mapping(tag).get("values"))
        ]
        if missing := _count(mapping(tag).get("missing")):
            found.append(("", missing))
        if label is None or not found:
            continue
        values = [
            words.ALBUM_DUPLICATES_VALUE(
                value=value or words.ALBUM_DUPLICATES_EMPTY(),
                files=words.TOOL_PLEXDETAIL_FILES(n=count),
            )
            for value, count in found
        ]
        facts.append((words.ALBUM_DUPLICATES_DIFFER(field=label()), _short_list(values)))
    return facts


def _under_various(item: Mapping[str, Any]) -> bool:
    """Whether Plex shows this file under Various Artists. A file it no longer lists, or lists
    under another artist for any other reason, is not filed."""

    return item.get("status") not in {"va_split", "not_in_plex"} and is_generic(
        mapping(item.get("plex")).get("album_artist")
    )


def _units_left(files: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The files of one folder that Plex doesn't list under Various Artists, by album."""

    albums: dict[str, list[Mapping[str, Any]]] = {}
    for item in files:
        albums.setdefault(str(mapping(item.get("tags")).get("album") or ""), []).append(item)
    units: list[dict[str, Any]] = []
    for album, items in albums.items():
        known = [mapping(item.get("plex")) for item in items]
        listed = [plex for plex in known if plex.get("album_rating_key")] or known
        units.append(
            {
                "folder": ntpath.dirname(str(items[0].get("path") or "")),
                "album": album,
                "track_count": len(items),
                "plex_album_count": len({plex.get("album_rating_key") for plex in listed}),
                "plex_artists": list(
                    dict.fromkeys(str(plex.get("album_artist") or "") for plex in listed)
                ),
            }
        )
    return units


def _units(row: ToolRow) -> list[Mapping[str, Any]]:
    return entries(mapping(row.payload).get("units"))


def _left_after(item: Mapping[str, Any]) -> int:
    """How often Plex lists the album after the merge."""

    return _count(item.get("container_count")) - sum(len(joins) for _stays, joins in _merges(item))


def _ended(
    said: list[str], changed: int, unseen: int, failed: int, lines: Sequence[str]
) -> ApplyOutcome:
    if unseen:
        said.append(words.ALBUM_DUPLICATES_UNSEEN(n=unseen))
    return ApplyOutcome(
        " ".join(said) or words.PLEX_TOOLS_NONE_DONE(),
        None,
        changed,
        (words.ALBUM_DUPLICATES_FAILED(n=failed),) if failed else (),
        lines=tuple(lines),
    )


def album_preview(preview: Mapping[str, Any], *, changed: int = 0) -> PreviewOutcome:
    """A merge plan's one confirmation. A merge has no Undo: the confirmation says so first, and
    it names every merge. ``changed``: the albums left out because Plex lists them differently
    than the check."""

    groups = entries(preview.get("groups"))
    refused = entries(preview.get("refused"))
    # An album can be planned in several folders; it is one album in every count here.
    albums = list(dict.fromkeys(str(group.get("group_id")) for group in groups))
    by_folder = {str(group.get("group_id")) for group in groups if group.get("part")}
    across = {id(group): _name(group) for group in groups if _across(group)}
    planned_ids = set(albums)
    reasons = Counter(
        _reason([*(entry.get("keep_separate_reasons") or []), str(entry.get("reason"))])
        for entry in refused
        if str(entry.get("group_id")) not in planned_ids
    )
    left_out = (
        *((words.ALBUM_DUPLICATES_CHANGED(n=changed),) if changed else ()),
        *(words.ALBUM_DUPLICATES_LEFT_OUT(n=n, reason=reason) for reason, n in reasons.items()),
    )
    lines = [f"  not merged: {item.get('group_id')} · {item.get('message')}" for item in refused]
    if not groups or not preview.get("confirmation_id"):
        return PreviewOutcome(
            None, 0, " ".join(left_out) or words.TOOL_PLEXPLAN_UNCHECKED(), lines=tuple(lines)
        )
    duplicates = _count(preview.get("duplicate_count"))
    title = words.ALBUM_DUPLICATES_CONFIRM(n=len(albums))
    spec = WriteConfirmationSpec(
        title=title,
        kind="change",
        eyebrow=words.TOOL_PLEXPLAN_CHANGES(),
        summary=notes.ALBUM_JOIN_ONE(
            album=_name(groups[0]), copies=duplicates + 1, songs=_count(preview.get("track_count"))
        )
        if len(groups) == 1 and not by_folder
        else words.TOOL_PLEXPLAN_ALBUM_SUMMARY(
            duplicates=words.TOOL_PLEXPLAN_DUPLICATES(n=duplicates),
            groups=words.TOOL_PLEXPLAN_GROUPS(n=len(albums)),
            tracks=_tracks(preview.get("track_count")),
        ),
        rows=tuple(
            ChangeRow(
                _name(group),
                (
                    words.ALBUM_DUPLICATES_ACROSS
                    if id(group) in across
                    else words.TOOL_PLEXPLAN_MERGED
                )(),
                words.TOOL_PLEXPLAN_ALBUMS(n=1 + len(group.get("duplicates") or [])),
                _kept(mapping(group.get("primary")), str(group.get("title") or "")),
                tooltip="\n".join(
                    str(value)
                    for value in (
                        mapping(group.get("primary")).get("rating_key") or "",
                        *(mapping(group.get("part")).get("folders") or []),
                    )
                ),
            )
            for group in groups
        ),
        steps=(
            words.TOOL_PLEXPLAN_ALBUM_READ(),
            words.TOOL_PLEXPLAN_ALBUM_MERGE(),
            words.TOOL_PLEXPLAN_MERGE_CHECK(),
        ),
        problems=(
            *left_out,
            *((words.ALBUM_DUPLICATES_STILL(n=len(by_folder)),) if by_folder else ()),
            *(
                (words.ALBUM_DUPLICATES_TWICE(names=_short_list(list(across.values()))),)
                if across
                else ()
            ),
            *(
                (words.ALBUM_DUPLICATES_NOT_CARRIED(),)
                if any(group.get("album_level_user_data_not_carried_over") for group in groups)
                else ()
            ),
        ),
        unchanged=unchanged(),
        reversibility=undo_note(preview, words.TOOL_PLEXPLAN_NO_UNDO()),
        no_undo=True,
        required_acknowledgement=words.ALBUM_DUPLICATES_ACCEPT(),
        confirm_label=title,
    )
    return PreviewOutcome(
        spec,
        len(albums),
        words.TOOL_PLEXPLAN_ALBUM_READY(n=len(albums)),
        context={
            "what": _MERGE,
            "confirmation_id": str(preview["confirmation_id"]),
            "group_ids": albums,
            "by_folder": sorted(by_folder),
        },
        lines=(
            *(
                f"{_name(group)} · {row.before} → {row.after} · "
                f"{_tracks(group.get('expected_track_count'))}"
                for group, row in zip(groups, spec.rows, strict=True)
            ),
            *lines,
        ),
    )


def _joining(group: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return entries(group.get("duplicates"))


def _name(group: Mapping[str, Any]) -> str:
    return f"{mapping(group.get('artist')).get('title')} — {group.get('title')}"


def _kept(primary: Mapping[str, Any], title: str) -> str:
    return " · ".join((str(primary.get("title") or title), _year(primary)))


def split_preview(preview: Mapping[str, Any], *, changed: int = 0) -> PreviewOutcome:
    """The one confirmation of filing whole folders under Various Artists, in batches.
    ``changed``: the ticked folders left out because Plex lists other tracks there by now."""

    paths = [str(path) for path in preview.get("paths") or []]
    confirmation = preview.get("confirmation_id")
    left_out = (words.ALBUM_DUPLICATES_CHANGED_FOLDERS(n=changed),) if changed else ()
    if not paths or not confirmation:
        return PreviewOutcome(None, 0, " ".join(left_out) or words.TOOL_PLEXPLAN_VA_NONE())
    folders = entries(preview.get("folders"))
    named = Counter(ntpath.dirname(path) for path in paths)
    batches = _count(preview.get("batch_count"))
    title = words.TOOL_PLEXPLAN_VA_TITLE(n=len(paths))
    track_count = _tracks(len(paths))
    batch_count = words.TOOL_PLEXPLAN_BATCHES(n=batches)
    spec = WriteConfirmationSpec(
        title=title,
        kind="change",
        eyebrow=words.TOOL_PLEXPLAN_CHANGES(),
        summary=words.TOOL_PLEXPLAN_VA_SUMMARY(
            tracks=track_count,
            albums=words.TOOL_PLEXPLAN_FOLDERS(n=len(folders)),
            batches=batch_count,
            pause=str(preview.get("pause_seconds", 0)),
            note=str(preview.get("note") or ""),
        ).strip(),
        rows=tuple(
            ChangeRow(
                str(item.get("album") or ""),
                words.TOOL_PLEXPLAN_ARTIST(),
                words.ALBUM_DUPLICATES_OTHER_ARTISTS(),
                "Various Artists",
                tooltip=words.TOOL_PLEXPLAN_VA_FOLDER(
                    n=_count(item.get("track_count")), folder=str(item.get("folder"))
                ),
            )
            for item in folders
        ),
        steps=(
            words.TOOL_PLEXPLAN_VA_FILE(),
            words.TOOL_PLEXPLAN_VA_READ(),
        ),
        problems=(
            *left_out,
            # Older servers may return a shorter folder list.
            *(
                (words.TOOL_PLEXPLAN_LIMIT(limit=len(folders)),)
                if _count(preview.get("folder_count")) > len(folders)
                else ()
            ),
        ),
        unchanged=unchanged(),
        confirm_label=title,
        # 0.9.8 (review): the repair merges Plex albums; a Plex merge has no automatic Undo.
        reversibility=words.TOOL_PLEXPLAN_NO_UNDO(),
        no_undo=True,
        required_acknowledgement=words.ALBUM_DUPLICATES_ACCEPT(),
    )
    return PreviewOutcome(
        spec,
        len(paths),
        words.TOOL_PLEXPLAN_VA_READY(tracks=track_count, batches=batch_count),
        context={"what": _SPLITS, "confirmation_id": str(confirmation), "paths": paths},
        lines=(
            f"Various Artists plan: {plural(len(paths), 'track')}, "
            f"{plural(batches, 'batch', 'batches')}; confirmation {short_id(confirmation)}…",
            *(f"  {folder}: {plural(count, 'track')}" for folder, count in named.items()),
        ),
    )


__all__ = ["AlbumDuplicatesTool", "album_preview", "split_preview"]
