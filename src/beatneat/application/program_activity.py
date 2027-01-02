"""What BeatNeat changed in other programs and in its own Library, for Activity's rows (0.9.9).

Kodi's Clean library and Cached pictures, JRiver's playlist repair, the playlists copied to JRiver
(0.9.12), the Plex playlists page (Plex playlists, imported M3U files and playlist files), Plex
playlist repeats, the playlist repair of Duplicate copies, the songs added to playlists (0.9.13) and
Give back lost approvals each keep a journal of their own.
``read_program_changes`` folds the newest changes of each into one ``ProgramChange``: when it was,
how many, how it ended and which Undo there is.

A check, a preview and a refused or cancelled change that changed nothing are no change. Nor is a
refresh that a media server gets after a write: the write has its own row.

The journals only grow, so what was read stays right until one of them has a new event.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from typing import Any, Final, Literal
from weakref import WeakKeyDictionary

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application import volume_reachability
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.playlist_recipe_files import PlaylistFilePlan, recovery_copy_facts
from beatneat.application.plex_nfo_transactions import active_backup_path
from beatneat.application.recovery_availability import START_SECONDS
from beatneat.db.models import PlaylistFileEventModel
from beatneat.db.playlist_versions import KeptPlaylist, recent_kept_playlists
from beatneat.db.plex_arrange_journal import kept_looks
from beatneat.db.plex_nfo_repository import OTHER_VERSION, PlexNfoEventStore

type ProgramSource = Literal[
    "kodi_clean",
    "kodi_pictures",
    "jriver_playlists",
    "jriver_copy",
    "plex_playlist",
    "m3u_playlist",
    "plex_arranged",
    "playlist_file",
    "plex_repeats",
    "plex_removed_copies",
    "playlist_addition",
    "approval_restore",
]
# ``open``: it stopped before its end. ``undo_open``: its Undo did. ``kept`` and ``gone``: a change
# of a Plex playlist that was closed without Undo. ``other``: a change of a playlist file that ended
# because another program saved the file.
type ProgramState = Literal[
    "done",
    "open",
    "undone",
    "undo_open",
    "kept",
    "gone",
    "other",
    "superseded",
    "unreadable",
    "uncertain",
]

# The Undo of each, by its source; a source that isn't here has none.
PROGRAM_UNDO_OPERATIONS: Final[dict[str, str]] = {
    "jriver_playlists": "media_servers.jriver.playlists.repair.undo",
    # 0.9.12: a playlist copied to JRiver.
    "jriver_copy": "library.playlists.arrange.undo",
    "plex_playlist": "plex.playlists.recipes.undo",
    "m3u_playlist": "plex.playlists.m3u.undo",
    "plex_arranged": "library.playlists.arrange.undo",
    "playlist_file": "plex.playlists.recipes.undo",
    "plex_repeats": "plex.playlists.repeats.undo",
    "plex_removed_copies": "plex.playlists.duplicate_removals.repair.undo",
    # 0.9.13: songs added to playlists. The preview gives what its ``.execute`` takes back.
    "playlist_addition": "playlists.songs.add.undo.preview",
    "approval_restore": "review.rolled_back_approvals.undo",
}
PROGRAM_SOURCES: Final = frozenset({"kodi_clean", "kodi_pictures", *PROGRAM_UNDO_OPERATIONS})
# These programs read a playlist file.
FILE_PROGRAMS: Final = frozenset({"file", "kodi", "navidrome"})
# How many files of one change are named.
NAMED_ITEMS: Final = 50

_JOURNALS: Final = (
    "media_server_follow_up_events",
    "plex_playlist_recipe_events",
    "playlist_file_events",
    "playlist_versions_kept",
    "plex_playlist_repeat_events",
    "plex_playlist_repair_events",
    "approval_restore_events",
)
_UNDOING: Final = frozenset({"UNDO_STARTED", "UNDO_STEP"})
_FOLLOW_UP_KINDS: Final[dict[str, ProgramSource]] = {
    "clean": "kodi_clean",
    "covers": "kodi_pictures",
    "playlist_repair": "jriver_playlists",
    "playlist_copy": "jriver_copy",
}
_LINE_CHANGED: Final = frozenset(
    {"ENTRY_BACKUP", "ENTRY_APPLIED", "ENTRY_FAILED", "ENTRY_UNDONE", "ENTRY_UNDO_SKIPPED"}
)
_LINE_BACK: Final = ("ENTRY_UNDONE", "ENTRY_UNDO_SKIPPED")
_ENDED: Final = frozenset({"COMPLETED", "CANCELLED", "UNDONE"})


@dataclass(frozen=True, slots=True)
class AddedSongs:
    """The songs that BeatNeat added to one playlist. ``count``: how many arrived, ``already``: how
    many were there before, ``unknown``: how many the program doesn't know, ``short``: how many did
    not arrive."""

    addition_id: str
    program: str
    playlist: str
    state: ProgramState
    first_at: datetime
    at: datetime
    count: int
    already: int = 0
    unknown: int = 0
    short: int = 0

    @property
    def undoable(self) -> bool:
        return self.state in {"done", "undo_open"}


@dataclass(frozen=True, slots=True)
class ProgramChange:
    """One change. ``name`` is the device, the playlist or the file ("": the only one); ``items``
    what it changed: a file, or a playlist with its number of places (0: BeatNeat stopped inside
    it, so songs are missing there)."""

    source: ProgramSource
    change_id: str
    state: ProgramState
    first_at: datetime
    at: datetime
    name: str = ""
    count: int = 0
    # The length of a Plex playlist before the change; None: the change created it.
    before: int | None = None
    # The change created this playlist file, so its Undo removes the file.
    made_file: bool = False
    # What could not be changed, and what an Undo left as it is because it changed since.
    failed: int = 0
    left: int = 0
    items: tuple[tuple[str, int], ...] = ()
    # False: this Undo can't start now (a part of the change still runs, or a newer one is first).
    undoable: bool = True
    # The playlists another program saved meanwhile, with BeatNeat's copies of the old versions.
    kept: tuple[KeptPlaylist, ...] = ()
    # A Plex playlist whose change ended while Plex could still change it: since when, the copies
    # that must stay until then, and what BeatNeat found when it looked again.
    late: Mapping[str, Any] | None = field(default=None, hash=False)
    look: Mapping[str, Any] | None = field(default=None, hash=False)
    recovery_copy: tuple[Path, int] | None = field(default=None, repr=False)
    # Of songs added to playlists: each playlist of one click, in the order of the click.
    additions: tuple[AddedSongs, ...] = ()
    # Playlist times are whole seconds. Break ties by the last addition of the click.
    addition_order: int = 0

    @property
    def copy_unavailable(self) -> bool:
        return self.recovery_copy is not None and not self.undoable

    @property
    def undo_operation(self) -> str | None:
        if not self.undoable or self.state in {"undone", "kept", "gone", "other"}:
            return None
        return PROGRAM_UNDO_OPERATIONS.get(self.source)

    @property
    def note(self) -> str:
        """What Plex may still do to a playlist, or did, in the words of its History."""

        if self.late is None:
            return ""
        from beatneat.automation.plex_arrange_state import late_words

        return " ".join(late_words(self.late, self.look))


@dataclass(frozen=True, slots=True)
class _Start:
    """The first event of a journal entry of a media server that a tool began."""

    sequence: int
    follow_up: str
    source: ProgramSource
    device: str
    repair: str
    # Of a playlist copied to JRiver: its name there and its songs.
    copy_name: str = ""
    songs: int = 0


@dataclass(frozen=True, slots=True)
class _Read:
    newest: tuple[object, ...]
    changes: tuple[ProgramChange, ...]
    # The newest first. ``seen``: the newest event of that journal when they were read.
    starts: tuple[_Start, ...]
    seen: int


_CACHE: Final[WeakKeyDictionary[Any, _Read]] = WeakKeyDictionary()
_CACHE_LOCK: Final = Lock()


def clear_program_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def read_program_changes(factory: sessionmaker[Session], *, limit: int) -> list[ProgramChange]:
    """A recovery copy can disappear or come back without a new journal event.

    Each read asks a drive once whether it answers. A share that is away can keep every single
    look at a file waiting for many seconds.
    """
    answers: dict[Path, bool] = {}
    root_of = volume_reachability.volume_root_finder()

    def there(path: Path, size: int) -> bool:
        root = root_of(path)
        if root not in answers:
            answers[root] = volume_reachability.volume_answers(
                root, timeout=START_SECONDS, refusal=True
            )
        return answers[root] and recovery_copy_facts(path, size) is not None

    return [
        replace(change, undoable=False)
        if change.recovery_copy is not None and not there(*change.recovery_copy)
        else change
        for change in _journal_changes(factory, limit)
    ]


def _journal_changes(factory: sessionmaker[Session], limit: int) -> list[ProgramChange]:
    """The newest ``limit`` changes of each journal, read again only after a new event."""

    with factory() as session:
        bind = session.get_bind()
        newest = (limit, *_newest(session))
        with _CACHE_LOCK:
            known = _CACHE.get(bind)
        if known is not None and known.newest == newest:
            return list(known.changes)
        seen, starts = (known.seen, known.starts) if known is not None else (0, ())
        starts = (*_new_starts(session, seen), *starts)
        found = [
            *_follow_ups(session, starts, limit),
            *_plex_playlists(session, limit),
            *_repeats(session, limit),
            *_removed_copies(session, limit),
            *_approvals(session, limit),
            *_playlists_left(session, limit),
            *_additions(session, limit),
        ]
    found.extend(_playlist_files(factory, limit))
    with _CACHE_LOCK:
        _CACHE[bind] = _Read(newest, tuple(found), starts, int(newest[1] or 0))
    return found


def _newest(session: Session) -> tuple[Any, ...]:
    return (
        *(
            session.execute(text(f"SELECT max(sequence) FROM {table}")).scalar()  # nosec B608
            for table in _JOURNALS
        ),
        *session.execute(
            text(
                "SELECT (SELECT max(rowid) FROM playlist_additions), "
                "(SELECT count(*) FROM playlist_addition_results)"
            )
        ).one(),
    )


def _moment(value: datetime | str) -> datetime:
    found = datetime.fromisoformat(value) if isinstance(value, str) else value
    return found if found.tzinfo is not None else found.replace(tzinfo=UTC)


# Kodi and JRiver ---------------------------------------------------------------------------------


@dataclass(slots=True)
class _FollowUp:
    """One journal entry of a media server, as far as it says what changed."""

    first_at: datetime
    at: datetime
    state: str
    # {line: what was last recorded of it}, {line: (its name, its places)}
    lines: dict[int, str]
    named: dict[int, tuple[str, int]]
    applied: list[Mapping[str, Any]]
    # Its Undo ended while playlists were without a part of their songs: the ones still open.
    short: bool = False
    unreadable: bool = False
    clean_request: bool = False


def _new_starts(session: Session, seen: int) -> tuple[_Start, ...]:
    """What tools began after ``seen``. Most entries are automatic, with up to 64 KB each: they are
    looked at once."""

    # At first by the index of the scopes, so only the first events are read.
    scopes = "server_scope IN (SELECT DISTINCT server_scope FROM media_server_follow_up_events)"
    rows = session.execute(
        text(
            "SELECT sequence, follow_up_id AS id, "
            "json_extract(payload_document, '$.details.kind') AS kind, "
            "json_extract(payload_document, '$.details.device') AS device, "
            "json_extract(payload_document, '$.details.repair_id') AS repair, "
            "json_extract(payload_document, '$.details.copy_name') AS copy_name, "
            "json_extract(payload_document, '$.details.songs') AS songs "
            f"FROM media_server_follow_up_events WHERE {'TRUE' if seen else scopes} "  # nosec B608
            "AND event_type = 'STARTED' AND sequence > :seen AND kind IN :kinds "
            "ORDER BY sequence DESC"
        ).bindparams(bindparam("kinds", expanding=True)),
        {"seen": seen, "kinds": list(_FOLLOW_UP_KINDS)},
    )
    return tuple(
        _Start(
            row.sequence,
            str(row.id),
            _FOLLOW_UP_KINDS[row.kind],
            str(row.device or ""),
            str(row.repair or row.id),
            str(row.copy_name or ""),
            row.songs if isinstance(row.songs, int) else 0,
        )
        for row in rows
    )


def _changed(session: Session, starts: Sequence[_Start], limit: int) -> list[_Start]:
    """The newest ``limit`` that changed something: a check alone did not."""

    found: list[_Start] = []
    for index in range(0, len(starts), 500):
        chunk = starts[index : index + 500]
        changed = set(
            session.execute(
                text(
                    "SELECT DISTINCT follow_up_id FROM media_server_follow_up_events "
                    "WHERE follow_up_id IN :ids "
                    "AND event_type IN ('ENTRY_APPLIED', 'ENTRY_BACKUP')"
                ).bindparams(bindparam("ids", expanding=True)),
                {"ids": [start.follow_up for start in chunk]},
            ).scalars()
        )
        found.extend(start for start in chunk if start.follow_up in changed)
        if len(found) >= limit:
            break
    return found[:limit]


def _follow_ups(session: Session, starts: Sequence[_Start], limit: int) -> Iterable[ProgramChange]:
    starts = _changed(session, starts, limit)
    entries = _follow_up_entries(session, [start.follow_up for start in starts])
    repairs: dict[str, list[_FollowUp]] = {}
    for start in starts:
        entry = entries[start.follow_up]
        if start.source == "jriver_playlists":
            repairs.setdefault(start.repair, []).append(entry)
            continue
        if start.source == "jriver_copy":
            if (copied := _jriver_copy(start, entry)) is not None:
                yield copied
            continue
        try:
            change = (_clean if start.source == "kodi_clean" else _pictures)(entry)
        except (TypeError, ValueError, OverflowError):
            change = ("unreadable", 0)
        if entry.unreadable:
            change = ("unreadable", 0)
        if change is not None:
            state, count = change
            yield ProgramChange(
                start.source,
                start.follow_up,
                state,
                entry.first_at,
                entry.at,
                name=start.device,
                count=count,
            )
    for repair, parts in repairs.items():
        if any(part.unreadable for part in parts):
            # A partial group cannot safely offer Undo.
            yield ProgramChange(
                "jriver_playlists",
                repair,
                "unreadable",
                parts[-1].first_at,
                parts[0].at,
                undoable=False,
            )
            continue
        if (repaired := _repair(repair, parts)) is not None:
            yield repaired


def _follow_up_entries(session: Session, identifiers: Sequence[str]) -> dict[str, _FollowUp]:
    found: dict[str, _FollowUp] = {}
    for start in range(0, len(identifiers), 500):
        rows = session.execute(
            text(
                "SELECT follow_up_id AS id, event_type AS type, occurred_at AS at, "
                "json_extract(payload_document, '$.details.n') AS line, "
                "json_extract(payload_document, '$.details.reason') AS reason, "
                "CASE WHEN event_type IN ('PREVIEWED', 'ENTRY_APPLIED', 'ENTRY_FAILED') "
                "OR (event_type = 'ENTRY_BACKUP' "
                "AND json_extract(payload_document, '$.details.clean_request') = 1) "
                "THEN payload_document END AS document FROM media_server_follow_up_events "
                "WHERE follow_up_id IN :ids ORDER BY follow_up_id, event_index"
            ).bindparams(bindparam("ids", expanding=True)),
            {"ids": list(identifiers[start : start + 500])},
        )
        for row in rows:
            try:
                at = _moment(row.at)
            except (AttributeError, TypeError, ValueError, OverflowError):
                at = datetime.now(UTC)
                found.setdefault(str(row.id), _FollowUp(at, at, "", {}, {}, [])).unreadable = True
                continue
            entry = found.setdefault(str(row.id), _FollowUp(at, at, "", {}, {}, []))
            if entry.unreadable:
                continue
            entry.at, entry.state = at, str(row.type)
            entry.short = row.type == "UNDO_STARTED" and row.reason == "playlist_short"
            details = json.loads(row.document).get("details") or {} if row.document else {}
            if not isinstance(details, dict):
                entry.unreadable = True
                continue
            if row.type == "PREVIEWED":
                entry.lines, entry.applied = {}, []
                lines = details.get("lines") or []
                if not isinstance(lines, list) or any(
                    not isinstance(line, dict) or not isinstance(line.get("changes") or [], list)
                    for line in lines
                ):
                    entry.unreadable = True
                    continue
                # A Clean's lines are songs: they have no number, and its steps name none of them.
                entry.named = {
                    line["n"]: (str(line.get("name") or ""), len(line.get("changes") or ()))
                    for line in lines
                    if isinstance(line.get("n"), int)
                }
            elif str(row.type).startswith("ENTRY_") and isinstance(row.line, int):
                entry.lines[row.line] = str(row.type)
                if row.type == "ENTRY_BACKUP":
                    entry.clean_request |= details.get("clean_request") is True
                elif details:
                    entry.applied.append(details)
    return found


def _clean(entry: _FollowUp) -> tuple[ProgramState, int] | None:
    """Kodi was asked to clean its library, and (once it is done) how many songs that removed."""

    acknowledged = any(details.get("n") == 0 for details in entry.applied)
    if not acknowledged and not entry.clean_request:
        return None
    ended = next((details for details in entry.applied if details.get("n") == 1), None)
    if ended is None:
        if not acknowledged and entry.state != "COMPLETED":
            return "uncertain", 0
        # A later check closes a sent Clean without ever counting its removals.
        return ("superseded" if entry.state == "COMPLETED" else "open"), 0
    return "done", int(ended.get("removed") or 0) + int(ended.get("beyond") or 0)


def _pictures(entry: _FollowUp) -> tuple[ProgramState, int] | None:
    """How many cached pictures Kodi dropped."""

    count = sum(len(details.get("removed") or ()) for details in entry.applied)
    return ("done" if entry.state == "COMPLETED" else "open", count) if count else None


def _jriver_copy(start: _Start, entry: _FollowUp) -> ProgramChange | None:
    """A playlist copied to JRiver (0.9.12). None: JRiver kept what it had."""

    line = entry.lines.get(0)
    state: ProgramState = "open"  # the Playlists page has the choices for one that stopped
    if entry.unreadable:
        state = "unreadable"
    elif line in {None, "ENTRY_REFUSED"}:
        return None
    elif entry.state == "UNDONE":
        state = "undone" if line == "ENTRY_UNDONE" else "kept"
    elif entry.state == "COMPLETED" and line != "ENTRY_BACKUP":
        state = "done"
    return ProgramChange(
        "jriver_copy",
        start.follow_up,
        state,
        entry.first_at,
        entry.at,
        name=start.copy_name,
        count=start.songs,
        failed=int(line == "ENTRY_FAILED"),
        undoable=state == "done",
    )


def _repair(repair: str, parts: Sequence[_FollowUp]) -> ProgramChange | None:
    """One confirmed repair of JRiver's playlists: its follow-ups hold 25 playlists at most."""

    # They come the newest first. Two can begin at the same time: Windows' clock moves in steps.
    parts = parts[::-1]
    lines = Counter(state for part in parts for state in part.lines.values())
    if not _LINE_CHANGED.intersection(lines):
        return None  # every playlist was refused before its change
    heads = {part.state for part in parts if _LINE_CHANGED.intersection(part.lines.values())}
    state: ProgramState = "done"
    if heads == {"UNDONE"}:
        state = "undone"
    elif heads.intersection({"UNDONE", "UNDO_STARTED", *_LINE_BACK}):
        state = "undo_open"
    # A backup alone: JRiver stopped inside that playlist.
    elif lines["ENTRY_BACKUP"] or any(part.state not in _ENDED for part in parts):
        state = "open"
    return ProgramChange(
        "jriver_playlists",
        repair,
        state,
        parts[0].first_at,
        max(part.at for part in parts),
        count=sum(lines[kind] for kind in ("ENTRY_APPLIED", *_LINE_BACK)),
        failed=lines["ENTRY_REFUSED"] + lines["ENTRY_FAILED"],
        left=lines["ENTRY_UNDO_SKIPPED"],
        items=tuple(
            (name, 0 if kind == "ENTRY_BACKUP" or part.short else places)
            for part in parts
            for line, kind in sorted(part.lines.items())
            for name, places in (part.named.get(line, ("", 0)),)
            # While its Undo is open: what still has to go back.
            if kind in _LINE_CHANGED and not (state == "undo_open" and kind in _LINE_BACK)
        ),
        undoable=not heads.intersection({"ENTRY_BACKUP", "ENTRY_APPLIED", "ENTRY_FAILED"}),
    )


# Plex playlists ----------------------------------------------------------------------------------


def _edits(session: Session, table: str, limit: int, facts: str) -> Iterable[Any]:
    """The newest edits of one Plex journal: their first event's ``facts`` and their newest event's
    state. The orders of the songs can be long, so only what a row says is read."""

    return session.execute(
        text(
            f"WITH recent AS (SELECT edit_id AS id, max(event_index) AS head, "  # nosec B608
            f"max(sequence) AS newest FROM {table} GROUP BY edit_id "
            "ORDER BY newest DESC LIMIT :limit) SELECT recent.id, start.occurred_at AS first_at, "
            f"head.occurred_at AS at, head.event_type AS state, "
            "json_extract(start.payload_document, '$.details.title') AS title, "
            "json_extract(start.payload_document, '$.details.playlist_key') AS playlist, "
            "json_extract(head.payload_document, '$.details.kept') AS kept, "
            f"json_extract(head.payload_document, '$.details.gone') AS gone, {facts} FROM recent "
            f"JOIN {table} AS start ON start.edit_id = recent.id AND start.event_index = 1 "
            f"JOIN {table} AS head ON head.edit_id = recent.id AND head.event_index = recent.head "
            "ORDER BY recent.newest DESC"
        ),
        {"limit": limit},
    )


def _edit_state(row: Any) -> ProgramState:
    if row.state == "UNDONE":
        return "kept" if row.kept else "gone" if row.gone else "undone"
    return "done" if row.state == "EDITED" else "undo_open" if row.state in _UNDOING else "open"


def _plex_playlists(session: Session, limit: int) -> Iterable[ProgramChange]:
    # The orders of a long playlist are saved apart, in parts: then only the counts are here.
    facts = (
        "coalesce(json_extract(start.payload_document, '$.details.before_count'), "
        "json_array_length(start.payload_document, '$.details.before_order')) AS before, "
        "coalesce(json_extract(start.payload_document, '$.details.after_count'), "
        "json_array_length(start.payload_document, '$.details.after_order')) AS after, "
        "json_extract(start.payload_document, '$.details.tracks') AS tracks, "
        "json_extract(start.payload_document, '$.details.created') AS created, "
        "json_extract(start.payload_document, '$.details.source') AS origin, "
        "json_extract(start.payload_document, '$.details.songs_before') AS songs_before, "
        "json_extract(start.payload_document, '$.details.copy_name') AS copy_name, "
        "json_extract(head.payload_document, '$.details.late') AS late, recent.head AS events, "
        "json_extract(head.payload_document, '$.details.closed') AS closed"
    )
    looks = kept_looks(session)
    for row in _edits(session, "plex_playlist_recipe_events", limit, facts):
        if (row.state == "ABANDONED" or row.closed) and row.late is None:
            continue  # closed before anything was written
        if row.origin == "arrange":
            state = _edit_state(row)
            unfinished = state in {"open", "undo_open"}
            look = looks.get(str(row.id))
            yield ProgramChange(
                "plex_arranged",
                str(row.id),
                # The Playlists page has the choices for one that stopped.
                "open" if unfinished else state,
                _moment(row.first_at),
                _moment(row.at),
                name=str(row.copy_name or row.title),
                count=int(row.tracks),
                before=None if row.copy_name else int(row.songs_before),
                undoable=not unfinished,
                late=None if row.late is None else json.loads(row.late),
                look=look if look is not None and look["event"] == row.events else None,
            )
            continue
        if row.origin == "repair_backup":
            continue  # the order that a duplicate repair saved: nothing changed in Plex
        imported = row.origin == "m3u"
        count = row.after if row.after is not None else row.tracks
        yield ProgramChange(
            "m3u_playlist" if imported else "plex_playlist",
            str(row.id),
            _edit_state(row),
            _moment(row.first_at),
            _moment(row.at),
            name=str(row.title or ""),
            count=count if isinstance(count, int) else 0,
            before=None if imported or row.created else int(row.before or 0),
            # The Playlists page restored a saved list, and it has the Undo of that.
            undoable=row.origin != "recovery",
        )


def _repeats(session: Session, limit: int) -> Iterable[ProgramChange]:
    facts = (
        "json_extract(start.payload_document, '$.details.kind') AS kind, "
        "json_array_length(start.payload_document, '$.details.removed') AS removed"
    )
    open_playlists: set[str] = set()
    for row in _edits(session, "plex_playlist_repeat_events", limit, facts):
        if row.kind != "remove":
            continue  # the check on a playlist of its own, which it deletes again
        state, playlist = _edit_state(row), str(row.playlist)
        # An older removal of the same playlist can be undone once the newer one is.
        first = playlist not in open_playlists
        if state != "undone":
            open_playlists.add(playlist)
        yield ProgramChange(
            "plex_repeats",
            str(row.id),
            state,
            _moment(row.first_at),
            _moment(row.at),
            name=str(row.title or ""),
            count=int(row.removed or 0),
            undoable=first,
        )


def _removed_copies(session: Session, limit: int) -> Iterable[ProgramChange]:
    """The playlists whose entries of removed duplicate copies went to the copy that stays."""

    rows = session.execute(
        text(
            "WITH recent AS (SELECT run_id, max(sequence) AS newest FROM "
            "plex_playlist_repair_events GROUP BY run_id ORDER BY newest DESC LIMIT :limit), "
            "edits AS (SELECT event.run_id, event.edit_id, max(event.event_index) AS head "
            "FROM plex_playlist_repair_events AS event JOIN recent USING (run_id) "
            "GROUP BY event.edit_id) SELECT edits.run_id AS run, start.occurred_at AS first_at, "
            "head.occurred_at AS at, head.event_type AS state, start.playlist_key AS playlist, "
            "json_extract(start.payload_document, '$.details.playlist_title') AS title "
            "FROM edits JOIN plex_playlist_repair_events AS start "
            "ON start.edit_id = edits.edit_id AND start.event_index = 1 "
            "JOIN plex_playlist_repair_events AS head "
            "ON head.edit_id = edits.edit_id AND head.event_index = edits.head "
            "ORDER BY start.sequence"
        ),
        {"limit": limit},
    )
    runs: dict[str, list[Any]] = {}
    for row in rows:
        runs.setdefault(str(row.run), []).append(row)
    for run, edits in runs.items():
        changed = [row for row in edits if row.state in {"EDITED", "UNDONE", "UNDO_FAILED"}]
        if not changed:
            continue
        states = {row.state for row in changed}
        titles = {row.playlist: str(row.title or "") for row in changed}
        places = Counter(row.playlist for row in changed)
        yield ProgramChange(
            "plex_removed_copies",
            run,
            "undone"
            if states == {"UNDONE"}
            else "undo_open"
            if states != {"EDITED"}
            else "open"
            if any(row.state == "STARTED" for row in edits)
            else "done",
            min(_moment(row.first_at) for row in edits),
            max(_moment(row.at) for row in edits),
            count=len(titles),
            failed=len({row.playlist for row in edits if row.state == "FAILED"} - titles.keys()),
            items=tuple((title, places[key]) for key, title in titles.items()),
        )


def _playlist_files(factory: sessionmaker[Session], limit: int) -> Iterable[ProgramChange]:
    store = PlexNfoEventStore(factory, model=PlaylistFileEventModel, label="playlist file")
    # The file of an addition belongs to the row of its click.
    for event in store.recent_receipts(
        limit=limit, include_interrupted=True, without_additions=True
    ):
        other = event.details.get(OTHER_VERSION) is True
        if event.phase == "ABORTED" and not other:
            continue
        try:
            plan = PlaylistFilePlan.deserialize(event.plan_document)
        except CompanionFileError:
            continue
        target, at = plan.target, datetime.fromtimestamp(event.occurred_at, UTC)
        done = event.phase in {"COMMITTED", "UNDO_ABORTED"} and not other
        old = event.details.get("old_version")
        yield ProgramChange(
            "playlist_file",
            event.operation_id,
            "other"
            if other
            else "done"
            if done
            else "undone"
            if event.phase == "UNDONE"
            else "open",
            at,
            at,
            name=str(target),
            count=1,
            made_file=plan.existing is None,
            undoable=done,
            recovery_copy=(
                active_backup_path(plan, plan.backup_path(event.operation_id, "original")),
                plan.existing.identity.size_bytes,
            )
            if done and plan.existing is not None
            else None,
            kept=(KeptPlaylist(target, Path(old) if isinstance(old, str) else None),)
            if other
            else (),
        )


def _playlists_left(session: Session, limit: int) -> Iterable[ProgramChange]:
    """0.9.11: what a change of songs (a Rename, tags, a conversion) left as another program saved
    it. The change has its own row when it was done; one that was put back has none."""

    for change in recent_kept_playlists(session, limit):
        yield ProgramChange(
            "playlist_file",
            change.operation_id,
            "other",
            change.at,
            change.at,
            name=str(change.playlists[0].path),
            count=len(change.playlists),
            items=tuple((str(kept.path), 1) for kept in change.playlists),
            undoable=False,
            kept=change.playlists,
        )


# Songs added to playlists ------------------------------------------------------------------------


_ADDITIONS: Final = (
    "SELECT a.rowid AS place, a.operation_id AS id, coalesce(a.run_id, a.operation_id) AS click, "
    "a.program, a.playlist, a.songs, a.already, a.unknown, a.started, r.outcome, r.finished, "
    "EXISTS (SELECT 1 FROM playlist_addition_targets AS t "
    "WHERE t.operation_id = a.operation_id) AS reached, "
    "coalesce((SELECT max(position) + 1 FROM playlist_addition_songs AS s "
    "WHERE s.operation_id = a.operation_id), 0) AS added FROM playlist_additions AS a "
    "LEFT JOIN playlist_addition_results AS r USING (operation_id) WHERE a.undo_of IS NULL AND "
)


def _additions(session: Session, limit: int) -> Iterable[ProgramChange]:
    """One row for each click, also one for several playlists: they have the same run."""

    clicks: dict[str, None] = {}
    below = None
    while len(clicks) < limit:
        rows = session.execute(
            text(
                _ADDITIONS + "(:below IS NULL OR a.rowid < :below) ORDER BY a.rowid DESC LIMIT 500"
            ),
            {"below": below},
        ).all()
        if not rows:
            break
        below = rows[-1].place
        clicks.update(dict.fromkeys(str(row.click) for row in rows if _changed_a_playlist(row)))
    # Some lists of the oldest click can stand before the part that was read.
    found: dict[str, list[Any]] = {click: [] for click in list(clicks)[:limit]}
    for chunk in _chunks(list(found)):
        for column in ("operation_id", "run_id"):
            query = text(_ADDITIONS + f"a.{column} IN :clicks").bindparams(  # nosec B608
                bindparam("clicks", expanding=True)
            )
            for row in session.execute(query, {"clicks": chunk}):
                if _changed_a_playlist(row) and row.click in found:
                    found[row.click].append(row)
    members = {row.id: row for rows in found.values() for row in rows}
    undos = _addition_undos(session, list(members))
    files = _undone_files(
        session, [row.id for row in members.values() if row.program in FILE_PROGRAMS]
    )
    for click, rows in found.items():
        lists = tuple(
            _added_songs(row, undos.get(row.id), row.id in files)
            for row in sorted({row.id: row for row in rows}.values(), key=lambda row: row.place)
        )
        states = {songs.state for songs in lists}
        yield ProgramChange(
            "playlist_addition",
            click,
            next(iter(states))
            if len(states) == 1
            else next(
                (state for state in ("open", "undo_open", "uncertain") if state in states),
                "undo_open",  # one of several playlists has its songs no more
            ),
            min(songs.first_at for songs in lists),
            max(songs.at for songs in lists),
            name=", ".join(dict.fromkeys(songs.playlist for songs in lists)),
            count=sum(songs.count for songs in lists),
            failed=sum(songs.short for songs in lists),
            undoable=any(songs.undoable for songs in lists),
            additions=lists,
            addition_order=max(row.place for row in rows),
        )


def _chunks(values: Sequence[str]) -> Iterable[Sequence[str]]:
    return (values[start : start + 500] for start in range(0, len(values), 500))


def _changed_a_playlist(row: Any) -> bool:
    """Not one that found another playlist than its preview before the first song."""

    return row.outcome in {None, "added"} or (row.outcome == "changed" and bool(row.reached))


def _addition_undos(session: Session, additions: Sequence[str]) -> dict[str, Any]:
    """The newest Undo of each."""

    found: dict[str, Any] = {}
    for chunk in _chunks(additions):
        rows = session.execute(
            text(
                "SELECT a.undo_of, a.started, r.outcome, r.finished FROM playlist_additions AS a "
                "LEFT JOIN playlist_addition_results AS r USING (operation_id) "
                "WHERE a.undo_of IN :additions ORDER BY a.rowid"
            ).bindparams(bindparam("additions", expanding=True)),
            {"additions": chunk},
        )
        found.update((row.undo_of, row) for row in rows)
    return found


def _undone_files(session: Session, additions: Sequence[str]) -> set[str]:
    """The Playlists page can undo the change of such a file, too."""

    found: set[str] = set()
    for chunk in _chunks(additions):
        found.update(
            session.execute(
                text(
                    "SELECT operation_id FROM playlist_file_events "
                    "WHERE operation_id IN :additions AND phase = 'UNDONE'"
                ).bindparams(bindparam("additions", expanding=True)),
                {"additions": chunk},
            ).scalars()
        )
    return found


def _added_songs(row: Any, undo: Any | None, file_undone: bool) -> AddedSongs:
    state: ProgramState = "open"
    if row.outcome == "changed":
        state = "uncertain"
    elif row.outcome == "added":
        if file_undone or (undo is not None and undo.outcome == "undone"):
            state = "undone"
        elif undo is None or undo.outcome == "unchanged":
            state = "done"
        else:  # stopped in the middle, or somebody changed the playlist meanwhile
            state = "undo_open"
    last = undo if undo is not None else row
    return AddedSongs(
        str(row.id),
        str(row.program),
        str(row.playlist),
        state,
        datetime.fromtimestamp(row.started, UTC),
        datetime.fromtimestamp(last.finished or last.started, UTC),
        row.added,
        row.already,
        row.unknown,
        row.songs - row.added if row.outcome == "added" else 0,
    )


# Approvals ---------------------------------------------------------------------------------------


def _approvals(session: Session, limit: int) -> Iterable[ProgramChange]:
    runs = session.execute(
        text(
            "SELECT run_id, sum(event_type = 'RESTORED') AS restored, "
            "sum(event_type = 'UNDONE') AS undone, min(occurred_at) AS first_at, "
            "max(occurred_at) AS at FROM approval_restore_events GROUP BY run_id "
            "ORDER BY max(sequence) DESC LIMIT :limit"
        ),
        {"limit": limit},
    ).all()
    files: dict[str, list[str]] = {}
    for start in range(0, len(runs), 500):
        named = session.execute(
            text(
                "SELECT run_id, source_path FROM (SELECT run_id, source_path, "
                "row_number() OVER (PARTITION BY run_id ORDER BY sequence) AS place "
                "FROM approval_restore_events WHERE run_id IN :runs "
                "AND event_type = 'RESTORED') WHERE place <= :named ORDER BY run_id, place"
            ).bindparams(bindparam("runs", expanding=True)),
            {"runs": [row.run_id for row in runs[start : start + 500]], "named": NAMED_ITEMS},
        )
        for run, path in named:
            files.setdefault(str(run), []).append(str(path))
    for row in runs:
        if not row.restored:
            continue
        yield ProgramChange(
            "approval_restore",
            str(row.run_id),
            "undone" if row.undone else "done",
            _moment(row.first_at),
            _moment(row.at),
            count=int(row.restored),
            left=int(row.restored) - int(row.undone) if row.undone else 0,
            items=tuple((path, 0) for path in files.get(str(row.run_id), ())),
        )


__all__ = [
    "PROGRAM_SOURCES",
    "PROGRAM_UNDO_OPERATIONS",
    "ProgramChange",
    "ProgramSource",
    "ProgramState",
    "clear_program_cache",
    "read_program_changes",
]
