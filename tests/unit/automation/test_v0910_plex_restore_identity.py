"""Synthetic Plex paths and independent item tags on one listener history."""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from tests.unit.automation.test_v0910_restore_queue import _shared_item

from beatneat.application.plex_integration import PlexPathMapper, PlexTrack
from beatneat.automation import rename_user_data as rename
from beatneat.automation import restored_songs_plex as restore
from beatneat.automation.duplicate_user_data_operations import (
    DuplicateUserDataOperations,
    _key,
    _rating_keys,
)
from beatneat.domain.plex_user_data import PlexUserData


@pytest.mark.parametrize(("one", "two"), [("Don't", "Don\u2019t"), ("a-b", "a\u2013b")])
def test_exact_twins_and_ambiguous_aliases(tmp_path, one, two):
    paths = [str(tmp_path / f"{name}.mp3") for name in (one, two)]
    mapper = SimpleNamespace(to_plex=lambda path: "/music/" + Path(path).name)
    a, b = map(mapper.to_plex, paths)
    first = PlexTrack("1", a, one, None, None, None, False, matched_path=a)
    second = replace(first, rating_key="2", file_path=b, matched_path=b)
    client = Mock()
    client.list_tracks_for_paths.return_value = [second, first]
    assert _rating_keys(client, mapper, "1", paths) == {_key(paths[0]): "1", _key(paths[1]): "2"}
    client.list_tracks_for_paths.return_value = [first]
    ambiguous = set()
    assert _rating_keys(client, mapper, "1", paths, batch_size=1, ambiguous=ambiguous) == {
        _key(paths[0]): "1"
    }
    assert ambiguous == {b}
    client.list_tracks_for_paths.return_value = [first, replace(first, rating_key="3")]
    assert not _rating_keys(client, mapper, "1", paths)
    client.list_tracks_for_paths.return_value = [replace(second, matched_path=None)]
    mapped = PlexPathMapper(str(tmp_path), "/music")
    Path(paths[0]).touch()
    assert _rating_keys(client, mapped, "1", paths[:1]) == {_key(paths[0]): "2"}
    Path(paths[1]).touch()
    assert not _rating_keys(client, mapped, "1", paths[:1])
    mapper.to_plex = lambda path: a
    assert not _rating_keys(client, mapper, "1", paths)


@pytest.mark.parametrize("mirror, tags", [(True, True), (False, True), (True, False)])
def test_one_history_two_items(tmp_path, monkeypatch, mirror, tags):
    # Both paths have passed the restore receipt check. Only the Plex side varies here.
    monkeypatch.setattr(rename, "matches_restore", lambda *_: True)
    now = datetime.now(UTC)
    guid = "plex://track/common"
    keys = ("1", "2")
    current = {k: PlexUserData.of(rating_key=k, guid=guid) for k in keys}
    entries = []
    for k in keys:
        path = str(tmp_path / f"{k}.mp3")
        held = replace(
            current[k], user_rating=8, view_count=5, tags={"label": (k,)} if tags else {}
        )
        entries.append(
            rename.JournalEntry(
                k * 32,
                "restore",
                path,
                "MOVED",
                "",
                now,
                now,
                {"restored": True, "sources": [{"path": path, "plex": held.document()}]},
                {"successor_path": path},
                2,
            )
        )

    def rate(key, rating):
        for k in keys if mirror else (key,):
            current[k] = replace(current[k], user_rating=rating)

    def play(key):
        for k in keys if mirror else (key,):
            current[k] = replace(current[k], view_count=current[k].view_count + 1)

    def tag(library, key, kind, values, **options):
        current[key] = replace(current[key], tags={kind: tuple(values)})

    client = Mock()
    client.read_user_data.side_effect = lambda wanted: [current[k] for k in wanted]
    client.rate_item.side_effect = rate
    client.scrobble_item.side_effect = play
    client.add_item_tags.side_effect = tag
    service = Mock()
    service._configured_plex.return_value = (SimpleNamespace(plex_library_key="1"), client, None)
    service._run_plex_mutation.side_effect = lambda f, *a, **kw: f(*a, **kw)
    service._duplicate_user_data.return_value = DuplicateUserDataOperations(service)
    ops = rename.RenameUserDataOperations(service)
    ops._plex = service._configured_plex
    journal = Mock()
    journal.entries.return_value = entries
    ops._journal = lambda: journal
    result = ops._carry(
        entries,
        {_key(e.scope): k for e, k in zip(entries, keys, strict=True)},
        look_up=False,
        check_setting=False,
    )
    assert client.scrobble_item.call_count == 5
    assert client.rate_item.call_count == 1
    if tags:
        assert [current[k].tags["label"] for k in keys] == [("1",), ("2",)]
    else:
        client.add_item_tags.assert_not_called()
    if mirror:
        assert [item.view_count for item in current.values()] == [5, 5]
        assert result["counts"] == ({"CARRIED": 2} if tags else {"CARRIED": 1, "NOT_NEEDED": 1})
    else:
        assert result["status"] == "partial"
        assert result["counts"].get("PARTIAL")


def test_one_history_across_lookup_batches(monkeypatch):
    songs, client, paths = _shared_item([2, 5], 0, monkeypatch)
    monkeypatch.setattr(restore, "_CHUNK", 1)
    tracks = {
        str(p): PlexTrack(str(i), str(p), None, None, None, None, False, matched_path=str(p))
        for i, p in enumerate(paths, 1)
    }
    client.list_tracks_for_paths.side_effect = lambda _, path_titles, **kw: [
        tracks[path] for path in path_titles
    ]
    client.read_user_data.side_effect = lambda keys: [
        replace(client.current, rating_key=key) for key in keys
    ]
    assert not songs._give("a" * 32, paths, lambda: False)
    assert client.current.view_count == 5
    assert client.rate_item.call_count == 1
    receipts = songs._journal.run_entries("a" * 32)
    assert sorted(item.state for item in receipts) == ["CARRIED", "NOT_NEEDED"]
    assert sum(e.outcome.get("applied", {}).get("plays_added", 0) for e in receipts) == 5
