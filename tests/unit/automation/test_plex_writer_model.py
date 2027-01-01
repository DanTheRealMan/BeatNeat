"""Replay a refusal, a process cut and a lost reply at each synthetic request boundary."""

import json
from contextlib import nullcontext, suppress
from types import SimpleNamespace as NS

import pytest
from tests.unit.automation.test_plex_playlist_repeats import SyntheticPlex

from beatneat.application.plex_integration import (
    PlaylistIdentity,
    PlexIntegrationError,
    PlexPlaylist,
    PlexPlaylistItem,
)
from beatneat.automation import m3u_playlists
from beatneat.automation import plex_playlist_recipes as recipes
from beatneat.automation.playlist_repair_operations import DuplicatePlaylistRepair
from beatneat.automation.plex_playlist_repeats import PlexPlaylistRepeats, _server
from beatneat.db.plex_repair_journal import NewJournalEvent

KEY = "10"
CHANGE = "c" * 32
TITLE = "Morning"
LEASE = NS(renew=lambda: True)


class Cut(BaseException):
    """Process stops without running exception handlers."""


class Journal:
    """A restart sees only serialized writes, with no reference to the writer's lists."""

    def __init__(self):
        self.rows = []

    def append(self, event):
        self.rows.append(
            NS(
                state=event.event_type,
                details=json.loads(json.dumps(event.details)),
                scope=event.scope,
                entry_id=event.entry_id,
            )
        )

    def append_many(self, events):
        for event in events:
            self.append(event)

    def append_built(self, build):
        self.append_many(build(NS(scalar=lambda *_: len(self.rows))))

    def events(self, _change):
        return [NS(event_type=r.state, details=r.details) for r in self.rows]

    def entry(self, _change):
        if not self.rows:
            return None
        row = self.rows[-1]
        return NS(
            entry_id=row.entry_id,
            run_id=CHANGE,
            started=self.rows[0].details,
            state=row.state,
            scope=row.scope,
            outcome=row.details,
            event_count=len(self.rows),
        )


def item(number, key):
    return PlexPlaylistItem(number, key, None, None, None, (key,))


class Server(SyntheticPlex):
    """Track the listener's identity independently of its song and position."""

    def __init__(self, songs, fault):
        super().__init__()
        self.lists = {KEY: (TITLE, [item(i, k) for i, k in enumerate(songs, 1)])}
        self.fault = fault
        self.requests = []
        self.personal = None

    def playlist_gone(self, key):
        return key not in self.lists

    def playlist_inventory(self):
        return tuple(
            PlaylistIdentity(k, t, True, len(rows), "stable", str(len(rows)))
            for k, (t, rows) in self.lists.items()
        )

    def create_static_audio_playlist(self, title):
        self.lists[KEY] = (title, [])
        return PlexPlaylist(KEY, title, False, 0)

    def playlist_item_page(self, key, *, offset, limit):
        return tuple(self.lists[key][1][offset : offset + limit])

    def add_playlist_items(self, key, page, *, machine_identifier):
        for song in page:
            self.entry_number += 1
            self.lists[key][1].append(item(self.entry_number, song))

    def request(self, name, call, args, kwargs):
        self.requests.append(name)
        if name in {"remove_playlist_item", "move_playlist_item"}:
            assert args[1] != 900
        if name == "delete_static_audio_playlist":
            assert self.personal is None
        if self.fault is None or self.fault[0] != len(self.requests):
            return call(*args, **kwargs)
        _, failure, when = self.fault

        def listen():
            if KEY in self.lists:
                key = (
                    args[1]
                    if name == "add_playlist_item"
                    else args[1][0]
                    if name == "add_playlist_items"
                    else "40"
                )
                self.personal = item(900, key)
                self.lists[KEY][1].append(self.personal)

        # A playlist itself only exists on one side of Create and Delete. Exercise
        # refusal while it still exists and loss of the reply after it is gone.
        if when == "before" and (name != "delete_static_audio_playlist" or failure == "refused"):
            listen()
        if failure != "refused":
            call(*args, **kwargs)
        if when == "after":
            listen()
        if failure == "cut":
            raise Cut
        raise PlexIntegrationError("offline")

    def watch(self):
        def wrap(name, method):
            return lambda *a, **kw: self.request(name, method, a, kw)

        for name in (
            "status",
            "create_static_audio_playlist",
            "delete_static_audio_playlist",
            "playlist_exists",
            "playlist_inventory",
            "list_static_audio_playlists",
            "list_tracks_by_rating_keys",
            "list_playlist_items",
            "playlist_item_page",
            "add_playlist_items",
            "add_playlist_item",
            "move_playlist_item",
            "remove_playlist_item",
        ):
            setattr(self, name, wrap(name, getattr(self, name)))


def exercise(writer, fault=None):
    created = writer in {"import", "new", "paged_new", "scratch"}
    songs = () if created else ("40", "41", "42")
    client = Server(songs, fault)
    original = tuple(client.lists[KEY][1])
    journal = Journal()
    settings = NS(plex_library_key="1")
    service = NS(
        session_factory=None,
        _configured_plex=lambda: (settings, client, None),
        _run_plex_mutation=lambda command, *args, **kwargs: command(*args, **kwargs),
    )
    machine, scope = recipes.PlexPlaylistRecipes._server(client)
    target = PlexPlaylist(KEY, TITLE, False, len(original))

    def start(phase, **details):
        journal.append(
            NewJournalEvent(
                CHANGE,
                phase,
                CHANGE,
                scope,
                "step",
                {"playlist_key": KEY, "title": TITLE, "entry_receipts": True, **details},
            )
        )

    if writer == "scratch":
        repeats = PlexPlaylistRepeats(service)
        repeats._repository = lambda: NS(journal=journal)
        plan = NS(client=client, server=_server(client), tracks=("40", "41"), title=TITLE)
        start("SCRATCH_CREATED")

        def apply():
            repeats._exercise_scratch(CHANGE, plan, KEY, LEASE)

        def undo():
            # A scratch check has no automatic successor.
            return None
    elif writer == "repair":
        repair = DuplicatePlaylistRepair(service)
        stale = NS(
            action="replace",
            playlist=target,
            entry=original[1],
            target_key="43",
            removal=NS(path="old.mp3"),
            document=lambda: {
                "playlist_key": KEY,
                "playlist_item_id": 2,
                "stale_rating_key": "41",
                "target_rating_key": "43",
                "action": "replace",
            },
        )

        def apply():
            repair._edit(client, journal, CHANGE, stale, original, machine_identifier=machine)

        def undo():
            row = journal.entry(CHANGE)
            if row and row.state not in {"FAILED", "UNDONE"}:
                repair._undo_one(client, journal, row, machine)
    elif writer == "repeat":
        repeats = PlexPlaylistRepeats(service)
        repeats._writer = lambda _: nullcontext(LEASE)
        repeats._repository = lambda: NS(journal=journal, verified_receipt=lambda *_: True)
        scope = _server(client).scope
        start(
            "STARTED",
            kind="remove",
            before=[(1, "40"), (2, "41"), (9, "40"), (3, "42")],
            removed=[9],
        )
        start("EDITED", after=[(1, "40"), (2, "41"), (3, "42")])

        def apply():
            repeats.undo(CHANGE)

        undo = apply
    elif writer == "import":
        client.lists.clear()
        imports = m3u_playlists.M3uPlaylists(service)
        imports.journal = journal
        start("STARTED", source="m3u", library="1", created=True)
        plan = NS(
            client=client,
            scope=scope,
            machine=machine,
            report={"name": TITLE, "missing": 0, "repeats": 0},
            matches=NS(entries=[], order=("40", "41", "42"), plex_paths=("40", "41", "42")),
        )

        def apply():
            imports._create(CHANGE, plan, (), LEASE, lambda _: None, None)

        def undo():
            imports.undo(CHANGE)
    else:
        ops = recipes.PlexPlaylistRecipes(service)
        ops.journal = journal
        ops.file_recipes = NS(files=NS(store=NS(transaction=lambda _: None)))
        ops._unbind_created = lambda *_: None
        start("STARTED", created=created, before_order=songs)
        if created:
            start("CREATED")
        after = ("42", "40", "43") if not created else ("40", "41", "42")

        def apply():
            rows = ops._write(
                client,
                machine,
                scope,
                CHANGE,
                target,
                original,
                after,
                undo=False,
                progress=lambda _: None,
                position=None,
                is_cancelled=lambda: False,
            )
            start("EDITED", after_digest=recipes._identity(rows))

        def undo():
            ops.undo(CHANGE)

    client.watch()
    for action in (apply, undo, undo):
        with suppress(Cut, PlexIntegrationError, ValueError):
            action()
        if client.personal:
            assert client.personal in client.lists[KEY][1], (writer, fault)
        if fault is None and journal.entry(CHANGE).state == "UNDONE":
            break
    if fault is None:
        assert journal.entry(CHANGE).state == ("VERIFIED" if writer == "scratch" else "UNDONE")
        assert any(name.startswith("add_playlist") for name in client.requests)
    return client.requests


@pytest.mark.parametrize(
    "writer",
    ["import", "new", "refresh", "paged_new", "paged_refresh", "repeat", "repair", "scratch"],
)
def test_listener_survives_each_request_and_undo(writer, monkeypatch):
    monkeypatch.setattr(m3u_playlists, "playlist_writer", lambda *_: nullcontext(LEASE))
    # This in-memory model has no other outstanding changes or a database.
    monkeypatch.setattr("beatneat.db.plex_arrange_journal.PlexArrangeJournal.waiting", lambda _: ())
    if writer.startswith("paged"):
        monkeypatch.setattr(recipes, "MAX_STATIC_PLAYLIST_ITEMS", 2)
        monkeypatch.setattr("beatneat.application.playlist_pages.PLAYLIST_APPEND_PAGE", 2)
    requests = exercise(writer)
    for position in range(1, len(requests) + 1):
        for when in ("before", "after"):
            for failure in ("refused", "cut", "lost"):
                assert len(exercise(writer, (position, failure, when))) >= position
