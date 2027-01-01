"""A made-up music program for the tests of the Playlists page (0.9.11).

:class:`FakePlaylists` is a source and a writer in one, as ``application/playlist_contract``
describes them, with its playlists in memory. :class:`FakePlaylistServer` answers the real
operations (``library.playlists.*``) with the documents the real server gives, so the page can be
built and tested without Plex, files or a database.

``break_at`` makes the next write stop:

* ``"start"``: before anything was recorded (the playlist is untouched);
* ``"empty"``: after the playlist was emptied, with the change recorded as open;
* ``"half"``: when half of the new order stands;
* ``"lost"``: as ``"half"``, but the writer raises instead of answering.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, fields, replace
from typing import Any, Literal, cast

from sqlalchemy.orm import Session

from beatneat.application.batch_planning import plan_digest
from beatneat.application.playlist_arranger import PlaylistArranger
from beatneat.application.playlist_contract import (
    ArrangeChange,
    ArrangeOrder,
    Choice,
    Claim,
    Document,
    PlaylistControls,
    PlaylistEntry,
    PlaylistNotice,
    PlaylistReading,
    PlaylistRef,
    PlaylistSummary,
    Program,
    SongFacts,
    SourceListing,
    SpreadBy,
    WritePlan,
    WriteResult,
    blocked,
)
from beatneat.application.playlist_song_facts import reading_facts
from beatneat.automation.playlist_arrange_operations import PLAYLIST_ARRANGE_CALLS

_OPEN_CHOICES: tuple[Choice, ...] = ("continue", "put_back", "keep")


def songs(text: str, *, album: str | None = "Harbour", first: int = 1) -> list[PlaylistEntry]:
    """``"abca"``: four entries by the artists A, B, C and A. The same letter in capitals is the
    same song again: ``"aA"`` is one song twice. ``-`` is a song without an artist."""

    made: list[PlaylistEntry] = []
    latest: dict[str, PlaylistEntry] = {}
    for number, letter in enumerate(text, first):
        artist = letter.upper()
        if letter.isupper() and artist in latest:
            made.append(latest[artist])
            continue
        entry = PlaylistEntry(
            entry_id="",
            song=number,
            key=str(9000 + number),
            title=f"Song {number}",
            artist=None if letter == "-" else f"Artist {artist}",
            album=album,
            seconds=180.0 + number,
            path=f"C:\\Music\\{artist}\\{number:02}.flac",
        )
        made.append(entry)
        latest[artist] = entry
    return made


@dataclass
class FakeList:
    name: str
    entries: list[PlaylistEntry]
    blocked: PlaylistNotice | None = None
    songs: int | None = None


@dataclass
class _Change:
    order: ArrangeOrder
    before: list[PlaylistEntry]
    after: list[PlaylistEntry]
    state: Literal["open", "done", "undone", "closed"] = "open"
    number: int = 0
    copy_key: str | None = None
    message: str = "The playlist was changed."


@dataclass
class FakePlaylists:
    program: Program = "plex"
    method: Literal["moves", "refill", "file"] = "refill"
    lists: dict[str, FakeList] = field(default_factory=dict)
    problem: PlaylistNotice | None = None
    break_at: Literal["start", "empty", "half", "lost"] | None = None
    # What the next plan answers instead of a plan that works.
    plan_blocked: PlaylistNotice | None = None
    evidence: str = "server 1"
    journal: dict[str, _Change] = field(default_factory=dict)
    # Called before every step of a write, as (what, change ID): change a list "in between" here.
    before_step: Callable[[str, str], None] = lambda _step, _change: None
    steps: list[str] = field(default_factory=list)
    _next_entry: int = 100
    _next_list: int = 40

    # ---- setting up ------------------------------------------------------------------------------
    def add(
        self,
        name: str,
        entries: str | Sequence[PlaylistEntry] = "abcabc",
        *,
        block: PlaylistNotice | None = None,
        count: int | None = None,
    ) -> PlaylistRef:
        self._next_list += 1
        key = str(self._next_list) if self.program == "plex" else f"C:\\Music\\Lists\\{name}.m3u8"
        rows = songs(entries) if isinstance(entries, str) else list(entries)
        self.lists[key] = FakeList(name, self._numbered(rows), block, count)
        return PlaylistRef(self.program, key)

    def order(self, ref: PlaylistRef) -> list[str | None]:
        return [entry.title for entry in self.lists[ref.key].entries]

    def _numbered(self, rows: Sequence[PlaylistEntry]) -> list[PlaylistEntry]:
        """New entry IDs, as a refilled Plex playlist and a rewritten file have them."""

        numbered = []
        for line, entry in enumerate(rows, 1):
            self._next_entry += 1
            number = self._next_entry if self.program == "plex" else 2 * line + 1
            numbered.append(replace(entry, entry_id=str(number)))
        return numbered

    # ---- the source ------------------------------------------------------------------------------
    def listing(self, controls: PlaylistControls) -> SourceListing:
        controls.progress(f"Reading the playlists of {self.program}.")
        return SourceListing(
            tuple(
                PlaylistSummary(
                    PlaylistRef(self.program, key),
                    row.name,
                    len(row.entries) if row.songs is None else row.songs,
                    "" if self.program == "plex" else "C:\\Music\\Lists",
                    row.blocked,
                )
                for key, row in self.lists.items()
            ),
            self.problem,
        )

    def read(self, key: str, controls: PlaylistControls) -> PlaylistReading:
        controls.progress("Reading the playlist.")
        ref, row = PlaylistRef(self.program, key), self.lists.get(key)
        if row is None:
            return PlaylistReading(ref, key, (), "", 0, blocked("gone"))
        count = len(row.entries) if row.songs is None else row.songs
        digest = plan_digest([str(ref), row.name, [(e.entry_id, e.key) for e in row.entries]])
        return PlaylistReading(ref, row.name, tuple(row.entries), digest, count, row.blocked)

    # ---- the writer ------------------------------------------------------------------------------
    def plan(self, order: ArrangeOrder) -> WritePlan:
        if order.copy_name is not None:
            if any(row.name == order.copy_name for row in self.lists.values()):
                block = blocked("name_taken", name=order.copy_name)
                return WritePlan("new", 0, "", blocked=block)
            message = f"BeatNeat makes the new playlist {order.copy_name}."
            return WritePlan("new", len(order.after), message, self.evidence, self.plan_blocked)
        message = {
            "moves": "BeatNeat moves single songs.",
            "refill": "BeatNeat keeps a copy, empties the playlist and fills it again.",
            "file": "BeatNeat keeps a copy of the file and replaces it.",
        }[self.method]
        return WritePlan(self.method, len(order.after), message, self.evidence, self.plan_blocked)

    def _step(self, name: str, change_id: str) -> None:
        self.steps.append(name)
        self.before_step(name, change_id)

    def execute(
        self, order: ArrangeOrder, plan: WritePlan, claim: Claim, controls: PlaylistControls
    ) -> WriteResult:
        self._step("check", order.change_id)
        reading = self.read(order.ref.key, PlaylistControls())
        if reading.digest != order.digest:
            raise ValueError("The playlist changed.")
        if self.break_at == "start":
            self.break_at = None
            raise ValueError("The program did not answer.")
        if not controls.begin_write("Changing the playlist."):
            return WriteResult("stopped", "Stopped before the first change.")
        claim(cast("Session", None))
        rows = {entry.entry_id: entry for entry in reading.entries}
        after = [rows[entry_id] for entry_id in order.after]
        change = _Change(order, list(reading.entries), after, number=len(self.journal))
        self.journal[order.change_id] = change
        if order.copy_name is not None:
            change.copy_key = self.add(order.copy_name, after).key
            return self._done(change)
        return self._fill(change, after, controls, "applied")

    def _fill(
        self,
        change: _Change,
        wanted: list[PlaylistEntry],
        controls: PlaylistControls,
        status: Literal["applied", "undone"],
    ) -> WriteResult:
        target = self.lists[change.order.ref.key]
        broken, self.break_at = self.break_at, None
        self._step("empty", change.order.change_id)
        target.entries = []
        if broken is None:
            self._step("fill", change.order.change_id)
            stay = self.method == "moves" and status == "applied"
            target.entries = list(wanted) if stay else self._numbered(wanted)
            controls.position(len(wanted), len(wanted), "Every song was checked.")
            return self._done(change, status)
        if broken != "empty":
            target.entries = self._numbered(wanted[: len(wanted) // 2])
        change.state = "open"
        change.message = f"The change stopped with {len(target.entries)} songs in the playlist."
        if broken == "lost":
            raise RuntimeError("The connection was lost.")
        return WriteResult(
            "interrupted", change.message, change.order.change_id, choices=_OPEN_CHOICES
        )

    def _done(
        self, change: _Change, status: Literal["applied", "undone"] = "applied"
    ) -> WriteResult:
        change.state = "done" if status == "applied" else "undone"
        key = change.copy_key or change.order.ref.key
        rows = self.lists[key].entries if key in self.lists else []
        return WriteResult(
            status,
            "The new order was read back." if status == "applied" else "The old order is back.",
            change.order.change_id,
            tuple(entry.entry_id for entry in rows),
            ("undo",) if status == "applied" else (),
        )

    def settle(self, change_id: str, choice: Choice, controls: PlaylistControls) -> WriteResult:
        change = self.journal[change_id]
        if not controls.begin_write("Changing the playlist."):
            return WriteResult("stopped", "Stopped before the first change.", change_id)
        if choice == "keep":
            change.state, change.message = "closed", "The playlist stays as it is."
            return WriteResult("kept", change.message, change_id)
        if choice == "continue":
            return self._fill(change, change.after, controls, "applied")
        if change.copy_key is not None:
            del self.lists[change.copy_key]
            return self._done(change, "undone")
        return self._fill(change, change.before, controls, "undone")

    def changes(self, limit: int) -> tuple[ArrangeChange, ...]:
        rows = [self._change(change) for change in reversed(self.journal.values())]
        return tuple(
            row for number, row in enumerate(rows) if number < limit or row.state == "open"
        )

    def change(self, change_id: str) -> ArrangeChange | None:
        found = self.journal.get(change_id)
        return None if found is None else self._change(found)

    def _change(self, change: _Change) -> ArrangeChange:
        choices: dict[str, tuple[Choice, ...]] = {"open": _OPEN_CHOICES, "done": ("undo",)}
        return ArrangeChange(
            change.order.change_id,
            change.order.ref,
            change.order.name,
            change.state,
            f"2026-12-24T10:{change.number:02}:00+00:00",
            change.message,
            choices.get(change.state, ()),
            change.order.copy_name,
        )


class FakePreviews:
    """The saved previews, in memory. The change IDs count up from 1."""

    def __init__(self) -> None:
        self.saved: dict[str, tuple[str, Document]] = {}
        self._count = 0

    def issue(self, key: str, document: Callable[[str], Document]) -> str:
        self._count += 1
        change_id = f"{self._count:032x}"
        value = json.loads(json.dumps(document(change_id)))
        confirmation = f"{change_id}.{plan_digest(value)}"
        self.saved[key] = (confirmation, value)
        return confirmation

    def get(self, confirmation_id: str) -> Document:
        for confirmation, value in self.saved.values():
            if confirmation == confirmation_id:
                return value
        raise ValueError("This preview was replaced, used or expired. Preview again.")

    def claim(self, confirmation_id: str) -> Claim:
        def use(_session: Session) -> None:
            self.get(confirmation_id)
            self.saved = {k: v for k, v in self.saved.items() if v[0] != confirmation_id}

        return use


class FakePlaylistServer:
    """``invoke`` as the service has it. ``values``: genres, decades and moods by Library
    number, the main one first. ``calls`` keeps every operation with its arguments."""

    def __init__(self, *programs: FakePlaylists) -> None:
        self.programs = {program.program: program for program in programs}
        self.previews = FakePreviews()
        self.values: dict[SpreadBy, dict[int, tuple[str, ...]]] = {}
        self.calls: list[tuple[str, Document]] = []
        self.arranger = PlaylistArranger(programs, programs, self.previews, self._facts)

    def _facts(self, reading: PlaylistReading, spread_by: SpreadBy) -> SongFacts:
        return reading_facts(reading, spread_by, self.values.get(spread_by))

    def invoke(
        self,
        operation: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        controls: PlaylistControls | None = None,
    ) -> Document:
        # Through JSON both ways, as over the server's connection.
        values = json.loads(json.dumps(dict(arguments or {})))
        self.calls.append((operation, values))
        hooks = (
            {}
            if controls is None
            else {f.name: getattr(controls, f.name) for f in fields(controls)}
        )
        answer = PLAYLIST_ARRANGE_CALLS[operation](self.arranger, values, hooks)
        document: Document = json.loads(json.dumps(answer))
        return document


def sample_server() -> FakePlaylistServer:
    """Every kind of playlist the page must show: ordinary ones with repeats and long runs, one
    of each block, a playlist file, and Plex answering for one list with a stopped change."""

    plex, files = FakePlaylists("plex"), FakePlaylists("file", "file")
    plex.add("Long drive", "aaaabbbbccAdeffgahijkaBlmnao")
    plex.add("Quiet morning", "abcdefgh")
    plex.add("Mostly one artist", "aaaaaaaaaabc")
    plex.add("Recently added", "abab", block=blocked("smart"))
    plex.add("Nineties by rule", "aabb", block=blocked("saved_rule", rule="Nineties"))
    plex.add("Everything", (), count=12_345, block=blocked("too_long", songs="12,345"))
    files.add("Kitchen", "aabbccAB")
    files.add("Old list", (), block=blocked("unreadable", detail="It has no song lines."))
    server = FakePlaylistServer(plex, files)
    stopped = plex.add("Stopped yesterday", "aabbccdd")
    row = server.invoke(
        "library.playlists.arrange.preview",
        {"playlists": [str(stopped)], "spread": True, "seed": 1},
    )["playlists"][0]
    plex.break_at = "half"
    server.invoke(
        "library.playlists.arrange.execute", {"confirmation_ids": [row["confirmation_id"]]}
    )
    server.calls.clear()
    plex.steps.clear()
    return server
