"""What became of a Plex playlist whose change ended while Plex could still change it (0.9.11).

Plex may carry out a command long after BeatNeat gave up on its answer
(``plex_arrange_state.LATE``). Until then nobody writes the playlist (``plex_playlist_hold``). When
that time is over, or as soon as the playlist shows the command, BeatNeat reads it once more. It
says which song is missing and which stands in another place, and whether the old order can be put
back.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Callable, Sequence
from contextlib import suppress
from datetime import datetime
from typing import TYPE_CHECKING, Final, cast

from beatneat.application.batch_planning import plan_digest
from beatneat.application.playlist_contract import PlaylistControls
from beatneat.application.plex_integration import (
    PlexClient,
    PlexIntegrationError,
    PlexNotFoundError,
    PlexUnavailableError,
)
from beatneat.application.plex_playlist_refill import Rows, beyond, songs_of
from beatneat.automation.plex_arrange_state import (
    Log,
    Run,
    Server,
    count,
    counted,
    emptying_open,
    load,
    names,
    now,
    pending_until,
    step_until,
)
from beatneat.db.plex_arrange_journal import ArrangeHead, Details, PlexArrangeJournal
from beatneat.db.plex_playlist_carry_repository import PlexPlaylistCarryStore
from beatneat.db.plex_playlist_recipe_repository import PlaylistRecipeRepository
from beatneat.domain.playlist_arrange import fewest_moves

if TYPE_CHECKING:
    from beatneat.db.engine import SessionFactory

_ERRORS: Final = (PlexIntegrationError, ValueError, OSError)


def server_of(client: PlexClient) -> Server:
    status = client.status()
    machine = status.machine_identifier
    if not machine or machine == "unknown":
        raise PlexIntegrationError("Plex did not say which server it is.")
    return Server(client, machine, status.version, plan_digest([machine, client.server_url]))


def load_run(
    factory: SessionFactory,
    server: Server,
    change_id: str,
    keep_writing: Callable[[], None] = lambda: None,
    controls: PlaylistControls | None = None,
) -> Run:
    """A change with everything that its journal and the playlist carry know."""

    journal = PlexArrangeJournal(factory)
    events = journal.events(change_id)
    log = Log(journal, change_id, events[0].scope, keep_writing, len(events), events[-1].event_type)
    run = load(Run(server, log, controls or PlaylistControls(), events[0].details), events)
    # Songs whose file moved after the change began, as the playlist carry noted them.
    keys = {run.key, *(own.key for own in run.own if own.key is not None)}
    for carry in PlexPlaylistCarryStore(factory).list_recent(limit=5_000, states=("CARRIED",)):
        new = carry.outcome.get("new_rating_key")
        if (
            carry.playlist_key in keys
            and carry.captured_at >= events[0].occurred_at
            and isinstance(new, str)
        ):
            run.moved.setdefault(carry.membership.rating_key, new)
    return run


def rule_note(factory: SessionFactory, run: Run) -> list[str]:
    return [
        f"The saved recipe {rule.data.name} fills this playlist. Its next update changes the order "
        "again."
        for rule in PlaylistRecipeRepository(factory).listing(500)
        if rule.data.playlist_key == run.key and run.copy_name is None
    ]


def again_words(factory: SessionFactory, run: Run, rows: Rows) -> str:
    """Where a new order is a way on."""

    if len(rows) > 1 and not rule_note(factory, run):
        return " You can arrange it again as it is now."
    return ""


# ---- what a late command did --------------------------------------------------------------------
def came_late(held: Sequence[tuple[int, str]], rows: Rows, late: Details | None) -> bool:
    """Whether the steps that were still open are all that made ``rows`` out of ``held``."""

    if late is None or not held or list(rows) == list(held):
        return False
    open_steps = {entry for entry, _after, _leaves in late["steps"]}
    may_leave = {entry for entry, _after, leaves in late["steps"] if leaves}
    pages = {song for page in late["pages"] for song in page}
    known, there = {entry for entry, _song in held}, {entry for entry, _song in rows}
    return (
        known - there <= may_leave
        and all(song in pages for entry, song in rows if entry not in known)
        and [row for row in held if row[0] not in open_steps]
        == [row for row in rows if row[0] in known - open_steps]
    )


def arrived(held: Sequence[tuple[int, str]], rows: Rows, late: Details) -> bool:
    """Whether the playlist shows that the only open step was carried out, so nothing comes any
    more."""

    if len(late["steps"]) + len(late["pages"]) != 1 or not held:
        return False
    if late["pages"]:
        new = rows[len(held) :]
        return list(rows[: len(held)]) == list(held) and songs_of(new) == late["pages"][0]
    ((entry, after, leaves),) = late["steps"]
    if list(rows) == list(held):
        return False
    song = dict(held).get(entry)
    order = [row for row in held if row[0] != entry]
    if not leaves:
        places = [row[0] for row in order]
        if song is None or (after is not None and after not in places):
            return False
        order.insert(0 if after is None else places.index(after) + 1, (entry, song))
    return list(rows) == order


def _changes(run: Run, rows: Rows, *, kept: bool) -> tuple[list[str], list[str], bool]:
    """What is another now than when the change ended, in words, the songs that are missing, and
    whether the old order would mend it. ``kept``: some may have been missing then already."""

    missing: list[str] = []
    if kept and run.copy_name is None:
        old = {*songs_of(run.old_order()), *songs_of(rows)} - run.for_good()
        old -= {run.song(song) for _entry, song in run.held}
        missing = [song for song in dict.fromkeys(songs_of(run.old_order())) if song in old]
    told, gone, off = differences(run, run.held, rows, missing)
    if came_late(run.held, rows, run.log.facts.get("late")):
        told.insert(0, "Plex carried out one of BeatNeat's steps late.")
    return told, gone, off


def differences(
    run: Run, before: Sequence[tuple[int, str]], rows: Rows, missing: Sequence[str] = ()
) -> tuple[list[str], list[str], bool]:
    """What is another in ``rows`` than ``before``, in words, the songs that are missing, and
    whether any are missing or stand in another place. ``missing``: some more that are."""

    held = [(entry, run.song(song)) for entry, song in before]
    was, songs = songs_of(held), songs_of(rows)
    lacks, more = [*beyond(was, songs), *missing], beyond(songs, was)
    # A song that was taken out and came back has another number, but it is the same song.
    left: dict[str, deque[int]] = defaultdict(deque)
    numbers, there = {entry for entry, _song in held}, {entry for entry, _song in rows}
    for entry, song in held:
        if entry not in there:
            left[song].append(entry)
    rows = tuple(
        (left[song].popleft() if entry not in numbers and left[song] else entry, song)
        for entry, song in rows
    )
    gone = [song for song in dict.fromkeys(lacks) if song not in songs]
    fewer = [song for song in lacks if song in songs]
    song_at = dict(rows)
    moves = fewest_moves(
        [entry for entry, _song in held if entry in song_at],
        [entry for entry, _song in rows if entry in numbers],
    )
    # A repeat that changed places with its twin is no change that anybody sees.
    moved = [song_at[entry] for entry, _after in moves] if was != songs else []
    told = []
    for what, some in (("song", gone), ("repeat", fewer)):
        if some:
            words = names(map(run.words, some))
            told.append(f"The playlist lacks {count(len(some), what)}: {words}.")
    if moved:
        stand = "stands in another place" if len(moved) == 1 else "stand in other places"
        told.append(f"{count(len(moved), 'song')} {stand}: {names(map(run.words, moved))}.")
    if more:
        words = names(map(run.words, more))
        told.append(f"The playlist has {count(len(more), 'song')} more: {words}.")
    return told, gone, bool(gone or fewer or moved)


def _found(
    factory: SessionFactory, run: Run, head: ArrangeHead, until: datetime | None
) -> Details | None:
    """How a playlist stands after that time, and whether its copy is still needed. None: Plex may
    still change it."""

    late, facts, writes = head.latest["late"], run.log.facts, run.writes(journal=False)
    key = run.key if run.copy_name is None else str(run.new)
    rows, there = cast("Rows", ()), False
    with suppress(PlexNotFoundError):
        rows, there = writes.rows(key), True
    if until is not None and there:
        if late["what"] == "empty":
            over = not emptying_open(facts, rows) and step_until(facts) is None
        else:
            over = arrived(run.held, rows, facts.get("late") or facts["sent"])
        if not over:
            return None
    songs, told = songs_of(rows), [f"BeatNeat looked again {moment_words()}."]
    lacks = [song for song in dict.fromkeys(songs_of(run.old_order())) if song not in songs]
    changed, off = True, bool(lacks) and there
    if not there:
        told.append("The playlist is no longer in Plex.")
    elif late["what"] == "step" and run.held:
        found, lacks, off = _changes(run, rows, kept=bool(head.latest.get("kept")))
        changed = bool(found)
        told += found or ["Nothing in it has changed since."]
    elif not songs:
        told.append("Plex emptied the playlist.")
    elif lacks:
        told.append(
            f"The playlist lacks {count(len(lacks), 'song')}: {names(map(run.words, lacks))}."
        )
    else:
        changed = False
        told.append("The playlist has all its songs.")
    # What is new since the end and stands there as BeatNeat sent it is BeatNeat's own late page.
    ended = {entry for entry, _song in run.held}
    new = [song for entry, song in rows if entry not in ended] if ended else []
    ours = run.too_much(new, least=1)
    off = (off or bool(ours)) and run.copy_name is None
    if changed and there and run.copy_name is None:
        late_step = came_late(run.held, rows, facts.get("late"))
        if head.state == "EDITED":
            undo = "Undo puts the old order back."
            told.append(undo if late_step else again_words(factory, run, rows).strip())
        elif off:
            told.append("You can put the old order back.")
        if ours and (head.state == "EDITED" or head.latest.get("kept")):
            told.append("To keep the order it has now, take out in Plex what is too much.")
        elif late_step and not off:
            told.append("Take out in Plex what is too much.")
    told += copy_words(run, songs)
    told = [words for words in told if words]
    kept = rows if head.state != "EDITED" else ()  # that one has its Undo
    return {"told": told, "changed": changed, "off": off, "rows": kept}


def copy_words(run: Run, songs: Sequence[str]) -> list[str]:
    """Which of its copies a playlist with these songs still needs."""

    told, writes = [], run.writes(journal=False)
    enough = {*songs, *(run.for_good() if run.log.state == "EDITED" else ())}
    for own in run.own:
        if own.kind != "copy" or own.key is None or (name := writes.name(own.key)) is None:
            continue
        if enough.issuperset(songs_of(writes.rows(own.key))):
            told.append(f"You can delete the copy {name} in Plex.")
        else:
            told.append(f"Don't delete the copy {name}, because it holds what is missing.")
    return told


def moment_words() -> str:
    local = now().astimezone()
    return f"at {local:%H:%M} on {local.day} {local:%B}"


# ---- looking ------------------------------------------------------------------------------------
def look_at(
    factory: SessionFactory,
    server: Server,
    head: ArrangeHead,
    keep_writing: Callable[[], None] = lambda: None,
) -> bool:
    """Look at the playlist of a closed change, and note what became of it. False: Plex may still
    change it."""

    until = pending_until(head.latest.get("facts") or {})
    found = _found(factory, load_run(factory, server, head.change_id), head, until)
    if found is None:
        return False
    keep_writing()
    PlexArrangeJournal(factory).look(head, **found)
    return True


def look_again(
    factory: SessionFactory,
    connect: Callable[[], Server],
    keep_writing: Callable[[], None] = lambda: None,
) -> None:
    """Look at every playlist where something may have come late. When Plex doesn't answer now, the
    next chance will do."""

    journal, server = PlexArrangeJournal(factory), None
    for head in journal.waiting():
        try:
            counted(journal, head)
            if head.open:
                continue
            server = server or connect()
            if server.identity == head.started.get("machine"):
                look_at(factory, server, head, keep_writing)
        except PlexUnavailableError:
            return
        except _ERRORS:
            continue


__all__ = [
    "again_words",
    "arrived",
    "came_late",
    "copy_words",
    "differences",
    "load_run",
    "look_again",
    "look_at",
    "moment_words",
    "rule_note",
    "server_of",
]
