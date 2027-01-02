"""Restart a single playlist change after every history of up to two outside edits."""

from copy import copy

import pytest

from beatneat.automation import plex_playlist_operations as p
from beatneat.automation import rename_user_data

from .test_plex_playlist_settlement import Journal, Server


def _orders(size, songs=()):
    """All repeat patterns up to renaming the songs, including three and four alike."""
    if len(songs) == size:
        yield [(i + 1, str(song)) for i, song in enumerate(songs)]
        return
    for song in range(1, max(songs, default=0) + 2):
        yield from _orders(size, (*songs, song))


def _edits(server, songs, left=2):
    """Let the listener add, remove or move any entry, including their own last edit."""
    items = server.items
    personal = server.personal
    yield tuple(items), frozenset(personal)
    if not left:
        return
    for slot in range(len(items) + 1):
        for song in songs:
            server.items = items.copy()
            server.personal = personal.copy()
            server.person_adds(slot, song)
            yield from _edits(server, songs, left - 1)
    server.personal = personal
    for i, pair in enumerate(items):
        rest = items[:i] + items[i + 1 :]
        server.items = rest
        yield from _edits(server, songs, left - 1)
        for slot in range(len(items)):
            if i != slot:
                server.items = [*rest[:slot], pair, *rest[slot:]]
                yield from _edits(server, songs, left - 1)
    server.items = items


def _restart(server, items, personal):
    # Branch only the fake server and its append-only event lists. Every attempt builds
    # a fresh operations object. The program never sees the fake's authorship records.
    branch = copy(server)
    branch.fault = None
    branch.journal = Journal()
    branch.journal.rows = {key: rows.copy() for key, rows in server.journal.rows.items()}
    branch.items = list(items)
    branch.personal = set(personal)
    branch.added = server.added.copy()
    branch.write_calls = server.write_calls.copy()
    return branch


def _interruptions(start, index, mode):
    complete = Server(start, [index], mode)
    complete.attempt()
    assert complete.write_calls
    for cut in complete.write_calls:
        for fault in ("refused", "crash"):
            server = Server(start, [index], mode, (cut, fault))
            server.attempt()
            if mode == "reverse":
                server.undo()
            yield server


def _check_history(server, items, personal, start, index, mode):
    case = start, index, server.fault, items
    branch = _restart(server, items, personal)
    api = branch.attempt()
    if branch.journal.open_carries():
        assert branch.items == list(items), case
        assert branch.write_calls == server.write_calls, case
        assert branch.result["counts"]["carried"] == 0, case
        (row,) = api.recovery_rows()
        assert row["choices"] == ["restore", "leave"], case
        return

    assert not server.add_in_flight, case
    assert branch.result["counts"]["carried"] == 1, case
    # Only an original identity or a replacement actually made by the fake for this
    # operation can fill the slot. Check every other identity and position as well.
    wanted = start.copy()
    if mode != "reverse" or start[index] not in branch.items:
        song = start[index][1]
        expected = song if mode == "reverse" else str(20 + int(song))
        (added,) = [pair for pair in branch.added if pair[1] == expected]
        wanted[index] = added
    assert branch.items == wanted, case


# Enumerate every pair of outside edits at every interruption, up to 130 s under coverage.
@pytest.mark.timeout(300)
@pytest.mark.parametrize("mode", ["replace", "return", "insert", "reverse"])
def test_two_listener_edits_at_every_write(mode, monkeypatch):
    # This in-memory server has no concurrent arrangement.
    monkeypatch.setattr(p, "playlist_hold", lambda *args, **kwargs: None)
    monkeypatch.setattr(p, "_source_still_present", lambda row: False)
    monkeypatch.setattr(p, "restore_receipts", lambda _, paths: dict.fromkeys(paths, True))
    monkeypatch.setattr(rename_user_data, "verified_restore", lambda proof: proof)
    for size in range(1, 5):
        for start in _orders(size):
            for index, (_, song) in enumerate(start):
                # The original song, its replacement, or an unrelated song.
                songs = (song, str(20 + int(song)), "99")
                for server in _interruptions(start, index, mode):
                    # Identical final identities and journal are indistinguishable on restart.
                    for items, personal in set(_edits(server, songs)):
                        _check_history(server, items, personal, start, index, mode)
