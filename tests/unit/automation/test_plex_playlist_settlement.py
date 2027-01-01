"""Exercise every request boundary, including the reads that prove an edit took effect."""

from datetime import UTC, datetime
from itertools import combinations
from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat.automation import plex_playlist_operations as p
from beatneat.automation import rename_user_data
from beatneat.db.plex_playlist_carry_repository import fold_carry

from .test_v0910_restore_places import Playlist


@pytest.fixture(autouse=True)
def no_unfinished_arrangements(monkeypatch):
    # These carry models store only carry events. The arrangement hold has its own
    # integration tests against the full schema in test_plex_playlist_hold.
    monkeypatch.setattr("beatneat.db.plex_arrange_journal.PlexArrangeJournal.waiting", lambda _: ())


class Crash(BaseException):
    pass


class Journal:
    """Persist only journal events between attempts, as on restart."""

    def __init__(self):
        self.rows = {}

    def append(self, event):
        events = self.rows.setdefault(event.carry_id, [])
        events.append(
            SimpleNamespace(
                carry_id=event.carry_id,
                event_type=event.event_type,
                details=event.details or {},
                occurred_at=NOW,
                source_path=event.source_path or events[0].source_path,
                message=event.message,
                playlist_key="9",
                successor_path=event.successor_path or events[-1].successor_path,
            )
        )

    def append_many(self, events):
        for event in events:
            self.append(event)

    def open_carries(self):
        return [row for events in self.rows.values() if (row := fold_carry(events)).open]

    def list_recent(self, *, limit, states):
        return [fold_carry(ev) for ev in self.rows.values() if ev[-1].event_type in states][:limit]

    def carries(self, ids):
        return [fold_carry(self.rows[i]) for i in ids if i in self.rows]

    def replacements(self, key):
        return [fold_carry(ev) for ev in self.rows.values() if ev[-1].event_type == "CARRIED"]


NOW = datetime.now(UTC)


class Server:
    def __init__(self, start, targets, mode, fault=None):
        self.items = list(start)
        self.fault = fault
        self.calls = 0
        self.next_id = 100
        self.add_in_flight = False
        self.personal = set()
        self.added = []
        self.write_calls = []
        self.journal = Journal()
        self.keys = {}
        for index in targets:
            item, key = start[index]
            source = f"old{key}.mp3"
            dest = f"new{key}.mp3"
            self.keys[p.normalize_path(Path(dest))] = str(20 + int(key))
            self.keys[p.normalize_path(Path(source))] = key
            membership = p.PlaylistMembership(
                "9",
                "Mix",
                item,
                index + 1,
                key,
                None,
                tuple(i for i, _ in reversed(start[:index])),
                tuple(i for i, _ in start[index + 1 :]),
            )
            self.journal.append(
                p.NewPlexPlaylistCarryEvent(
                    f"{item:032d}",
                    "CAPTURED",
                    "captured",
                    source,
                    "9",
                    dest,
                    {
                        "membership": membership.document(),
                        "batch_id": "batch",
                        "restored": mode == "return",
                        "replaces": mode == "return",
                        "operation_kind": "duplicates.recycle",
                    },
                )
            )
            if mode == "insert":
                self.items.remove(start[index])

    def undo(self):
        for row in self.journal.open_carries():
            self.journal.append_many(
                p._return_events(row, Path(row.source_path), p._return_id(row), "undo")
            )
        for events in list(self.journal.rows.values()):
            if events[-1].event_type == "CARRIED":
                row = fold_carry(events)
                self.journal.append_many(
                    p._return_events(row, Path(row.source_path), p._return_id(row), "undo")
                )

    def request(self, action):
        self.calls += 1
        if self.fault == (self.calls, "refused"):
            raise p.PlexIntegrationError("refused")
        result = action()
        if self.fault == (self.calls, "lost"):
            raise p.PlexIntegrationError("lost")
        if self.fault == (self.calls, "crash"):
            raise Crash()
        return result

    def status(self):
        return self.request(lambda: SimpleNamespace(machine_identifier="server"))

    def list_playlist_items(self, key):
        result = self.request(lambda: tuple(p.PlaylistEntry(i, k) for i, k in self.items))
        self.add_in_flight = False
        return result

    def person_adds(self, position, track):
        item = 900 + len(self.personal)
        self.personal.add(item)
        self.items.insert(position, (item, track))

    def add_playlist_item(self, key, track, **kwargs):
        self.write_calls.append(self.calls + 1)
        self.add_in_flight = True
        self.next_id += 1

        def append():
            self.added.append((self.next_id, track))
            self.items.append(self.added[-1])

        self.request(append)

    def move_playlist_item(self, key, item, *, after_item_id):
        assert item not in self.personal
        self.write_calls.append(self.calls + 1)

        def move():
            pair = next(pair for pair in self.items if pair[0] == item)
            self.items.remove(pair)
            pos = (
                0 if after_item_id is None else 1 + [i for i, _ in self.items].index(after_item_id)
            )
            self.items.insert(pos, pair)

        self.request(move)

    def remove_playlist_item(self, key, item):
        assert item not in self.personal
        self.write_calls.append(self.calls + 1)
        self.request(lambda: self.items.pop([i for i, _ in self.items].index(item)))

    def attempt(self):
        service = SimpleNamespace(
            session_factory=None, _run_plex_mutation=lambda f, *a, **kw: f(*a, **kw)
        )
        api = p.PlexPlaylistOperations(service)
        api._store = lambda: self.journal
        api._followed_playlists = lambda: []  # no settings here, so no nightly copies
        try:
            self.result = api._apply_locked(
                None, self, None, carry_ids=None, rating_keys_by_path=self.keys, record_missing=True
            )
        except (Crash, p.PlexIntegrationError):
            if not self.fault:
                raise
        return api


def layouts():
    for size in range(1, 6):
        for repeated in [None, *combinations(range(size), 2)]:
            start = [
                (i + 1, str(1 + (repeated[0] if repeated and i == repeated[1] else i)))
                for i in range(size)
            ]
            for count in (1, 2):
                for targets in combinations(range(size), count):
                    yield start, targets


@pytest.mark.parametrize("mode", ["replace", "return", "insert", "reverse"])
def test_all_request_boundaries(mode, monkeypatch):
    # This in-memory server has no concurrent arrangement.
    monkeypatch.setattr(p, "playlist_hold", lambda *args, **kwargs: None)
    monkeypatch.setattr(p, "_source_still_present", lambda row: False)
    monkeypatch.setattr(
        p, "restore_receipts", lambda _, paths: {path: {"ok": True} for path in paths}
    )
    monkeypatch.setattr(rename_user_data, "verified_restore", lambda proof: proof)
    cases = 0
    for start, targets in layouts():
        complete = Server(start, targets, mode)
        complete.attempt()
        wanted = [
            str(20 + int(k)) if n in targets and mode != "reverse" else k
            for n, (i, k) in enumerate(start)
        ]
        for cut in range(1, complete.calls + 1):
            for error in ("refused", "lost", "crash"):
                for edit in ("none", "add", "drop", "move"):
                    case = (start, targets, mode, cut, error, edit)
                    server = Server(start, targets, mode, (cut, error))
                    server.attempt()
                    interrupted_add = server.add_in_flight
                    writes = server.write_calls.copy()
                    server.fault = None
                    if mode == "reverse":
                        server.undo()
                    # Only a change already in flight has an order against which to detect drift.
                    pending = any(row.outcome.get("place") for row in server.journal.open_carries())
                    if edit != "none" and not pending:
                        continue
                    if edit == "add":
                        server.person_adds(0, "21")
                    if edit == "drop":
                        if not server.items:
                            continue
                        server.items.pop(0)
                    if edit == "move":
                        if len(server.items) < 2:
                            continue
                        server.items.append(server.items.pop(0))
                    before = server.items.copy()
                    for retry in range(3):
                        api = server.attempt()
                        rows = server.journal.open_carries()
                        if interrupted_add:
                            assert (
                                rows and server.write_calls == writes and server.items == before
                            ), case
                            (row,) = api.recovery_rows()
                            assert row["unconfirmed_add"] and row["choices"] == [
                                "restore",
                                "leave",
                            ], case
                            continue
                        if retry >= 1:
                            if rows:
                                assert edit != "none" and server.items == before, case
                                assert any(r.outcome.get("choice") for r in rows), case
                                (row,) = api.recovery_rows()
                                assert row["choices"] == ["restore", "leave"], case
                            else:
                                assert [k for _, k in server.items] == wanted, case
                                assert all(
                                    pair in server.items
                                    for n, pair in enumerate(start)
                                    if n not in targets
                                ), case
                            if edit == "add":
                                assert (900, "21") in server.items, case
                    cases += 1
    assert cases == (19_317 if mode == "insert" else 30_294)


def test_undo_before_removal_reverses_only_the_added_entry(tmp_path):
    from .test_v0910_restore_places import _lost_replacement

    mix = _lost_replacement(tmp_path, cut="move")
    assert mix.apply()["carried"] == 1
    assert mix.entries == [(10, "1"), (40, "4")]
    assert not mix.store.open_carries()


@pytest.mark.parametrize("edited", [False, True])
def test_reverse_loses_the_remove_reply_then_restarts(tmp_path, edited):
    from .test_v0910_restore_places import _lost_replacement

    mix = _lost_replacement(tmp_path, cut="move")
    mix.interrupt = "remove"
    assert mix.apply()["carried"] == 0
    assert mix.entries == [(10, "1"), (40, "4")]
    if edited:
        mix.entries.append((900, "2"))
    before = mix.entries.copy()
    mix.api = p.PlexPlaylistOperations(mix.api._service)
    mix.api._service._run_plex_mutation.reset_mock()
    counts = mix.apply()
    mix.api._service._run_plex_mutation.assert_not_called()
    assert mix.entries == before
    if edited:
        assert counts["carried"] == 0
        (row,) = mix.api.recovery_rows()
        assert row["choices"] == ["restore", "leave"]
    else:
        assert counts["carried"] == 1
        assert not mix.store.open_carries()


@pytest.mark.parametrize("committed", [False, True])
def test_restart_either_has_the_add_receipt_or_waits_for_a_choice(tmp_path, monkeypatch, committed):
    mix = Playlist(tmp_path)
    save = p.PlexPlaylistCarryStore.append

    def stop(store, event):
        place = (event.details or {}).get("place", {})
        if "added" in place:
            if committed:
                save(store, event)
            raise Crash
        return save(store, event)

    with monkeypatch.context() as patch:
        patch.setattr(p.PlexPlaylistCarryStore, "append", stop)
        with pytest.raises(Crash):
            mix.apply()
    assert mix.entries == [(20, "2"), (40, "4"), (50, "1")]
    (pending,) = mix.store.open_carries()
    place = pending.outcome["place"]
    mix.api = p.PlexPlaylistOperations(mix.api._service)
    if committed:
        assert place["added"] == 50 and "request" not in place
        assert mix.apply()["carried"] == 1
        assert mix.entries == [(50, "1"), (40, "4")]
    else:
        assert place["request"]["action"] == "add"
        before = mix.entries.copy()
        assert mix.apply()["carried"] == 0
        assert mix.entries == before
        assert mix.api.recovery_rows()[0]["unconfirmed_add"]
    assert mix.adds == 1


@pytest.mark.parametrize("choice", ["restore", "leave"])
@pytest.mark.parametrize("cut", ["move", "add"])
def test_settle_and_undo_after_an_outside_edit(tmp_path, choice, cut):
    mix = Playlist(tmp_path)
    mix.interrupt = cut
    mix.apply()
    mix.interrupt = ""
    mix.entries.insert(0, (60, "1"))
    old = mix.entries.copy()
    mix.apply()
    (row,) = mix.store.open_carries()
    assert row.outcome["choice"]
    assert row.outcome["place"]["before"] == [[20, "2"], [40, "4"]]
    mix.api._service._configured_plex.return_value = (None, mix, None)
    mix.api._service.writer_readiness = None
    mix.list_static_audio_playlists = lambda: [p.PlexPlaylist("9", "Mix", False)]
    args = {"carry_ids": [row.carry_id], "settle": choice}
    preview = mix.api.preview_run(**args)
    mix.api.execute_run(**args, confirmation_id=preview["confirmation_id"])
    assert not mix.store.open_carries()
    with pytest.raises(ValueError):
        mix.api.execute_run(**args, confirmation_id=preview["confirmation_id"])
    if choice == "leave":
        assert mix.entries == old
    else:
        assert mix.entries == [(20, "2"), (40, "4")]
        args["settle"] = "undo"
        preview = mix.api.preview_run(**args)
        mix.api.execute_run(**args, confirmation_id=preview["confirmation_id"])
        assert [k for _, k in mix.entries] == [k for _, k in old]
        assert not mix.store.open_carries()


def test_two_entries_of_the_same_moved_song_keep_both_places(monkeypatch):
    monkeypatch.setattr(p, "restore_receipts", lambda *_: {})
    # This in-memory server has no concurrent arrangement.
    monkeypatch.setattr(p, "playlist_hold", lambda *args, **kwargs: None)
    monkeypatch.setattr(p, "_source_still_present", lambda _: False)
    server = Server([(1, "1"), (2, "2"), (3, "1")], (0, 2), "replace")
    server.attempt()
    assert [key for _, key in server.items] == ["21", "2", "21"]


def test_persistent_refusal_stops_sending_the_same_request(tmp_path, monkeypatch):
    mix = Playlist(tmp_path)
    attempts = []

    def refuse(*args, **kwargs):
        attempts.append(args)
        raise p.PlexIntegrationError("refused")

    monkeypatch.setattr(mix, "move_playlist_item", refuse)
    for _ in range(4):
        mix.apply()
    assert len(attempts) == 2
    assert mix.api.recovery_rows()[0]["choices"] == ["restore", "leave"]
    assert mix.adds == 1


def test_large_orders_reopen_from_the_journal_and_bind_confirmation(tmp_path):
    mix = Playlist(tmp_path)
    mix.entries += [(n, str(n)) for n in range(1000, 5000)]
    before = mix.entries.copy()
    mix.interrupt = "move"
    mix.apply()
    (row,) = mix.store.open_carries()
    assert p.pairs(row.outcome["place"]["before"]) == before
    mix.api._service._configured_plex.return_value = (None, mix, None)
    mix.api._service.writer_readiness = None
    mix.list_static_audio_playlists = lambda: [p.PlexPlaylist("9", "Mix", False)]
    args = {"carry_ids": [row.carry_id], "settle": "restore"}
    preview = mix.api.preview_run(**args)
    mix.entries.insert(0, (6000, "1"))
    changed = mix.entries.copy()
    with pytest.raises(ValueError):
        mix.api.execute_run(**args, confirmation_id=preview["confirmation_id"])
    assert mix.entries == changed


def test_a_damaged_saved_copy_cannot_authorize_a_plex_request(tmp_path):
    mix = Playlist(tmp_path)
    with mix.api._service.session_factory.begin() as session:
        session.connection().exec_driver_sql(
            "CREATE TRIGGER damage AFTER INSERT ON plex_playlist_carry_events "
            "WHEN new.event_type='FAILED' BEGIN UPDATE plex_playlist_carry_events "
            "SET payload_document='{}' WHERE sequence=new.sequence; END"
        )
    original = mix.entries.copy()
    assert mix.apply()["failed"] == 1
    assert mix.entries == original and mix.adds == 0


def test_choosing_leave_closes_the_interrupted_change_and_its_return_offline(tmp_path):
    from .test_v0910_restore_places import _lost_replacement

    mix = _lost_replacement(tmp_path, cut="move")
    mix.entries.insert(0, (66, "2"))
    before = mix.entries.copy()
    mix.apply()
    (row,) = mix.api.recovery_rows()
    mix.api._service.writer_readiness = None
    mix.api._service._configured_plex.side_effect = AssertionError("unexpected Plex access")
    args = {"carry_ids": [row["carry_id"]], "settle": "leave"}
    preview = mix.api.preview_run(**args)
    mix.api.execute_run(**args, confirmation_id=preview["confirmation_id"])
    assert not mix.store.open_carries() and mix.entries == before


def test_a_manual_restore_and_its_undo_can_each_be_interrupted(tmp_path):
    mix = Playlist(tmp_path)
    mix.interrupt = "move"
    mix.apply()
    mix.entries = [(60, "3"), (40, "4"), (61, "3")]
    mix.api._service._configured_plex.return_value = (None, mix, None)
    mix.api._service.writer_readiness = None
    mix.list_static_audio_playlists = lambda: [p.PlexPlaylist("9", "Mix", False)]

    def choose(choice):
        (row,) = mix.api.recovery_rows()
        args = {"carry_ids": [row["carry_id"]], "settle": choice}
        preview = mix.api.preview_run(**args)
        mix.api.execute_run(**args, confirmation_id=preview["confirmation_id"])

    for action, songs in [("restore", ["2", "4"]), ("undo", ["3", "4", "3", "2"])]:
        mix.interrupt = "add"
        with pytest.raises(p.PlexIntegrationError):
            choose(action)
        before = mix.entries.copy()
        mix.interrupt = ""
        mix.apply()
        assert mix.entries == before
        # A new confirmation covers the whole live list, including the unknown append.
        # Its Undo must put that entry back as well.
        assert mix.api.recovery_rows()[0]["unconfirmed_add"]
        choose("restore")
        assert [key for _, key in mix.entries] == songs
        assert before[-1] not in mix.entries
    assert not mix.api.recovery_rows()


def test_recovery_never_writes_to_a_different_server(tmp_path):
    mix = Playlist(tmp_path)
    mix.interrupt = "move"
    mix.apply()
    before = mix.entries.copy()
    mix.status = lambda: SimpleNamespace(machine_identifier="other")
    mix.apply()
    mix.api._service._configured_plex.return_value = (None, mix, None)
    (row,) = mix.store.open_carries()
    with pytest.raises(ValueError):
        mix.api.preview_run(carry_ids=[row.carry_id], settle="restore")
    assert mix.entries == before
