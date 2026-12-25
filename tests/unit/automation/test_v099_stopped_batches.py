"""0.9.9: a batch that stopped with songs moved and their playlist still naming the old places.

Up to 0.9.8 the last song of an interrupted batch could wait for a person, and its group stopped
with the other songs under their new names. A later start settled the song and closed the group as
if all were well: the lines stayed broken and no Undo worked. The same happens in 0.9.9 when the
prepared copies can be proven at a later start only. Now the songs go back, or the group keeps its
entry in Needs you with an Undo that works. Synthetic songs, names and playlists only.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0746_artist_names import FakeArtistPlex, Mapper
from tests.unit.automation.test_v099_apply_crashes import (
    Change,
    Crash,
    _fresh,
    _left_copies,
    _require_it_works_again,
    _require_settled,
    _start_again,
    _wrong_lines,
    change,
    program_ends,
)

import beatneat.application.file_recovery as file_recovery
from beatneat.application.activity_feed import read_activity
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.media_server_settings import NavidromeConnection, NavidromePathMapping
from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.application.plex_integration import PlexClient
from beatneat.application.recovery_memo import RECOVERY_MEMO_FILE_NAME
from beatneat.config import UserSettings
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.plex_playlist_carry_repository import PlexPlaylistCarryStore
from beatneat.db.settings_repository import UserSettingsRepository

__all__ = ["_fresh", "change"]  # fixtures

GROUPS = pytest.mark.parametrize("change", ["artist_names", "album"], indirect=True)


def _stopped(change: Change, monkeypatch: pytest.MonkeyPatch, cut: str, song: int) -> str:
    """The program ended at ``cut``, and an older version then stopped the group for good."""

    with program_ends(monkeypatch, cut, song):
        change.write()
    with monkeypatch.context() as older:

        def refuse(*_args: Any, **_kwargs: Any) -> Any:
            raise CompanionFileError("An intent alone cannot identify the copy.")

        older.setattr(file_recovery, "unrecorded_playlist_stages", refuse)
        if song < len(change.songs):  # only the last one has the playlist
            unproven = file_recovery._IntentAssessment(not_promoted=False)
            older.setattr(file_recovery, "_assess_song_intent", lambda _event: unproven)
        _start_again(change)
    [group] = [item for item in _waiting(change) if item["category"] == "batch"]
    assert not all(path.is_file() for path in change.songs) and _wrong_lines(change.playlist)
    return str(group["operation_id"])


def _settled_song(change: Change, monkeypatch: pytest.MonkeyPatch, song: int = 3) -> str:
    """As :func:`_stopped`; then the waiting song is settled, so only its group is left."""

    group = _stopped(change, monkeypatch, "playlist_copies", song)
    [waiting] = [item for item in _waiting(change) if item["category"] == "file"]
    result = change.service.reconcile_recovery_attention([waiting["operation_id"]])
    assert result["reconciled"] == 1, result
    return group


def _waiting(change: Change) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = change.service.recovery_attention()["items"]
    return items


def _moved(change: Change) -> list[tuple[Path, Path]]:
    """Each song that has its new name: its old place and its new one."""

    factory = change.service.session_factory
    [head] = BulkFileTransactionEventStore(factory).list_attention(limit=10)
    found = []
    for member in head.payload["member_operation_ids"]:  # type: ignore[union-attr]
        events = FileTransactionEventStore(factory).load_transaction(member)
        if events and events[-1].event_type == "COMMITTED":
            found.append(
                (Path(str(events[-1].payload["source"])), Path(str(events[-1].payload["target"])))
            )
    return found


def _line(song: Path, folder: Path) -> str:
    return os.path.relpath(song, folder).replace(os.sep, "/")


def _correct_lines(change: Change, moved: list[tuple[Path, Path]]) -> None:
    lines = change.playlist.read_text(encoding="utf-8")
    folder = change.playlist.parent
    for old, new in moved:
        lines = lines.replace(_line(old, folder), _line(new, folder))
    change.playlist.write_bytes(lines.encode())


@GROUPS
@pytest.mark.parametrize(
    ("cut", "song"), [("playlist_copies", 3), ("song_copy", 3), ("song_copy", 2)]
)
def test_the_songs_of_an_older_stopped_group_go_back(
    change: Change, monkeypatch: pytest.MonkeyPatch, cut: str, song: int
) -> None:
    """Also when the song that changes the playlist never began: its plan says which one."""

    before = change.playlist.read_bytes()
    _stopped(change, monkeypatch, cut, song)
    _start_again(change)
    _require_settled(change)
    assert all(path.is_file() for path in change.songs)
    assert change.playlist.read_bytes() == before
    _require_it_works_again(change, before)


@GROUPS
@pytest.mark.parametrize("reason", ["another_file", "backup_away"])
def test_a_group_whose_copies_are_proven_later_goes_back(
    change: Change, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, reason: str
) -> None:
    """0.9.9 itself: the first starts can't prove the prepared copies, the next one can.

    Started as the program does: a start skips what an earlier one judged while nothing that
    judgment read has changed."""

    before = change.playlist.read_bytes()
    memo = tmp_path / RECOVERY_MEMO_FILE_NAME
    with program_ends(monkeypatch, "playlist_copies", len(change.songs)):
        change.write()
    away: list[tuple[Path, Path]] = []
    if reason == "another_file":
        copy = next(path for path in change.root.rglob("*") if path.suffix == ".part")
        copy.write_bytes(b"#EXTM3U\r\nanother file\r\n")
    else:
        backups = [path for path in tmp_path.rglob("playlists/*") if path.is_file()]
        assert backups
        away = [(path, path.rename(tmp_path / path.name)) for path in backups]
    starts = [_start_again(change, memo) for _start in range(3)]
    assert {item["category"] for item in _waiting(change)} == {"batch", "file"}
    assert starts[-1].judgments_remembered == 1 and starts[-1].judged == 0
    if reason == "another_file":
        copy.unlink()
    for place, now in away:
        now.rename(place)
    assert _start_again(change, memo).judgments_remembered == 0
    _require_settled(change)
    assert change.playlist.read_bytes() == before and all(p.is_file() for p in change.songs)


def _connect(change: Change, **values: Any) -> UserSettings:
    """Save settings with a media server; no address in them answers."""

    with change.service.session_factory() as session:
        repository = UserSettingsRepository(session)
        settings = repository.load().model_copy(update=values)
        repository.save(settings)
        session.commit()
    return settings


def _navidrome(change: Change) -> NavidromeConnection:
    return NavidromeConnection(
        enabled=True,
        url="http://127.0.0.1:9",
        mappings=(NavidromePathMapping(local_root=str(change.root), library_id=1),),
    )


@GROUPS
@pytest.mark.parametrize("server", ["Plex", "Navidrome"])
def test_a_group_a_media_server_may_know_waits_for_its_undo(
    change: Change, monkeypatch: pytest.MonkeyPatch, server: str
) -> None:
    """Plex may have read the new names meanwhile. A start can't ask it, and without asking the
    songs would lose their plays, ratings and playlist places. The Undo takes these along."""

    before = change.playlist.read_bytes()
    group = _settled_song(change, monkeypatch)
    moved = _moved(change)
    if server == "Plex":
        _connect(change, plex_enabled=True)
    else:
        _connect(change, media_server_navidrome=_navidrome(change))
    for _start in range(2):
        _start_again(change)
    assert all(new.is_file() and not old.exists() for old, new in moved)
    assert change.playlist.read_bytes() == before
    [item] = _waiting(change)
    assert item["operation_id"] == group and "reconcile_inventory" not in item["resolution_options"]
    entries = read_activity(change.service.session_factory, limit=20).entries
    [row] = [entry for entry in entries if entry.batch_undo_operation_id == group]
    assert row.batch_undo_blocked is None
    for text in (item["detail"], row.detail):
        assert f"Undo the batch in Activity while {server} is running" in text
        assert "“Mix.m3u8”" in text and "at its next start" not in text
    # Without the server nothing is lost any more: the next start puts the songs back.
    _connect(change, plex_enabled=False, media_server_navidrome=NavidromeConnection())
    [item] = _waiting(change)
    assert "puts the songs back at its next start" in item["detail"]
    _start_again(change)
    _require_settled(change)
    assert change.playlist.read_bytes() == before and all(p.is_file() for p in change.songs)


@pytest.mark.parametrize("change", ["artist_names"], indirect=True)
def test_a_group_goes_back_when_nothing_follows_the_songs_in_plex(
    change: Change, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both settings that take Plex history along are off, so the Undo would do no more."""

    before = change.playlist.read_bytes()
    _settled_song(change, monkeypatch)
    _connect(
        change, plex_enabled=True, plex_playlist_carry=False, plex_rename_user_data_carry="off"
    )
    _start_again(change)
    _require_settled(change)
    assert change.playlist.read_bytes() == before


@pytest.mark.parametrize("change", ["artist_names"], indirect=True)
def test_the_undo_keeps_the_places_in_plex_playlists(
    change: Change, monkeypatch: pytest.MonkeyPatch
) -> None:
    group = _settled_song(change, monkeypatch)
    moved = _moved(change)
    plex = FakeArtistPlex()
    plex.artist("1", "North/South")
    plex.album("2", "1", "Tides")
    mapper = Mapper(change.root)
    for number, (_old, new) in enumerate(moved):
        plex.track(str(10 + number), "2", mapper.to_plex(new))
    plex.playlist("900", "Road", ["10", "11"])
    settings = _connect(
        change,
        plex_enabled=True,
        plex_library_key="1",
        plex_credential_ref="keyring:synthetic",
        plex_windows_root=str(change.root),
        plex_server_root="/music",
    )
    client = PlexClient("http://127.0.0.1:32400", transport=plex)
    monkeypatch.setattr(
        change.service, "_configured_plex", lambda **_kwargs: (settings, client, mapper)
    )
    _start_again(change)
    assert plex.requests == []  # a start never waits for Plex
    assert all(new.is_file() for _old, new in moved)
    plan = change.service.preview_stopped_batch_undo(group)
    done = change.service.execute_stopped_batch_undo(group, plan["confirmation_id"])
    assert done["undone_count"] == 2, done
    _require_settled(change)
    open_places = PlexPlaylistCarryStore(change.service.session_factory).open_carries()
    assert {Path(str(place.successor_path)) for place in open_places} == {old for old, _ in moved}


@GROUPS
def test_a_start_that_ends_part_way_is_finished_by_the_next(
    change: Change, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = change.playlist.read_bytes()
    _stopped(change, monkeypatch, "playlist_copies", 3)
    undo = MetadataMutationExecutor.undo
    count = {"undone": 0}

    def one(self: MetadataMutationExecutor, *args: Any, **kwargs: Any) -> Any:
        undo(self, *args, **kwargs)
        count["undone"] += 1
        raise Crash

    with monkeypatch.context() as scoped:
        scoped.setattr(MetadataMutationExecutor, "undo", one)
        with pytest.raises(Crash):
            _start_again(change)
    assert count["undone"] == 1
    _start_again(change)
    _require_settled(change)
    assert change.playlist.read_bytes() == before and all(p.is_file() for p in change.songs)


@GROUPS
def test_an_edited_playlist_keeps_its_new_line_when_the_songs_go_back(
    change: Change, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = change.playlist.read_bytes()
    _stopped(change, monkeypatch, "playlist_copies", 3)
    change.playlist.write_bytes(before + b"\r\n#A note of mine")
    _start_again(change)
    assert _wrong_lines(change.playlist) == [] and all(p.is_file() for p in change.songs)
    assert change.playlist.read_bytes() == before + b"\r\n#A note of mine"
    assert [item["category"] for item in _waiting(change)].count("batch") == 0


@GROUPS
@pytest.mark.parametrize("since", ["corrected", "removed", "deleted"])
@pytest.mark.parametrize("how", ["start", "reconcile"])
def test_a_group_whose_playlist_is_right_is_closed(
    change: Change, monkeypatch: pytest.MonkeyPatch, since: str, how: str
) -> None:
    """Someone corrected the lines, took the songs out or deleted the playlist: the songs keep
    their new names, since nothing names the old ones any more."""

    group = _settled_song(change, monkeypatch)
    moved = _moved(change)
    if since == "corrected":
        _correct_lines(change, moved)
    elif since == "removed":
        keep = _line(change.songs[-1], change.playlist.parent)
        change.playlist.write_bytes(f"#EXTM3U\r\n{keep}\r\n".encode())
    else:
        change.playlist.unlink()
    if how == "start":
        _start_again(change)
    else:
        result = change.service.reconcile_recovery_attention([group])
        assert (
            result["reconciled"] == 1 and "No playlist names a song" in result["items"][0]["detail"]
        )
    assert _waiting(change) == []
    assert all(new.is_file() and not old.exists() for old, new in moved)
    assert since == "deleted" or _wrong_lines(change.playlist) == []


def _song_changed(change: Change, moved: list[tuple[Path, Path]]) -> Callable[[], object]:
    whole = moved[0][1].read_bytes()
    moved[0][1].write_bytes(whole + b"mine")
    return lambda: moved[0][1].write_bytes(whole)


def _song_moved_away(change: Change, moved: list[tuple[Path, Path]]) -> Callable[[], object]:
    mine = change.root / "Moved by me.mp3"
    moved[0][1].rename(mine)
    return lambda: mine.rename(moved[0][1])


def _old_name_taken(change: Change, moved: list[tuple[Path, Path]]) -> Callable[[], object]:
    moved[0][0].write_bytes(b"another file")
    return moved[0][0].unlink


def _one_line_corrected(change: Change, moved: list[tuple[Path, Path]]) -> Callable[[], object]:
    before = change.playlist.read_bytes()
    _correct_lines(change, moved[:1])
    return lambda: change.playlist.write_bytes(before)


def _playlist_unreadable(change: Change, moved: list[tuple[Path, Path]]) -> Callable[[], object]:
    before = change.playlist.read_bytes()
    change.playlist.write_bytes(b"\xff\xfe\x00")
    return lambda: change.playlist.write_bytes(before)


@GROUPS
@pytest.mark.parametrize(
    "since",
    [_song_changed, _song_moved_away, _old_name_taken, _one_line_corrected, _playlist_unreadable],
)
def test_a_group_that_cannot_go_back_keeps_its_entry(
    change: Change,
    monkeypatch: pytest.MonkeyPatch,
    since: Callable[[Change, list[tuple[Path, Path]]], Callable[[], object]],
) -> None:
    """No song goes back alone, the entry stays, and once the cause is gone the start finishes."""

    before = change.playlist.read_bytes()
    group = _settled_song(change, monkeypatch)
    moved = _moved(change)
    assert len(moved) == 2
    repair = since(change, moved)
    files = {path: path.read_bytes() for path in change.root.rglob("*.mp3")}
    _start_again(change)
    assert {path: path.read_bytes() for path in change.root.rglob("*.mp3")} == files
    [item] = _waiting(change)
    assert item["operation_id"] == group and "“Mix.m3u8”" in item["detail"]
    assert "reconcile_inventory" not in item["resolution_options"]
    blocked = change.service.reconcile_recovery_attention([group])
    assert blocked["blocked"] == 1 and "“Mix.m3u8”" in blocked["items"][0]["detail"]
    repair()
    _start_again(change)
    _require_settled(change)
    assert change.playlist.read_bytes() == before and all(p.is_file() for p in change.songs)


@GROUPS
def test_the_undo_of_the_group_works(change: Change, monkeypatch: pytest.MonkeyPatch) -> None:
    before = change.playlist.read_bytes()
    group = _settled_song(change, monkeypatch)
    entries = read_activity(change.service.session_factory, limit=20).entries
    [row] = [entry for entry in entries if entry.batch_undo_operation_id == group]
    assert row.batch_undo_blocked is None and "“Mix.m3u8”" in row.detail
    plan = change.service.preview_stopped_batch_undo(group)
    assert plan["offered"] and plan["file_count"] == 2, plan
    done = change.service.execute_stopped_batch_undo(group, plan["confirmation_id"])
    assert done["undone_count"] == 2, done
    _require_settled(change)
    assert change.playlist.read_bytes() == before and all(p.is_file() for p in change.songs)
    again = change.service.preview_stopped_batch_undo(group)
    assert not again["offered"] and "already put back" in again["reason"]
    entries = read_activity(change.service.session_factory, limit=20).entries
    assert not any(entry.batch_undo_operation_id == group for entry in entries)
    _require_it_works_again(change, before)


@GROUPS
def test_a_song_the_undo_leaves_keeps_the_group_waiting(
    change: Change, monkeypatch: pytest.MonkeyPatch
) -> None:
    group = _settled_song(change, monkeypatch)
    moved = _moved(change)
    _song_changed(change, moved)
    plan = change.service.preview_stopped_batch_undo(group)
    assert (plan["file_count"], plan["changed_count"]) == (2, 1)
    done = change.service.execute_stopped_batch_undo(group, plan["confirmation_id"])
    assert (done["undone_count"], done["refused_count"]) == (1, 1), done
    assert moved[1][0].is_file() and moved[0][1].is_file()
    assert [item["operation_id"] for item in _waiting(change)] == [group]
    _start_again(change)
    assert [item["operation_id"] for item in _waiting(change)] == [group]
    _correct_lines(change, moved[:1])
    _start_again(change)
    assert _waiting(change) == [] and _wrong_lines(change.playlist) == []


@GROUPS
def test_the_undo_is_refused_while_a_line_names_a_new_place(
    change: Change, monkeypatch: pytest.MonkeyPatch
) -> None:
    group = _settled_song(change, monkeypatch)
    plan = change.service.preview_stopped_batch_undo(group)
    _one_line_corrected(change, _moved(change))
    refused = change.service.preview_stopped_batch_undo(group)
    assert not refused["offered"] and "“Mix.m3u8” already names" in refused["reason"]
    with pytest.raises(ValueError, match="already names"):
        change.service.execute_stopped_batch_undo(group, plan["confirmation_id"])
    assert _left_copies(change.root) == []
