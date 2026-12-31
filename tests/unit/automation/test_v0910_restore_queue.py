"""The restore follower must see every song, including after a restart."""

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from beatneat.automation import plex_playlist_operations as playlists
from beatneat.automation import rename_user_data as history
from beatneat.automation.duplicate_user_data_operations import DuplicateUserDataOperations
from beatneat.automation.restored_songs_plex import RESTORED_VALUES, RestoredSongs
from beatneat.db.plex_playlist_carry_repository import PlexPlaylistCarryStore
from beatneat.db.plex_repair_journal import RENAME_USER_DATA_SPEC, RepairJournal


def _songs(count: int) -> RestoredSongs:
    engine = create_engine("sqlite://")
    with engine.begin() as con:
        con.exec_driver_sql(
            "CREATE TABLE rename_user_data_events(sequence INTEGER PRIMARY KEY, carry_id, "
            "event_index, event_type, run_id, source_path, payload_document, occurred_at, "
            "UNIQUE(carry_id,event_index))"
        )
        con.exec_driver_sql(
            "CREATE TABLE plex_playlist_carry_events(carry_id,event_index,"
            "event_type,payload_document)"
        )
        rows = []
        now = datetime.now(UTC).isoformat()
        for index in range(count):
            own = index >= 5000
            path = f"song-{index}.mp3"
            for n, (kind, details) in enumerate(
                [("STARTED", {"restored": own}), ("MOVED", {"successor_path": path})], 1
            ):
                rows.append(
                    (
                        len(rows) + 1,
                        f"{index:032x}",
                        n,
                        kind,
                        ("1" if own else "2") * 32,
                        path,
                        json.dumps({"details": details}),
                        now,
                    )
                )
        if rows:
            con.exec_driver_sql(
                "INSERT INTO rename_user_data_events VALUES (?,?,?,?,?,?,?,?)", rows
            )
    service = Mock(session_factory=sessionmaker(engine))
    service._rename_user_data.return_value._journal.return_value = RepairJournal(
        service.session_factory, RENAME_USER_DATA_SPEC
    )
    songs = RestoredSongs(service)
    songs._activity = Mock()
    songs._playlists = Mock()
    songs._playlists.open_carries.return_value = ()
    songs._playlists.captured.return_value = ()
    songs._playlists.carries.return_value = ()
    return songs


def test_restores_after_five_thousand_unrelated_heads_and_past_the_next_page() -> None:
    songs = _songs(10001)
    assert len(songs._runs().get("1" * 32, [])) == 5001


def test_activity_follows_the_restore_run_even_when_the_text_changes() -> None:
    songs = _songs(5001)
    songs._activity.unfinished.return_value = [
        Mock(operation_id="1" * 32, message="Estrellas y reproducciones de canciones restauradas"),
        Mock(operation_id="2" * 32, message=RESTORED_VALUES + " copied into another run"),
        Mock(operation_id="3" * 32, message=RESTORED_VALUES + " started"),
    ]
    assert set(songs._rows()) == {"1" * 32, "3" * 32}


def test_return_checks_are_batched(tmp_path: Path) -> None:
    engine = create_engine("sqlite://")
    with engine.begin() as con:
        con.exec_driver_sql("CREATE TABLE plex_playlist_carry_events(carry_id,event_index)")
    queries = []
    event.listen(engine, "before_cursor_execute", lambda *args: queries.append(args[2]))
    api = playlists.PlexPlaylistOperations(Mock())
    api._service.session_factory = sessionmaker(engine)
    with engine.begin() as con:
        con.exec_driver_sql(
            "CREATE TABLE duplicate_recovery_events(sequence,operation_id,"
            "transaction_kind,event_type,payload_document)"
        )
    queries.clear()
    store = PlexPlaylistCarryStore(sessionmaker(engine))
    api._store = Mock(return_value=store)
    api._append = Mock()
    paths = [tmp_path / f"{i}.mp3" for i in range(1001)]
    now = datetime.now(UTC)
    membership = playlists.PlaylistMembership("1", "Music", 1, 1, "1", None, (), ())
    store.captured = Mock(
        return_value=[
            playlists.PlexPlaylistCarry(
                f"{i:032x}",
                "CARRIED",
                str(path),
                "copy.mp3",
                "1",
                membership,
                "duplicates.recycle",
                "",
                now,
                now,
                0,
                {"action": "already_present"},
                2,
            )
            for i, path in enumerate(paths)
        ]
    )
    assert api.bring_back(paths, run_id="c" * 32) == len(paths)
    assert len(queries) <= 3


@pytest.mark.parametrize(
    ("plays", "initial", "expected", "status"),
    [
        ([5, 5], 0, 5, "shown"),
        ([5, 9], 0, 9, "shown"),
        ([5], 3, 3, "shown"),
        ([1001], 0, 1000, "incomplete"),
        ([5] * 51, 0, 5, "shown"),
    ],
)
def test_one_plex_item_has_one_history(
    plays: list[int], initial: int, expected: int, status: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    songs, client, paths = _shared_item(plays, initial, monkeypatch)
    assert songs._give("a" * 32, paths, lambda: False) == []
    assert client.current.view_count == expected
    assert client.rate_item.call_count == 1
    assert songs._answer("a" * 32, paths, [])["status"] == status
    receipts = songs._journal.run_entries("a" * 32)
    assert (
        sum(e.outcome.get("applied", {}).get("plays_added", 0) for e in receipts)
        == expected - initial
    )
    if status == "incomplete":
        assert receipts[0].state == "PARTIAL"


def _shared_item(plays: list[int], initial: int, monkeypatch: pytest.MonkeyPatch):
    songs = _songs(0)
    service = songs._service
    settings = service._settings.return_value
    settings.plex_playlist_carry = False
    settings.plex_library_key = "1"
    service._rename_user_data.return_value = history.RenameUserDataOperations(service)
    service._duplicate_user_data.return_value = DuplicateUserDataOperations(service)
    service._run_plex_mutation.side_effect = lambda f, *args, **kw: f(*args, **kw)
    client = Mock()
    client.current = history.PlexUserData.of(
        rating_key="100", guid="plex://track/example", view_count=initial
    )
    client.read_user_data.side_effect = lambda keys: [client.current]

    def rate(key, value):
        client.current = replace(client.current, user_rating=value)

    def play(key):
        client.current = replace(client.current, view_count=client.current.view_count + 1)

    client.rate_item.side_effect = rate
    client.scrobble_item.side_effect = play
    mapper = Mock()
    mapper.to_plex.side_effect = str
    service._configured_plex.return_value = settings, client, mapper
    monkeypatch.setattr(history, "matches_restore", lambda *_: True)
    paths = []
    for i, count in enumerate(plays):
        path = f"song-{i}.mp3"
        paths.append(Path(path))
        held = history.PlexUserData.of(
            rating_key=str(i + 1), guid="plex://track/example", view_count=count, user_rating=8
        )
        for kind, details in [
            ("STARTED", {"restored": True, "sources": [{"path": path, "plex": held.document()}]}),
            ("MOVED", {"successor_path": path}),
        ]:
            songs._journal.append(
                history.NewJournalEvent(f"{i:032x}", kind, "a" * 32, path, "test", details)
            )
    client.list_tracks_for_paths.return_value = [
        Mock(rating_key="100", file_paths=list(map(str, paths)))
    ]
    return songs, client, paths


def test_crash_after_send_preserves_undo_and_never_repeats_plays(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    songs, client, paths = _shared_item([5], 0, monkeypatch)
    with monkeypatch.context() as patch:

        def crash(*args, **kw):
            raise InterruptedError

        patch.setattr(history.RenameUserDataOperations, "_finish", crash)
        with pytest.raises(InterruptedError):
            songs._give("a" * 32, paths, lambda: False)
    songs._give("a" * 32, paths, lambda: False)
    assert client.scrobble_item.call_count == 5
    (entry,) = songs._journal.run_entries("a" * 32)
    assert entry.outcome["applied"]["plays_added"] == 5
    assert entry.outcome["applied"]["rating"] == {"before": None, "after": 8}
