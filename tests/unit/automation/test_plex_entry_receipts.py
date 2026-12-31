"""Only a journalled Add can give a writer authority over a new entry."""

from dataclasses import replace

import pytest
from tests.unit.automation.test_m3u_playlists import PlexIntegrationError, PlexPlaylistItem
from tests.unit.automation.test_m3u_playlists import case as _case
from tests.unit.automation.test_plex_playlist_recipes import (
    UTC,
    InventoryRecordModel,
    PlexPathMapper,
    PlexPlaylistRecipes,
    PlexTrack,
    datetime,
    insert,
    normalize_path,
)
from tests.unit.automation.test_plex_playlist_recipes import playlist_fixture as _playlist_fixture
from tests.unit.automation.test_plex_playlist_repeats import _prepare, _verify
from tests.unit.automation.test_plex_playlist_repeats import repeat_case as _repeat_case
from tests.unit.automation.test_v0789_playlist_repair import PlexClient, _past_removal
from tests.unit.automation.test_v0789_playlist_repair import library as _library

case = _case
library = _library
repeat_case = _repeat_case
playlist_fixture = _playlist_fixture


def test_import(case, monkeypatch):
    from beatneat.automation.playlist_settlements import PlaylistSettlements

    c = case.client
    pending = PlaylistSettlements(case.service)

    def failed(*a, **kw):
        raise PlexIntegrationError("offline")

    def refused(*a, **kw):
        mp.setattr(c, "list_playlist_items", failed)
        mp.setattr(c, "playlist_item_page", failed)
        failed()

    with monkeypatch.context() as mp:
        mp.setattr(c, "add_playlist_items", refused)
        r = case.ops.execute(case.ops.preview(path=str(case.source))["confirmation_id"])
    assert r["status"] == "interrupted" and not c.items
    change = r["change_id"]
    saved = case.ops.journal.entry(change).outcome
    assert saved["tracks"] == 0 and saved["adding"] == ["46", "45"]
    assert "77" in pending.blocked(c.machine, c.server_url)
    c.items.append(PlexPlaylistItem(900, "46", "guid-46", "Song", None, (c.rows["46"],)))
    c.created = replace(c.created, count=1, digest="1")
    assert case.ops.undo(change)["kept_other_entries"]
    assert c.created and [i.playlist_item_id for i in c.items] == [900]
    assert "77" not in pending.blocked(c.machine, c.server_url)


def test_recipe(playlist_fixture, monkeypatch):
    service, c, settings, ids, _ = playlist_fixture
    settings.plex_playlist_refresh_existing = True
    c.lists["9"] = ("Personal", [c._item("101")])
    ops = PlexPlaylistRecipes(service)
    recipe = ops.save({"name": "Refresh", "track_ids": [ids[1]], "playlist_key": "9"})["recipe_id"]
    preview = ops.preview(recipe)
    c.failure = True
    with pytest.raises(ValueError, match="interrupted"):
        ops.execute(recipe, preview["confirmation_id"])
    change = ops.listing()["changes"][0]
    assert change["state"] == "EDIT_STEP" and not c.list_playlist_items("9")
    c.failure = False
    c.lists["9"][1].append(replace(c._item("102"), playlist_item_id=900))
    from unittest.mock import Mock

    rm = Mock(wraps=c.remove_playlist_item)
    monkeypatch.setattr(c, "remove_playlist_item", rm)
    with pytest.raises(ValueError, match="couldn't confirm"):
        ops.undo(change["id"])
    rm.assert_not_called()
    assert c.list_playlist_items("9")[0].playlist_item_id == 900
    _choose(service, change["id"], "restore")
    assert [e.rating_key for e in c.list_playlist_items("9")] == ["101"]


def test_repeat(repeat_case):
    tool, c, _ = repeat_case
    _verify(tool, c)
    receipt = tool.execute("10", _prepare(tool))["change_id"]
    c.interrupt_action = "append"
    c.interrupt_after = False
    with pytest.raises(PlexIntegrationError, match="Synthetic"):
        tool.undo(receipt)
    assert c.order() == [(5, "40"), (13, "41"), (15, "42")]
    c.lists["10"][1].append(PlexPlaylistItem(900, "40", None, None, None, ()))
    c.commands.clear()
    with pytest.raises(ValueError, match="couldn't confirm"):
        tool.undo(receipt)
    assert not c.commands
    assert c.order()[-1] == (900, "40")
    assert not tool.preview("10")["removal_available"]
    _choose(tool.service, receipt, "leave")
    assert not c.commands


def test_repair(library, monkeypatch):
    c = library.plex
    c.add_playlist("900", "Party", ["p", library.keys["mp3_copy"], "q"])
    _past_removal(library)
    invoke = library.service.invoke
    base = "plex.playlists.duplicate_removals.repair."
    preview = invoke(base + "preview", {})
    assert preview["change_count"] == 1 and preview["items"][0]["action"] == "replace"
    send = PlexClient.add_playlist_item

    def competing(client, key, song, **kw):
        send(client, key, song, **kw)
        assert song == library.keys["flac"]
        added = c.playlists["900"]["entries"][-1][0]
        assert added != 900
        c.playlists["900"]["entries"].append([900, song])

    with monkeypatch.context() as patch:
        patch.setattr(PlexClient, "add_playlist_item", competing)
        result = invoke(base + "execute", {"confirmation_id": preview["confirmation_id"]})
    assert result["status"] == "failed"
    rows = [entry.copy() for entry in c.playlists["900"]["entries"]]
    assert rows[-1] == [900, library.keys["flac"]] and rows[1][1] == library.keys["mp3_copy"]
    invoke(base + "undo", {"operation_id": result["undo"]["operation_id"]})
    assert c.playlists["900"]["entries"] == rows
    second = invoke(base + "preview", {})
    assert second["change_count"] == 0
    _choose(library.service, result["items"][0]["edit_id"], "leave")


def test_paged(playlist_fixture, monkeypatch):
    service, plex, _, _, root = playlist_fixture
    first, last = 1001, 1502
    mapper = PlexPathMapper(str(root), "/synthetic/music")
    added = []
    for identifier in range(first, last + 1):
        path = root / f"Synthetic track {identifier}.mp3"
        added.append(
            {
                "id": identifier,
                "path": str(path),
                "normalized_path": normalize_path(path),
                "filename": path.name,
                "size_bytes": 100,
                "modified_time_ns": 10,
                "discovered_at": datetime.now(UTC),
                "status": "ok",
                "year": 1975,
                "playlist_audio_ready": True,
                "playlist_bpm": 115.0,
                "playlist_musical_key": "am",
            }
        )
        plex_path = mapper.to_plex(path)
        plex.by_path[plex_path] = PlexTrack(
            str(identifier), plex_path, path.stem, "Wide Sky", None, None, False
        )
    with service.session_factory.begin() as session:
        session.execute(insert(InventoryRecordModel), added)
    ops = PlexPlaylistRecipes(service)
    recipe = ops.save({"name": "All matches", "rule": {"decade": 1970}})
    ready = ops.preview(recipe["recipe_id"])
    assert ready["status"] == "ready"
    assert ready["match_count"] == ready["kept_count"] == 502
    requested = []

    def denied(key, page, **kw):
        requested.extend(page)
        raise PlexIntegrationError("offline")

    with monkeypatch.context() as mp:
        mp.setattr(plex, "add_playlist_items", denied)
        with pytest.raises(ValueError, match="interrupted"):
            ops.execute(recipe["recipe_id"], ready["confirmation_id"])
    change = ops.listing()["changes"][0]
    assert (
        change["state"] == "EDIT_STEP"
        and len(requested) == 250
        and not plex.list_playlist_items("7")
    )
    plex.lists["7"][1].append(replace(plex._item(requested[0]), playlist_item_id=900))
    assert ops.undo(change["id"])["kept_other_entries"]
    assert [row.playlist_item_id for row in plex.list_playlist_items("7")] == [900]


def _choose(service, change, choice):
    api = service._plex_playlists()
    row = next(r for r in api.recovery_rows() if r["carry_id"] == change)
    assert choice in row["choices"]
    kwargs = {"carry_ids": [change], "settle": choice}
    ready = api.preview_run(**kwargs)
    assert (
        api.execute_run(confirmation_id=ready["confirmation_id"], **kwargs)["status"] == "settled"
    )
    with pytest.raises(ValueError):
        api.execute_run(confirmation_id=ready["confirmation_id"], **kwargs)


@pytest.mark.parametrize("choice", ["restore", "leave"])
def test_legacy_refresh_requires_a_new_choice(playlist_fixture, choice):
    from beatneat.automation.plex_playlist_recipes import _identity
    from beatneat.db.plex_repair_journal import NewJournalEvent

    service, client, _, _, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    change = "a" * 32
    scope = ops._server(client)[1]
    personal = replace(client._item("102"), playlist_item_id=900)
    client.lists["9"] = ("Personal", [personal])
    start = {
        "playlist_key": "9",
        "title": "Personal",
        "created": False,
        "before_order": ["101"],
        "recipe_id": "b" * 32,
    }
    ops.journal.append_many(
        [
            NewJournalEvent(change, "STARTED", change, scope, "Start", start),
            NewJournalEvent(
                change,
                "EDITED",
                change,
                scope,
                "Complete",
                {"playlist_key": "9", "after_digest": _identity((personal,))},
            ),
        ]
    )
    with pytest.raises(ValueError, match="couldn't confirm"):
        ops.undo(change)
    assert client.list_playlist_items("9") == (personal,)
    _choose(service, change, choice)
    if choice == "restore":
        assert [r.rating_key for r in client.list_playlist_items("9")] == ["101"]
        _choose(service, change, "undo")
        assert [r.rating_key for r in client.list_playlist_items("9")] == ["102"]
    else:
        assert client.list_playlist_items("9") == (personal,)


def test_mixed_creation_takes_only_recorded_ids_even_if_removal_reply_is_lost(
    playlist_fixture, monkeypatch
):
    service, c, _, ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    recipe = ops.save({"name": "Morning", "track_ids": list(ids)})["recipe_id"]
    change = ops.execute(recipe, ops.preview(recipe)["confirmation_id"])["change_id"]
    listener = replace(c._item("102"), playlist_item_id=900)
    c.lists["7"][1].insert(1, listener)
    remove = c.remove_playlist_item

    def cut(key, entry):
        assert entry != 900
        remove(key, entry)
        raise RuntimeError

    with monkeypatch.context() as patch:
        patch.setattr(c, "remove_playlist_item", cut)
        with pytest.raises(RuntimeError):
            ops.undo(change)
    assert ops.undo(change)["kept_other_entries"]
    assert c.list_playlist_items("7") == (listener,)
    assert ops.journal.entry(change).outcome["kept_other_entries"]


def test_interrupted_manual_restore_requires_fresh_consent_and_preserves_latest_undo(
    playlist_fixture, monkeypatch
):
    service, client, settings, ids, _ = playlist_fixture
    settings.plex_playlist_refresh_existing = True
    client.lists["9"] = ("Evening", [client._item("101")])
    ops = PlexPlaylistRecipes(service)
    recipe = ops.save({"name": "Evening", "track_ids": [ids[1]], "playlist_key": "9"})["recipe_id"]
    client.failure = True
    with pytest.raises(ValueError):
        ops.execute(recipe, ops.preview(recipe)["confirmation_id"])
    client.failure = False
    change = ops.listing()["changes"][0]["id"]
    api = service._plex_playlists()
    kwargs = {"carry_ids": [change], "settle": "restore"}
    token = api.preview_run(**kwargs)["confirmation_id"]
    send = client.add_playlist_item

    def lost(*args, **kw):
        send(*args, **kw)
        raise PlexIntegrationError("lost")

    with monkeypatch.context() as mp:
        mp.setattr(client, "add_playlist_item", lost)
        with pytest.raises(PlexIntegrationError):
            api.execute_run(confirmation_id=token, **kwargs)
    client.lists["9"][1].append(replace(client._item("102"), playlist_item_id=900))
    before = client.list_playlist_items("9")
    with pytest.raises(ValueError):
        api.execute_run(confirmation_id=token, **kwargs)
    assert client.list_playlist_items("9") == before
    _choose(service, change, "restore")
    _choose(service, change, "undo")
    assert [i.rating_key for i in client.list_playlist_items("9")] == [i.rating_key for i in before]


def test_large_repair_keeps_the_complete_order_for_a_fresh_restore(library, monkeypatch):
    c = library.plex
    # This transport predates Plex's playlistType field. Its only list is static audio.
    monkeypatch.setattr(PlexClient, "list_static_audio_playlists", PlexClient.list_playlists)
    songs = ["p"] * 10000 + [library.keys["mp3_copy"]]
    c.add_playlist("900", "Morning", songs)
    _past_removal(library)
    invoke = library.service.invoke
    base = "plex.playlists.duplicate_removals.repair."
    preview = invoke(base + "preview", {})

    def cut(*args, **kwargs):
        raise PlexIntegrationError("lost")

    with monkeypatch.context() as patch:
        patch.setattr(PlexClient, "add_playlist_item", cut)
        result = invoke(base + "execute", {"confirmation_id": preview["confirmation_id"]})
    change = result["items"][0]["edit_id"]
    api = library.service._plex_playlists()
    assert next(row for row in api.recovery_rows() if row["carry_id"] == change)["choices"] == [
        "restore",
        "leave",
    ]
    assert [k for _, k in api.preview_run(carry_ids=[change], settle="restore")["before"]] == songs
    _choose(library.service, change, "leave")


def test_late_edit_during_identity_check_cannot_be_deleted(playlist_fixture, monkeypatch):
    service, c, _, ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    recipe = ops.save({"name": "Morning", "track_ids": list(ids)})["recipe_id"]
    change = ops.execute(recipe, ops.preview(recipe)["confirmation_id"])["change_id"]
    status = c.status
    listener = replace(c._item("102"), playlist_item_id=900)

    def edit():
        if (
            ops.journal.entry(change).state == "UNDO_STARTED"
            and listener not in c.lists.get("7", ("", []))[1]
            and "7" in c.lists
        ):
            c.lists["7"][1].append(listener)
        return status()

    with monkeypatch.context() as mp:
        mp.setattr(c, "status", edit)
        with pytest.raises(ValueError):
            ops.undo(change)
    assert ops.undo(change)["kept_other_entries"]
    assert c.list_playlist_items("7") == (listener,)


def test_legacy_created_playlist_is_kept_even_when_the_order_digest_matches(playlist_fixture):
    from beatneat.automation.plex_playlist_recipes import _identity
    from beatneat.db.plex_repair_journal import NewJournalEvent

    service, client, _, _, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    change = "e" * 32
    scope = ops._server(client)[1]
    personal = replace(client._item("102"), playlist_item_id=900)
    client.lists["9"] = ("Personal", [personal])
    start = {
        "playlist_key": None,
        "title": "Personal",
        "created": True,
        "before_order": [],
        "recipe_id": "b" * 32,
    }
    ops.journal.append_many(
        [
            NewJournalEvent(change, "STARTED", change, scope, "Start", start),
            NewJournalEvent(change, "CREATED", change, scope, "Created", {"playlist_key": "9"}),
            NewJournalEvent(
                change,
                "EDITED",
                change,
                scope,
                "Complete",
                {"playlist_key": "9", "after_digest": _identity((personal,))},
            ),
        ]
    )
    assert ops.undo(change)["kept_other_entries"]
    assert client.list_playlist_items("9") == (personal,)
