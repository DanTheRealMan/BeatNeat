"""A returned playlist entry owns one exact place, even across an interrupted request."""

import hashlib
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation import plex_playlist_operations as p


class Playlist:
    def __init__(self, tmp_path: Path, *, chain: bool = False, forward: bool = False):
        engine = create_engine("sqlite://")
        with engine.begin() as con:
            # The carry must also check that no arrangement is waiting on this playlist.
            con.exec_driver_sql(
                "CREATE TABLE plex_playlist_recipe_events(sequence INTEGER PRIMARY KEY, "
                "edit_id, event_index, event_type, server_scope, payload_document, occurred_at)"
            )
            con.exec_driver_sql(
                "CREATE TABLE plex_playlist_carry_events(sequence INTEGER PRIMARY KEY, "
                "carry_id, event_index, event_type, source_path, successor_path, playlist_key, "
                "payload_document, occurred_at, UNIQUE(carry_id,event_index))"
            )
        service = Mock(session_factory=sessionmaker(engine))
        service._run_plex_mutation.side_effect = lambda f, *args, **kw: f(*args, **kw)
        self.api = p.PlexPlaylistOperations(service)
        self.store = self.api._store()
        self.path = tmp_path / "a.mp3"
        if not self.path.exists():
            self.path.write_bytes(mpeg_frames(layer=3, frames=400, kbps=128))
        data = self.path.read_bytes()
        with engine.begin() as con:
            con.exec_driver_sql(
                "CREATE TABLE duplicate_recovery_events(sequence,operation_id,"
                "transaction_kind,event_type,payload_document)"
            )
            con.exec_driver_sql(
                "INSERT INTO duplicate_recovery_events VALUES (?,?,?,'COMPLETED',?)",
                [
                    (
                        1,
                        "b" * 32,
                        "duplicate_remove",
                        json.dumps(
                            {
                                "details": {
                                    "path": str(self.path),
                                    "size_bytes": len(data),
                                    "recovery_sha256": hashlib.sha256(data).hexdigest(),
                                }
                            }
                        ),
                    ),
                    (
                        2,
                        "c" * 32,
                        "duplicate_restore",
                        json.dumps(
                            {
                                "source_path": str(self.path),
                                "details": {"parent_operation_id": "b" * 32},
                            }
                        ),
                    ),
                ],
            )
        self.entries = [(30, "3") if chain else (20, "2"), (40, "4")]
        self.interrupt = ""
        self.adds = 0
        for i in range(1, 3 if chain else 2):
            path = tmp_path / ("a.mp3" if i == 1 else "b.mp3")
            membership = p.PlaylistMembership("9", "Mix", 10 * i, 1, str(i), None, (), (40,))
            self.store.append(
                p.NewPlexPlaylistCarryEvent(
                    str(i) * 32,
                    "CAPTURED",
                    "captured",
                    str(path),
                    "9",
                    str(tmp_path / ("b.mp3" if i == 1 else "c.mp3")),
                    {
                        "membership": membership.document(),
                        "operation_kind": "duplicates.recycle" if i == 1 else "filename.rename",
                    },
                )
            )
            if forward:
                self.entries[0] = (10, "1")
                return
            self.store.append(
                p.NewPlexPlaylistCarryEvent(
                    str(i) * 32,
                    "CARRIED",
                    "carried",
                    details={
                        "action": "replaced",
                        "new_playlist_item_id": 10 * (i + 1),
                        "new_rating_key": str(i + 1),
                        "verified": True,
                    },
                )
            )
        assert self.api.bring_back([self.path], run_id="a" * 32) == 1

    def status(self):
        return Mock(machine_identifier="server")

    def list_playlist_items(self, key):
        return tuple(p.PlexPlaylistItem(i, k, None, None, None, ()) for i, k in self.entries)

    def add_playlist_item(self, key, track, **kw):
        self.adds += 1
        self.entries.append((49 + self.adds, track))
        if self.interrupt == "add":
            raise p.PlexIntegrationError("interrupted")

    def move_playlist_item(self, key, item, *, after_item_id):
        if self.interrupt == "move":
            self.interrupt = ""
            raise p.PlexIntegrationError("interrupted")
        if self.interrupt == "ignored":
            return
        moving = next(pair for pair in self.entries if pair[0] == item)
        self.entries.remove(moving)
        offset = (
            0 if after_item_id is None else 1 + [i for i, k in self.entries].index(after_item_id)
        )
        self.entries.insert(offset, moving)

    def remove_playlist_item(self, key, item):
        self.entries = [(i, k) for i, k in self.entries if i != item]
        if self.interrupt == "remove":
            raise p.PlexIntegrationError("interrupted")

    def apply(self, carry_ids=None):
        return self.api._apply_locked(
            Mock(),
            self,
            Mock(),
            carry_ids=carry_ids,
            rating_keys_by_path={
                p.normalize_path(self.path): "1",
                p.normalize_path(self.path.with_name("b.mp3")): "2",
                p.normalize_path(self.path.with_name("five.mp3")): "5",
            },
            record_missing=False,
        )["counts"]


@pytest.mark.parametrize("cut", ["move", "remove", "ignored"])
def test_interrupted_return_reuses_its_add_and_verifies_the_place(tmp_path: Path, cut: str):
    playlist = Playlist(tmp_path)
    playlist.interrupt = cut
    assert playlist.apply()["failed"] == 1
    playlist.interrupt = ""
    assert playlist.apply()["carried"] == 1
    assert playlist.entries == [(50, "1"), (40, "4")]
    assert playlist.adds == 1
    (returned,) = playlist.store.captured(batch_id="a" * 32)
    assert returned.outcome["verified"] and returned.outcome["position"] == 1


def _expect_choice(mix, before):
    for _ in range(2):
        mix.api = p.PlexPlaylistOperations(mix.api._service)
        assert mix.apply()["carried"] == 0
        assert mix.entries == before
        (row,) = mix.api.recovery_rows()
        assert row["choices"] == ["restore", "leave"]
        assert row["unconfirmed_add"]


@pytest.mark.parametrize("when", ["before", "after", "no_edit"])
def test_file_undo_cannot_claim_a_personal_append(tmp_path, monkeypatch, when):
    mix = Playlist(tmp_path, forward=True)
    saved = mix.path.rename(tmp_path / "saved.mp3")
    add = Mock(side_effect=p.PlexIntegrationError("request did not reach Plex"))
    monkeypatch.setattr(mix, "add_playlist_item", add)
    assert mix.apply()["failed"] == 1
    assert add.call_args.args == ("9", "2")
    personal = (900, "2")
    if when == "before":
        mix.entries.append(personal)
    saved.rename(mix.path)
    assert mix.api.bring_back([mix.path], run_id="a" * 32) == 1
    if when == "after":
        mix.entries.append(personal)
    mix.api._service._run_plex_mutation.reset_mock()
    _expect_choice(mix, mix.entries.copy())
    mix.api._service._run_plex_mutation.assert_not_called()
    assert len(mix.store.open_carries()) == 2


def test_stand_in_follows_a_second_move(tmp_path: Path):
    playlist = Playlist(tmp_path, chain=True)
    assert playlist.apply()["carried"] == 1
    assert playlist.entries == [(50, "1"), (40, "4")]


def test_stand_in_moved_between_add_and_retry(tmp_path: Path):
    playlist = Playlist(tmp_path)
    playlist.interrupt = "move"
    assert playlist.apply()["failed"] == 1
    playlist.interrupt = ""
    playlist.entries[0] = (30, "3")
    chain = Playlist(tmp_path, chain=True)
    for event in chain.store.events("2" * 32):
        playlist.store.append(
            p.NewPlexPlaylistCarryEvent(
                event.carry_id,
                event.event_type,
                event.message,
                event.source_path,
                event.playlist_key,
                event.successor_path,
                event.details,
            )
        )
    assert playlist.apply()["carried"] == 1
    assert playlist.entries == [(50, "1"), (40, "4")]
    assert playlist.adds == 1


def test_changed_order_during_interruption_is_not_claimed_as_verified(tmp_path: Path):
    playlist = Playlist(tmp_path)
    playlist.interrupt = "move"
    playlist.apply()
    playlist.interrupt = ""
    playlist.entries.insert(1, (60, "6"))
    before = playlist.entries.copy()
    assert playlist.apply()["failed"] == 1
    assert playlist.entries == before
    assert playlist.adds == 1


def test_person_emptied_the_place(tmp_path: Path):
    playlist = Playlist(tmp_path)
    playlist.entries.pop(0)
    playlist.apply()
    assert playlist.entries == [(40, "4")]
    assert playlist.adds == 0


@pytest.fixture
def two_places(tmp_path, monkeypatch):
    playlist = Playlist(tmp_path)
    playlist.entries.insert(1, (30, "3"))
    five = tmp_path / "five.mp3"
    data = playlist.path.read_bytes()
    five.write_bytes(data)
    receipt = dict(path=str(five), size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
    receipts = p.restore_receipts
    monkeypatch.setattr(p, "restore_receipts", lambda *a: {**receipts(*a), str(five): receipt})
    membership = p.PlaylistMembership("9", "Mix", 30, 2, "3", None, (20,), (40,))
    playlist.store.append(
        p.NewPlexPlaylistCarryEvent(
            "5" * 32,
            "CAPTURED",
            "return",
            str(tmp_path / "three.mp3"),
            "9",
            str(five),
            {"membership": membership.document(), "restored": True, "replaces": True},
        )
    )
    return playlist


@pytest.mark.parametrize("cut", ["move", "add", "remove", "ignored"])
def test_an_interrupted_return_stops_only_its_playlist(two_places, cut):
    playlist = two_places
    playlist.interrupt = cut
    assert playlist.apply()["carried"] == 0
    assert playlist.adds == 1
    assert len(playlist.store.open_carries()) == 2
    (interrupted,) = (c for c in playlist.store.open_carries() if c.outcome.get("place"))
    playlist.interrupt = ""
    if cut == "add":
        assert "Retry" not in interrupted.message
        _expect_choice(playlist, [(20, "2"), (30, "3"), (40, "4"), (50, "1")])
        assert playlist.adds == 1 and len(playlist.store.open_carries()) == 2
        return
    assert "Retry" in interrupted.message
    assert playlist.apply()["carried"] == 2
    assert playlist.entries == [(50, "1"), (51, "5"), (40, "4")]
    assert playlist.adds == 2
    assert not playlist.store.open_carries()


def test_a_saved_place_precedes_even_an_earlier_song_on_retry(two_places):
    playlist = two_places
    first, second = playlist.store.open_carries()
    playlist.interrupt = "move"
    assert playlist.apply([second.carry_id])["failed"] == 1
    before = playlist.entries.copy()
    assert playlist.apply([first.carry_id])["carried"] == 0
    assert playlist.entries == before
    assert playlist.apply()["carried"] == 2
    assert playlist.entries == [(51, "1"), (50, "5"), (40, "4")]
    assert not playlist.store.open_carries()


def test_an_unverified_place_still_protects_the_order_on_retry(two_places):
    playlist = two_places
    first, _ = playlist.store.open_carries()
    playlist.interrupt = "move"
    playlist.apply([first.carry_id])
    playlist.entries.insert(0, playlist.entries.pop())  # a listener moved just the addition
    before = playlist.entries.copy()
    assert playlist.apply()["carried"] == 0
    assert playlist.entries == before
    assert playlist.adds == 1
    playlist.entries.append(playlist.entries.pop(0))
    assert playlist.apply()["carried"] == 2


def test_a_changed_restored_file_does_not_release_a_pending_place(two_places):
    playlist = two_places
    first, _ = playlist.store.open_carries()
    playlist.interrupt = "move"
    playlist.apply([first.carry_id])
    before = playlist.entries.copy()
    playlist.path.write_bytes(b"changed")
    for _ in range(2):
        assert playlist.apply()["carried"] == 0
        assert playlist.entries == before
        assert len(playlist.store.open_carries()) == 2


def test_a_missing_file_does_not_erase_an_interrupted_change(two_places, monkeypatch):
    from beatneat.automation import restored_songs_plex as restored

    mix = two_places
    mix.interrupt = "move"
    mix.apply()
    (pending,) = (c for c in mix.store.open_carries() if c.outcome.get("place"))
    before = mix.entries.copy()
    mix.path.rename(mix.path.with_name("moved.mp3"))
    watcher = restored.RestoredSongs(mix.api._service)
    roots = Mock()
    roots.return_value.list_roots.return_value = [Mock(path=mix.path.parent)]
    monkeypatch.setattr(restored, "RootRepository", roots)
    follower = Mock(gone=set())
    for _ in range(2):
        watcher._leave_gone([(str(mix.path), pending)], follower)
    assert mix.apply()["carried"] == 0
    assert mix.entries == before


def _lost_replacement(tmp_path, *, last=False, cut="remove"):
    mix = Playlist(tmp_path, forward=True)
    if last:
        mix.entries.reverse()
    saved = mix.path.rename(tmp_path / "saved.mp3")
    mix.interrupt = cut
    assert mix.apply()["failed"] == 1
    mix.interrupt = ""
    saved.rename(mix.path)
    assert mix.api.bring_back([mix.path], run_id="a" * 32) == 1
    assert mix.api.bring_back([mix.path], run_id="b" * 32) == 0
    return mix


@pytest.mark.parametrize("last", [False, True])
@pytest.mark.parametrize("retry", ["all", "return", "interrupted"])
def test_undo_after_plex_lost_the_replacement_reply(tmp_path, last, retry):
    mix = _lost_replacement(tmp_path, last=last)
    (forward,) = (c for c in mix.store.open_carries() if not c.restored)
    ids = None if retry == "all" else [p._return_id(forward)]
    if retry == "interrupted":
        mix.interrupt = "add"
        assert mix.apply(ids)["failed"] == 1
        mix.interrupt = ""
        _expect_choice(mix, mix.entries.copy())
        assert mix.store.carry(p._return_id(forward)).open
    else:
        assert mix.apply(ids)["carried"] == 1
        assert mix.apply()["carried"] == 0
        assert not mix.store.open_carries()
        expected = [(51, "1"), (40, "4")]
        assert mix.entries == (expected[::-1] if last else expected)
    assert mix.api.bring_back([mix.path], run_id="c" * 32) == 0
    assert mix.adds == 2
    settled = mix.store.carry(forward.carry_id)
    assert settled.outcome["verified"] and settled.outcome["new_playlist_item_id"] == 50


@pytest.mark.parametrize("change", ["order", "id", "key", "duplicate", "file"])
def test_undo_needs_exact_proof_of_the_interrupted_replacement(tmp_path, change):
    mix = _lost_replacement(tmp_path)
    if change == "order":
        mix.entries.reverse()
    elif change == "id":
        mix.entries[0] = (60, "2")
    elif change == "key":
        mix.entries[1] = (40, "3")
    elif change == "duplicate":
        mix.entries.append(mix.entries[0])
    elif change == "file":
        mix.path.write_bytes(b"changed")
    before = mix.entries.copy()
    for _ in range(2):
        assert mix.apply()["carried"] == 0
        assert mix.entries == before and mix.adds == 1
        assert len(mix.store.open_carries()) == 2


def test_returning_a_song_cannot_discard_a_pending_replacement(tmp_path):
    from dataclasses import replace

    mix = Playlist(tmp_path)
    mix.interrupt = "move"
    mix.apply()
    (pending,) = mix.store.open_carries()
    forward = replace(pending, restored=False, replaces=False)
    events = p._return_events(forward, mix.path, p._return_id(forward), "f" * 32)
    assert not any(e.event_type == "ABANDONED" for e in events)


@pytest.mark.parametrize("cut", ["move", "add"])
def test_a_different_playlist_can_still_change(two_places, monkeypatch, cut):
    mix = two_places
    other = Mock()
    other.entries = [(30, "3"), (40, "4")]
    other.interrupt = ""
    other.adds = 0
    for name in (
        "list_playlist_items",
        "add_playlist_item",
        "move_playlist_item",
        "remove_playlist_item",
    ):
        method = getattr(Playlist, name)
        monkeypatch.setattr(
            mix,
            name,
            lambda key, *a, f=method, **kw: f(other if key == "8" else mix, key, *a, **kw),
        )
    membership = p.PlaylistMembership("8", "Other", 30, 1, "3", None, (), (40,))
    mix.store.append(
        p.NewPlexPlaylistCarryEvent(
            "8" * 32,
            "CAPTURED",
            "return",
            "three.mp3",
            "8",
            str(mix.path.with_name("five.mp3")),
            {"membership": membership.document(), "restored": True, "replaces": True},
        )
    )
    mix.interrupt = cut
    assert mix.apply()["carried"] == 1
    assert other.entries == [(50, "5"), (40, "4")]
    assert mix.entries == [(20, "2"), (30, "3"), (40, "4"), (50, "1")]
