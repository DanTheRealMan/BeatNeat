"""Playlist previews, ordered writes, recovery, and rule scope use synthetic data."""

from __future__ import annotations

import asyncio
import json
import shutil
import threading
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mutagen.id3 import ID3, TBPM, TKEY, TMOO
from pydantic import ValidationError
from sqlalchemy import event, insert, select, update

from beatneat.application.media_server_settings import NavidromeConnection, NavidromePathMapping
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.plex_integration import (
    PlexIntegrationError,
    PlexPathMapper,
    PlexPlaylist,
    PlexPlaylistItem,
    PlexTrack,
)
from beatneat.application.plex_playlist_selection import select_playlist_tracks
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.mood_profile import MOOD_PROFILE
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.plex_playlist_recipes import PlexPlaylistRecipes
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel, TrackMoodObservationModel
from beatneat.db.mood_observations import MoodObservations
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.library import InventoryFilter, LibraryBrowse
from beatneat.domain.mood_measurements import AxisReading, MoodReading
from beatneat.domain.plex_playlist_recipe import PlaylistRecipeInput, PlaylistRule, PlexTrackKeys


class LocalPlex:
    server_url = "https://plex.example.test"

    def __init__(self, mapper: PlexPathMapper, paths: list[Path]) -> None:
        self.by_path = {
            mapper.to_plex(path): PlexTrack(
                str(index), mapper.to_plex(path), path.stem, "Wide Sky", None, None, False
            )
            for index, path in enumerate(paths, start=101)
        }
        self.lists: dict[str, tuple[str, list[PlexPlaylistItem]]] = {}
        self.pages = []
        self.seq = 20
        self.failure = False

    def status(self) -> Any:
        return SimpleNamespace(machine_identifier="synthetic")

    def _item(self, key: str) -> PlexPlaylistItem:
        self.seq += 1
        track = next(row for row in self.by_path.values() if row.rating_key == key)
        return PlexPlaylistItem(self.seq, key, None, track.title, track.artist, (track.file_path,))

    def list_static_audio_playlists(self) -> tuple[PlexPlaylist, ...]:
        return tuple(
            PlexPlaylist(key, title, False, len(items))
            for key, (title, items) in self.lists.items()
        )

    def playlist_exists(self, key: str) -> bool:
        return key in self.lists

    def playlist_gone(self, key: str) -> bool:
        return key not in self.lists

    def list_playlist_items(self, key: str) -> tuple[PlexPlaylistItem, ...]:
        return tuple(self.lists[key][1])

    def list_tracks_for_paths(self, _library: str, *, path_titles: dict, **_: Any) -> tuple:
        return tuple(self.by_path[path] for path in path_titles if path in self.by_path)

    def list_tracks_by_rating_keys(self, keys: tuple[str, ...]) -> tuple:
        return tuple(track for track in self.by_path.values() if track.rating_key in keys)

    def create_static_audio_playlist(self, title: str) -> PlexPlaylist:
        self.lists["7"] = (title, [])
        return PlexPlaylist("7", title, False, 0)

    def delete_static_audio_playlist(self, key: str) -> None:
        del self.lists[key]

    def add_playlist_items(self, key, page, **_):
        self.pages.append(page)
        self.lists[key][1].extend(self._item(track) for track in page)

    def playlist_item_page(self, key, *, offset, limit):
        return tuple(self.lists[key][1][offset : offset + limit])

    def add_playlist_item(self, key: str, rating_key: str, **_: Any) -> None:
        if self.failure:
            raise PlexIntegrationError("Synthetic interruption")
        self.lists[key][1].append(self._item(rating_key))

    def remove_playlist_item(self, key: str, item: int) -> None:
        self.lists[key][1][:] = [row for row in self.lists[key][1] if row.playlist_item_id != item]

    def move_playlist_item(self, key: str, item: int, *, after_item_id: int | None) -> None:
        rows = self.lists[key][1]
        moving = next(row for row in rows if row.playlist_item_id == item)
        rows.remove(moving)
        offset = next(
            (i + 1 for i, row in enumerate(rows) if row.playlist_item_id == after_item_id), 0
        )
        rows.insert(offset, moving)


@pytest.fixture
def playlist_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-playlists")
    paths = [seed.source_path, seed.media_directory / "Other track.mp3"]
    shutil.copy2(paths[0], paths[1])
    tags = ID3(paths[1])
    tags.add(TBPM(encoding=3, text=["126"]))
    tags.add(TKEY(encoding=3, text=["F#m"]))
    tags.add(TMOO(encoding=3, text=["Quiet", "Focused"]))
    tags.save(paths[1])
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.scan(selected_files=paths)
        mapper = PlexPathMapper(str(seed.media_directory), "/synthetic/music")
        fake = LocalPlex(mapper, paths)
        settings = SimpleNamespace(
            plex_playlist_refresh_existing=False,
            mood_playlist_include_low_confidence=True,
            plex_windows_root=str(seed.media_directory),
            plex_library_key="11",
        )
        monkeypatch.setattr(service, "_configured_plex", lambda: (settings, fake, mapper))
        with service.session_factory() as session:
            ids = tuple(
                session.scalars(
                    select(InventoryRecordModel.id)
                    .where(InventoryRecordModel.path.in_([str(path) for path in paths]))
                    .order_by(InventoryRecordModel.id)
                )
            )
        yield service, fake, settings, ids, seed.media_directory


def test_bpm_sort_shows_how_many_tempo_values_are_missing(playlist_fixture) -> None:
    service, _, _, ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    result = ops.preview(recipe={"name": "Pace", "track_ids": list(ids), "sort": {"field": "bpm"}})
    assert result["missing_bpm"] == sum(row["bpm"] is None for row in result["after"])


def test_partial_plex_match_names_the_missing_path_and_binds_the_answer(playlist_fixture) -> None:
    service, plex, _, ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    recipe_id = ops.save({"name": "Sunrise", "track_ids": list(ids)})["recipe_id"]
    path, missing = plex.by_path.popitem()
    preview = ops.preview(recipe_id)
    assert preview["unmatched"][0]["path"].endswith("Other track.mp3")
    assert len(preview["after"]) == 1 and not plex.lists
    plex.by_path[path] = missing
    with pytest.raises(ValueError, match="stale"):
        ops.execute(recipe_id, preview["confirmation_id"])
    assert not plex.lists
    del plex.by_path[path]
    checked = ops.preview(recipe_id)
    applied = ops.execute(recipe_id, checked["confirmation_id"])
    assert len(plex.list_playlist_items(applied["playlist_key"])) == 1
    assert ops.undo(applied["change_id"])["status"] == "undone"
    plex.by_path.clear()
    assert ops.preview(recipe_id)["status"] == "blocked"


def test_creation_preview_is_one_use_and_undo_removes_only_created_playlist(
    playlist_fixture,
) -> None:
    service, plex, _, ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    recipe = ops.save({"name": "Folk picks", "track_ids": list(reversed(ids))})
    recipe_id = recipe["recipe_id"]
    preview = ops.preview(recipe_id)
    assert preview["before"] == []
    assert [row["id"] for row in preview["after"]] == list(reversed(ids))
    assert plex.lists == {}
    applied = ops.execute(recipe_id, preview["confirmation_id"])
    assert applied["playlist_key"] == "7"
    assert [entry.rating_key for entry in plex.list_playlist_items("7")] == [
        row["rating_key"] for row in preview["after"]
    ]
    assert ops.preview(recipe_id)["status"] == "unchanged"
    assert ops.undo(applied["change_id"])["status"] == "undone"
    assert plex.lists == {}
    with pytest.raises(ValueError):
        ops.execute(recipe_id, preview["confirmation_id"])
    assert plex.lists == {}


def test_manually_deleted_recipe_playlist_closes_only_after_proven_absence(
    playlist_fixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex, _, ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    key = ops.save({"name": "Folk picks", "track_ids": list(ids)})["recipe_id"]
    plex.failure = True
    with pytest.raises(ValueError, match="interrupted"):
        ops.execute(key, ops.preview(key)["confirmation_id"])
    change = ops.listing()["changes"][0]["id"]
    assert ops.journal.entry(change).state == "EDIT_STEP"
    assert "7" in plex.lists
    plex.failure = False
    plex.lists.clear()
    monkeypatch.setattr(plex, "playlist_gone", lambda _: False)
    with pytest.raises(ValueError):
        ops.undo(change)
    assert ops.journal.entry(change).state == "EDIT_STEP"
    monkeypatch.setattr(plex, "playlist_gone", lambda _: True)
    result = ops.undo(change)
    assert result["status"] == "gone" and "nothing left to undo" in result["message"]
    assert ops.journal.entry(change).state == "UNDONE"
    assert ops.execute(key, ops.preview(key)["confirmation_id"])["status"] == "applied"


def test_recipe_run_cancel_before_write_keeps_preview_and_persists_result(
    playlist_fixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex, _, ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    recipe = ops.save({"name": "Folk picks", "track_ids": list(ids)})
    recipe_id = recipe["recipe_id"]
    preview = ops.preview(recipe_id)
    operation = "plex.playlists.recipes.execute"
    arguments = {"recipe_id": recipe_id, "confirmation_id": preview["confirmation_id"]}
    service.operation_runs.background = True
    entered, release = threading.Event(), threading.Event()
    read = plex.list_tracks_for_paths

    def wait_in_preflight(*args, **kwargs):
        entered.set()
        if not release.wait(15):
            raise TimeoutError("The test did not release the preflight.")
        return read(*args, **kwargs)

    monkeypatch.setattr(plex, "list_tracks_for_paths", wait_in_preflight)
    run = service.submit_operation_run(operation, arguments)
    run_id = run["run_id"]
    try:
        assert entered.wait(15)
        summary = service.list_operation_runs(operation=operation)["runs"][0]
        assert summary["run_id"] == run_id
        assert "arguments" not in summary
        assert service.get_operation_run(run_id)["arguments"] == arguments
        assert summary["controls"]["cancel"] is True
        assert summary["controls"]["pause"] is False
        assert "Checking" in summary["progress"]["message"]
        assert service.cancel_operation_run(run_id)["outcome"] == "requested"
    finally:
        release.set()
    final = service.get_operation_run(run_id, wait_seconds=15)
    assert final["status"] == "cancelled"
    assert plex.lists == {}
    assert ops.listing()["changes"] == []
    assert ops.execute(recipe_id, preview["confirmation_id"])["status"] == "applied"


def test_recipe_run_cannot_be_cancelled_after_its_first_write_boundary(
    playlist_fixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex, _, ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    recipe = ops.save({"name": "Folk picks", "track_ids": list(ids)})
    recipe_id = recipe["recipe_id"]
    preview = ops.preview(recipe_id)
    operation = "plex.playlists.recipes.execute"
    arguments = {"recipe_id": recipe_id, "confirmation_id": preview["confirmation_id"]}
    service.operation_runs.background = True
    entered, release = threading.Event(), threading.Event()
    create = plex.create_static_audio_playlist

    def wait_for_create(title):
        entered.set()
        if not release.wait(15):
            raise TimeoutError("The test did not release the first Plex write.")
        return create(title)

    monkeypatch.setattr(plex, "create_static_audio_playlist", wait_for_create)
    run = service.submit_operation_run(operation, arguments)
    run_id = run["run_id"]
    try:
        assert entered.wait(15)
        progress = service.get_operation_run(run_id)
        assert progress["controls"]["cancel"] is False
        assert "Writing" in progress["progress"]["message"]
        with pytest.raises(ValueError, match=r"[Ww]riting has already begun"):
            service.cancel_operation_run(run_id)
    finally:
        release.set()
    final = service.get_operation_run(run_id, wait_seconds=15)
    assert final["status"] == "completed"
    assert final["result"]["change_id"] == preview["confirmation_id"].split(".")[0]
    assert final["result"]["tracks"] == len(ids)
    assert ops.undo(final["result"]["change_id"])["status"] == "undone"


def test_recipe_preview_delete_and_undo_leave_confirmation_and_history_on_cancel(
    playlist_fixture,
) -> None:
    service, plex, _, ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    saved = ops.save({"name": "Folk picks", "track_ids": list(ids)})
    recipe_id = saved["recipe_id"]

    def cancel(_message: str) -> bool:
        return False

    preview = ops.preview(recipe_id)
    assert ops.preview(recipe_id, begin_write=cancel)["status"] == "cancelled"
    applied = ops.execute(recipe_id, preview["confirmation_id"])
    change_id = applied["change_id"]
    assert ops.undo(change_id, begin_write=cancel)["status"] == "cancelled"
    assert "7" in plex.lists
    assert ops.undo(change_id)["status"] == "undone"

    deletion = ops.preview_delete(recipe_id)
    assert ops.preview_delete(recipe_id, begin_write=cancel)["status"] == "cancelled"
    assert (
        ops.delete(recipe_id, deletion["confirmation_id"], begin_write=cancel)["status"]
        == "cancelled"
    )
    assert ops.delete(recipe_id, deletion["confirmation_id"])["status"] == "deleted"


@pytest.mark.parametrize(
    ("keys", "songs", "extras"),
    [(("101", "101"), 1, 1), (("101", "101", "101"), 1, 2), (("101", "102", "102", "101"), 2, 2)],
)
def test_repeated_destination_is_blocked_before_confirmation(
    playlist_fixture, keys, songs, extras
) -> None:
    service, plex, _, ids, _ = playlist_fixture
    plex.lists["9"] = ("Sand Dunes", [plex._item(key) for key in keys])
    ops = PlexPlaylistRecipes(service)
    recipe = {"name": "Sunset", "track_ids": ids, "playlist_key": "9", "review_existing": True}
    for result in (ops.preview(recipe=recipe), ops.preview(ops.save(recipe)["recipe_id"])):
        assert result["status"] == "blocked" and result["confirmation_id"] is None
        assert result["playlist_key"] == "9"
        assert result["repeated_songs"] == songs
        assert result["extra_entries"] == extras
        assert [item.rating_key for item in plex.list_playlist_items("9")] == list(keys)


def test_confirmed_refresh_of_existing_playlist_is_opt_in_and_stale_safe(playlist_fixture) -> None:
    service, plex, settings, ids, _ = playlist_fixture
    plex.lists["9"] = ("Personal", [plex._item("101")])
    ops = PlexPlaylistRecipes(service)
    recipe = ops.save({"name": "New mix", "track_ids": list(ids), "playlist_key": "9"})
    with pytest.raises(ValueError, match="off in Settings"):
        ops.preview(recipe["recipe_id"])
    settings.plex_playlist_refresh_existing = True
    preview = ops.preview(recipe["recipe_id"])
    assert preview["before"][0]["artist"] == "Wide Sky"
    plex.lists["9"][1][0] = plex._item("101")
    with pytest.raises(ValueError, match="stale"):
        ops.execute(recipe["recipe_id"], preview["confirmation_id"])
    preview = ops.preview(recipe["recipe_id"])
    applied = ops.execute(recipe["recipe_id"], preview["confirmation_id"])
    assert [row.rating_key for row in plex.list_playlist_items("9")] == ["101", "102"]
    ops.undo(applied["change_id"])
    assert [row.rating_key for row in plex.list_playlist_items("9")] == ["101"]


def test_undo_leaves_a_playlist_alone_that_was_refilled_since(playlist_fixture) -> None:
    """The Playlists page can empty and refill it: the same songs, but every entry is another."""

    service, plex, settings, ids, _ = playlist_fixture
    settings.plex_playlist_refresh_existing = True
    plex.lists["9"] = ("Personal", [plex._item("101")])
    ops = PlexPlaylistRecipes(service)
    recipe = ops.save({"name": "New mix", "track_ids": list(ids), "playlist_key": "9"})
    preview = ops.preview(recipe["recipe_id"])
    applied = ops.execute(recipe["recipe_id"], preview["confirmation_id"])
    refilled = [plex._item(row.rating_key) for row in plex.list_playlist_items("9")]
    plex.lists["9"] = ("Personal", list(refilled))
    with pytest.raises(ValueError, match="has since changed"):
        ops.undo(applied["change_id"])
    assert list(plex.list_playlist_items("9")) == refilled


def test_leave_is_available_when_plex_cannot_be_reached(playlist_fixture, monkeypatch):
    service, *_ = playlist_fixture
    rows = [{"carry_id": "a" * 32, "choices": ["restore", "leave"]}]

    def offline():
        raise ValueError("offline")

    monkeypatch.setattr(service, "_configured_plex", offline)
    monkeypatch.setattr(
        service, "_plex_playlists", lambda: SimpleNamespace(recovery_rows=lambda: rows)
    )
    listing = PlexPlaylistRecipes(service).listing(include_targets=True)
    assert listing["plex_targets_unavailable"] and listing["recoveries"] == rows


def test_destinations_include_smart_and_explicitly_reviewed_personal_playlist(playlist_fixture):
    service, plex, _, ids, _ = playlist_fixture
    plex.lists["8"] = ("Personal", [plex._item("101")])
    plex.list_playlists = lambda: (
        *plex.list_static_audio_playlists(),
        PlexPlaylist("9", "Smart", True, 4),
    )
    ops = PlexPlaylistRecipes(service)
    listing = ops.listing(include_targets=True)
    assert [item["title"] for item in listing["targets"]] == ["Personal", "Smart"]
    recipe = ops.save(
        {"name": "Personal", "track_ids": ids, "playlist_key": "8", "review_existing": True}
    )
    preview = ops.preview(recipe["recipe_id"])
    assert preview["name"] == "Personal" and len(preview["before"]) == 1
    assert len(preview["after"]) == 2 and preview["confirmation_id"]
    with pytest.raises(ValueError, match="no longer"):
        ops.preview(
            recipe={"name": "Smart", "track_ids": ids, "playlist_key": "9", "review_existing": True}
        )


def test_partial_playlist_names_skips_and_requires_the_same_answers(playlist_fixture):
    service, plex, _, ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    key = ops.save({"name": "Partial", "track_ids": ids})["recipe_id"]
    path = next(iter(plex.by_path))
    original = plex.by_path.pop(path)
    preview = ops.preview(key)
    assert preview["status"] == "ready" and len(preview["after"]) == 1
    assert preview["skipped"][0]["path"].endswith(Path(path).name)
    assert preview["skipped"][0]["reason"] == "missing"

    def ambiguous(*args, **options):
        options["ambiguous"].add(path)
        return tuple(plex.by_path.values())

    plex.list_tracks_for_paths = ambiguous
    with pytest.raises(ValueError, match="stale"):
        ops.execute(key, preview["confirmation_id"])
    again = ops.preview(key)
    assert again["skipped"][0]["reason"] == "ambiguous"
    change = ops.execute(key, again["confirmation_id"])
    assert len(plex.list_playlist_items("7")) == 1
    ops.undo(change["change_id"])
    plex.by_path.clear()
    assert original.rating_key and ops.preview(key)["status"] == "blocked"


def test_long_refresh_and_undo_move_one_entry_each(playlist_fixture):
    service, plex, *_ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    before = tuple(PlexPlaylistItem(i, str(i), None, None, None, ()) for i in range(1, 502))
    plex.lists["7"] = ("Songs", list(before))
    playlist = plex.list_static_audio_playlists()[0]
    parts, progress = [], []
    ops._record = lambda *args: parts.append(args[-1])
    current = before
    for undo, expected in [(False, (*before[1:], before[0])), (True, before)]:
        current = ops._write(
            plex,
            "synthetic",
            "scope",
            "change",
            playlist,
            current,
            tuple(row.rating_key for row in expected),
            undo=undo,
            progress=lambda _: None,
            position=lambda done, total, _: progress.append((done, total)),
            is_cancelled=lambda: False,
        )
        assert current == expected
        assert progress[-1] == (1, 1)
    assert len(parts) == 2
    assert not plex.pages


def test_long_saved_order_checks_entry_ids_even_when_the_songs_match():
    from beatneat.application.batch_planning import plan_digest

    songs = [str(i) for i in range(1, 502)]
    ids = list(range(1000, 1501))
    started = {
        "paged": True,
        "before_count": len(ids),
        "backup_digest": plan_digest(songs),
        "backup_ids_digest": plan_digest(ids),
    }
    damaged = SimpleNamespace(details={"backup": songs, "before_ids": ids[::-1]})
    ops = SimpleNamespace(journal=SimpleNamespace(events=lambda _: (damaged,)))
    with pytest.raises(ValueError, match="incomplete"):
        PlexPlaylistRecipes._backup(ops, "change", started)


def test_checked_removal_closes_the_intent_for_longer_prefixes(playlist_fixture):
    from beatneat.application.playlist_pages import recorded_page, refill

    _, plex, *_ = playlist_fixture
    first, second = plex._item("101"), plex._item("102")
    plex.lists["7"] = ("Night songs", [first, second])
    parts = []
    refill(
        plex,
        "7",
        "synthetic",
        (first, second),
        ("101",),
        record=parts.append,
        check_count=lambda _: None,
        position=None,
        cancelled=lambda: False,
    )
    assert recorded_page(parts[-1], (first,))
    assert not recorded_page(parts[-1], (first, second))
    assert not recorded_page(parts[-1], (plex._item("101"),))


def test_large_selected_list_keeps_every_identifier_on_save_and_bind(playlist_fixture):
    service, *_ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    ids = list(range(1, 299938))
    recipe = ops.save({"name": "Library selection", "track_ids": ids})
    stored = ops.recipes.get(recipe["recipe_id"])
    assert list(stored.data.track_ids) == ids
    assert ops.recipes.bind_if_current(stored, "7")
    assert list(ops.recipes.get(recipe["recipe_id"]).data.track_ids) == ids


@pytest.mark.parametrize("runs", [[[1, 1000001]], [[1, 0]], [[True, 5]], [[1, 2], [2, 1]]])
def test_invalid_playlist_ranges_cannot_expand_or_replace_a_selection(runs):
    import json

    from beatneat.db.plex_playlist_recipe_repository import _decode_recipe

    with pytest.raises(ValueError):
        _decode_recipe(json.dumps({"name": "Morning", "track_runs": runs}))


def test_unindexed_rows_block_only_rules_they_can_change(playlist_fixture) -> None:
    service, _, _, ids, root = playlist_fixture
    with service.session_factory.begin() as session:
        model = InventoryRecordModel
        session.execute(
            update(model)
            .where(model.id == ids[0])
            .values(
                year=1989,
                playlist_audio_ready=False,
            )
        )
        session.execute(update(model).where(model.id == ids[1]).values(year=2021))
        results = select_playlist_tracks(
            session,
            PlaylistRecipeInput(name="Current tempo", rule=PlaylistRule(bpm_min=120, decade=2020)),
            root,
        )
        assert [track.id for track in results.tracks] == [ids[1]]
        assert results.unindexed == 0
        blocked = select_playlist_tracks(
            session, PlaylistRecipeInput(name="All tempo", rule=PlaylistRule(bpm_min=120)), root
        )
        assert blocked.unindexed == 1
        older = select_playlist_tracks(
            session, PlaylistRecipeInput(name="Older", rule=PlaylistRule(decade=1980)), root
        )
        assert [track.id for track in older.tracks] == [ids[0]]
        assert older.unindexed == 0


def test_a_matching_but_unissued_confirmation_cannot_change_plex(playlist_fixture) -> None:
    service, plex, _, ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    recipe_id = ops.save({"name": "Invitation only", "track_ids": list(ids)})["recipe_id"]
    forged = ops._confirmation(ops._plan(recipe_id), "1" * 32)
    with pytest.raises(ValueError, match="issued playlist preview"):
        ops.execute(recipe_id, forged)
    assert plex.lists == {}
    assert ops.listing()["changes"] == []


def test_confirmation_is_single_use_across_service_instances(playlist_fixture) -> None:
    service, plex, _, ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    recipe_id = ops.save({"name": "Night songs", "track_ids": list(ids)})["recipe_id"]
    old = ops.preview(recipe_id)["confirmation_id"]
    new = PlexPlaylistRecipes(service).preview(recipe_id)["confirmation_id"]
    with pytest.raises(ValueError, match="issued playlist preview"):
        ops.execute(recipe_id, old)
    result = PlexPlaylistRecipes(service).execute(recipe_id, new)
    assert result["status"] == "applied"
    assert "7" in plex.lists


def test_interrupted_refresh_recovers_original_order_and_refuses_external_change(
    playlist_fixture,
) -> None:
    service, plex, settings, ids, _ = playlist_fixture
    settings.plex_playlist_refresh_existing = True
    original = plex._item("101")
    plex.lists["9"] = ("Personal", [original])
    ops = PlexPlaylistRecipes(service)
    recipe_id = ops.save({"name": "Refresh", "track_ids": [ids[1]], "playlist_key": "9"})[
        "recipe_id"
    ]
    preview = ops.preview(recipe_id)
    plex.failure = True
    with pytest.raises(ValueError, match="interrupted"):
        ops.execute(recipe_id, preview["confirmation_id"])
    assert not plex.list_playlist_items("9")
    change = ops.listing()["changes"][0]
    assert change["state"] == "EDIT_STEP"
    plex.failure = False
    external = plex._item("101")
    plex.lists["9"][1].append(external)
    with pytest.raises(ValueError, match="couldn't confirm"):
        ops.undo(change["id"])
    assert plex.list_playlist_items("9") == (external,)
    plex.lists["9"][1].clear()
    with pytest.raises(ValueError, match="couldn't confirm"):
        ops.undo(change["id"])
    assert not plex.list_playlist_items("9")


def test_tag_read_job_resumes_after_a_stopped_chunk_without_writing_files(
    playlist_fixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation import plex_playlist_tag_reads

    service, _, _, ids, _ = playlist_fixture
    model = InventoryRecordModel
    with service.session_factory.begin() as session:
        session.execute(update(model).where(model.id.in_(ids)).values(playlist_audio_ready=False))
        paths = tuple(
            Path(path) for path in session.scalars(select(model.path).where(model.id.in_(ids)))
        )
    before = {path: path.read_bytes() for path in paths}
    monkeypatch.setattr(plex_playlist_tag_reads, "_CHUNK", 1)
    progress: list[tuple[int, int]] = []
    first = plex_playlist_tag_reads.read_playlist_tags(
        service,
        progress=lambda done, total, _: progress.append((done, total)),
        is_cancelled=lambda: len(progress) >= 2,
    )
    assert first == {"read": 1, "unavailable": 0, "total": 2, "stopped": True}
    assert progress == [(0, 2), (1, 2)]
    second = service.invoke("plex.playlists.tags.read", {})
    assert second["status"] == "completed"
    with service.session_factory() as session:
        assert all(session.scalars(select(model.playlist_audio_ready).where(model.id.in_(ids))))
        assert session.scalar(select(model.playlist_bpm).where(model.id == ids[1])) == 126
    assert {path: path.read_bytes() for path in paths} == before


def test_recently_fixed_includes_verified_renames_until_undo(playlist_fixture) -> None:
    from datetime import UTC, datetime, timedelta

    from beatneat.db.inventory_scope import normalize_path
    from beatneat.db.recent_file_changes import recent_verified_changes

    service, plex, _, _, root = playlist_fixture
    path = root / "Other track.mp3"
    backup = root.parent / "rename-backup"
    backup.mkdir()
    service.update_settings(
        {
            "path_update_mode": "standardized",
            "naming_template": "{artist}/{title}.mp3",
            "backup_directory": str(backup),
        }
    )
    recipe = PlaylistRecipeInput(name="Recently fixed", rule=PlaylistRule(recently_fixed=True))
    recent = InventoryFilter(
        browse=LibraryBrowse(view="recently_changed", recent_include_outside=True)
    )
    with service.session_factory() as session:
        assert not select_playlist_tracks(session, recipe, root).tracks
        assert InventoryRepository(session).count(inventory_filter=recent) == 0
    args = {"paths": [str(path)]}
    preview = service.invoke("library.rename.preview", args)
    target = preview["changes"][0]["target"]
    result = service.invoke(
        "library.rename.execute", {**args, "confirmation_id": preview["confirmation_id"]}
    )
    cutoff = datetime.now(UTC) - timedelta(days=30)
    with service.session_factory() as session:
        assert [row.path for row in select_playlist_tracks(session, recipe, root).tracks] == [
            target
        ]
        rows = InventoryRepository(session).list_page(limit=10, offset=0, inventory_filter=recent)
        assert [(str(row.path), row.recent_change) for row in rows] == [(target, "verified")]
        recorded = recent_verified_changes(session, cutoff)[normalize_path(Path(target))]
        assert cutoff < recorded <= datetime.now(UTC)
    service.invoke("library.rename.undo", {"operation_id": result["operation_id"]})
    with service.session_factory() as session:
        assert not select_playlist_tracks(session, recipe, root).tracks
        rows = InventoryRepository(session).list_page(limit=10, offset=0, inventory_filter=recent)
        assert [row.path for row in rows] == [path]
        assert normalize_path(Path(target)) not in recent_verified_changes(session, cutoff)
    assert plex.lists == {}


def test_mood_tempo_and_normalized_key_match_the_native_tags(playlist_fixture) -> None:
    service, _, _, ids, root = playlist_fixture
    recipe = PlaylistRecipeInput(
        name="Quiet and fast",
        rule=PlaylistRule(bpm_min=125.75, bpm_max=126, musical_key="f♯m", mood="quiet"),
    )
    with service.session_factory() as session:
        assert [row.id for row in select_playlist_tracks(session, recipe, root).tracks] == [ids[1]]


def test_an_expired_confirmation_never_reaches_plex(
    playlist_fixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.db import plex_playlist_recipe_repository

    service, plex, _, ids, _ = playlist_fixture
    clock = [1000]
    monkeypatch.setattr(plex_playlist_recipe_repository, "time", lambda: clock[0])
    ops = PlexPlaylistRecipes(service)
    recipe_id = ops.save({"name": "Expires", "track_ids": list(ids)})["recipe_id"]
    preview = ops.preview(recipe_id)
    clock[0] += 3600
    with pytest.raises(ValueError, match="expired"):
        ops.execute(recipe_id, preview["confirmation_id"])
    assert plex.lists == {}
    assert ops.listing()["changes"] == []


def test_recently_fixed_tracks_include_managed_tag_apply_until_undo(tmp_path: Path) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-playlist-file-apply")
    recipe = PlaylistRecipeInput(name="Recently fixed", rule=PlaylistRule(recently_fixed=True))
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.approve(seed.source_path, seed.candidate_id)
        preview = service.preview_review_apply(seed.source_path, seed.candidate_id)
        result = service.execute_review_apply(
            seed.source_path, seed.candidate_id, confirmation_id=preview["confirmation_id"]
        )
        with service.session_factory() as session:
            paths = select_playlist_tracks(session, recipe, seed.media_directory).tracks
            assert [row.path for row in paths] == [str(seed.source_path)]
        service.undo_review_apply(result["operation_id"])
        with service.session_factory() as session:
            assert not select_playlist_tracks(session, recipe, seed.media_directory).tracks


def test_delete_recipe_requires_exact_local_preview_and_preserves_plex_history(playlist_fixture):
    service, plex, _, ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    recipe = ops.save({"name": "Evening folk", "track_ids": list(ids)})
    recipe_id = recipe["recipe_id"]
    applied = ops.execute(recipe_id, ops.preview(recipe_id)["confirmation_id"])
    original_order = plex.list_playlist_items("7")
    args = {"recipe_id": recipe_id}

    stale = service.invoke("plex.playlists.recipes.delete.preview", args)
    assert stale["name"] == "Evening folk"
    assert stale["playlist_key"] == "7"
    ops.save({"name": "Late folk", "playlist_key": "7", "track_ids": list(ids)}, recipe_id)
    with pytest.raises(ValueError, match="stale"):
        service.invoke(
            "plex.playlists.recipes.delete", {**args, "confirmation_id": stale["confirmation_id"]}
        )

    fresh = service.invoke("plex.playlists.recipes.delete.preview", args)
    forged = ops._delete_confirmation(ops.recipes.get(recipe_id), "1" * 32)
    with pytest.raises(ValueError, match="issued"):
        service.invoke("plex.playlists.recipes.delete", {**args, "confirmation_id": forged})
    with pytest.raises(ValueError):
        service.invoke("plex.playlists.recipes.delete", {**args, "confirmation_id": "0" * 64})
    assert plex.list_playlist_items("7") == original_order
    assert (
        service.invoke(
            "plex.playlists.recipes.delete", {**args, "confirmation_id": fresh["confirmation_id"]}
        )["status"]
        == "deleted"
    )
    assert plex.list_playlist_items("7") == original_order
    assert ops.listing()["recipes"] == []
    assert ops.listing()["changes"][0]["id"] == applied["change_id"]
    with pytest.raises(ValueError, match="could not be found"):
        service.invoke(
            "plex.playlists.recipes.delete", {**args, "confirmation_id": fresh["confirmation_id"]}
        )
    assert ops.undo(applied["change_id"])["status"] == "undone"


def test_axis_playlists_use_confirmed_bands_and_bind_unknown_counts(playlist_fixture) -> None:
    service, plex, _, ids, _ = playlist_fixture
    first, second = ids
    measured = MoodReading(
        AxisReading(-0.3, "Low", 0.91), AxisReading(0.2, "Positive", 0.92), "Calm", 0.85
    )
    with service.session_factory.begin() as session:
        observations = MoodObservations(session)
        snapshots = {
            i: capture_source_identity(Path(session.get_one(InventoryRecordModel, i).path))
            for i in ids
        }
        rows = {
            i: observations.save(i, snapshots[i], profile="test", reading=measured) for i in ids
        }
        observations.confirm(first, rows[first].review_id, snapshots[first], energy="High")
    ops = PlexPlaylistRecipes(service)
    recipe = ops.save({"name": "High energy", "rule": {"energy": "High"}})
    preview = ops.preview(recipe["recipe_id"])
    assert [row["id"] for row in preview["after"]] == [first]
    assert preview["unknown_energy"] == 1
    assert "unknown_valence" not in preview
    assert preview["unindexed"] == 0

    # The exact same membership still needs a fresh preview when a track ceases to be Unknown.
    with service.session_factory.begin() as session:
        MoodObservations(session).confirm(
            second, rows[second].review_id, snapshots[second], energy="Low"
        )
    with pytest.raises(ValueError, match="preview is stale"):
        ops.execute(recipe["recipe_id"], preview["confirmation_id"])
    current = ops.preview(recipe["recipe_id"])
    assert current["unknown_energy"] == 0
    assert [row["id"] for row in current["after"]] == [first]
    assert not plex.lists


def test_numeric_axis_rule_round_trips_and_keeps_prior_recipe_documents() -> None:
    recipe = PlaylistRecipeInput.model_validate(
        {"name": "Measured Energy", "rule": {"energy_range": {"min": -0.25, "max": 0.25}}}
    )
    assert recipe.model_dump(mode="json")["rule"]["energy_range"] == {"min": -0.25, "max": 0.25}
    assert PlaylistRecipeInput.model_validate_json(recipe.model_dump_json()) == recipe
    old_document = (
        '{"name":"High Energy","rule":{"genre_branch":null,"decade":null,"bpm_min":null,'
        '"bpm_max":null,"musical_key":null,"mood":null,"energy":"High","valence":null,'
        '"recently_fixed":false,"fixed_days":30},"track_ids":[],"playlist_key":null}'
    )
    # The repository compares exact stored recipe bytes when claiming Preview or Undo.
    assert PlaylistRecipeInput.model_validate_json(old_document).model_dump_json() == old_document
    old_recipe = json.loads(old_document)
    old_recipe["rule"]["energy_range"] = None
    assert PlaylistRecipeInput.model_validate(old_recipe).model_dump_json() == old_document


def test_no_confirmed_band_includes_unmeasured_tracks_and_binds_preview(playlist_fixture) -> None:
    service, plex, _, ids, _ = playlist_fixture
    first, second = ids
    with service.session_factory.begin() as session:
        track = session.get_one(InventoryRecordModel, first)
        snapshot = capture_source_identity(Path(track.path))
        observations = MoodObservations(session)
        row = observations.save(
            first,
            snapshot,
            profile=MOOD_PROFILE,
            reading=MoodReading(
                AxisReading(-0.3, None, 0.61), AxisReading(None, None, None), None, None
            ),
        )
    ops = PlexPlaylistRecipes(service)
    recipe_id = ops.save({"name": "Review Energy", "rule": {"energy": "Unknown"}})["recipe_id"]
    preview = ops.preview(recipe_id)
    assert [row["id"] for row in preview["after"]] == [first, second]
    assert "unknown_energy" not in preview

    with service.session_factory.begin() as session:
        MoodObservations(session).confirm(first, row.review_id, snapshot, energy="Low")
    with pytest.raises(ValueError, match="preview is stale"):
        ops.execute(recipe_id, preview["confirmation_id"])
    assert [row["id"] for row in ops.preview(recipe_id)["after"]] == [second]
    assert not plex.lists


def test_numeric_policy_is_default_on_and_requires_review_confirmation_when_off(
    playlist_fixture,
) -> None:
    service, _, _, ids, root = playlist_fixture
    first, second = ids
    recipe = PlaylistRecipeInput(
        name="Matched energy", rule=PlaylistRule(energy_range={"min": -0.3, "max": 0.0})
    )
    with service.session_factory.begin() as session:
        observations = MoodObservations(session)
        for track_id, confidence, band in ((first, 0.6, None), (second, 0.9, "Low")):
            track = session.get_one(InventoryRecordModel, track_id)
            observations.save(
                track_id,
                capture_source_identity(Path(track.path)),
                profile=MOOD_PROFILE,
                reading=MoodReading(
                    AxisReading(-0.2, band, confidence), AxisReading(None, None, None), None, None
                ),
            )
        assert [track.id for track in select_playlist_tracks(session, recipe, root).tracks] == [
            first,
            second,
        ]
        assert not select_playlist_tracks(
            session, recipe, root, include_low_confidence=False
        ).tracks


@pytest.mark.parametrize(
    "payload",
    [
        {"energy_range": {"min": 2, "max": 1}},
        {"energy_range": {"min": -0.1}},
        {"energy_range": {"min": False, "max": 1}},
        {"energy_range": {"min": "-0.1", "max": 1}},
        {"valence_range": {"min": -0.1, "max": float("inf")}},
        {"valence_range": {"min": float("nan"), "max": 1}},
        {"valence_range": {"min": -0.1, "max": 1}, "valence": "Positive"},
    ],
)
def test_invalid_numeric_axis_rules_are_refused(payload: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        PlaylistRule.model_validate(payload)


@pytest.mark.parametrize("order", [None, "key_and_energy"])
def test_numeric_axes_use_exact_current_scores_in_preview_and_undo(playlist_fixture, order) -> None:
    service, plex, settings, ids, _ = playlist_fixture
    first, second = ids
    measured = MoodReading(
        AxisReading(-0.3, None, 0.61), AxisReading(0.2, "Positive", 0.92), "Calm", 0.85
    )
    with service.session_factory.begin() as session:
        observations = MoodObservations(session)
        for key, profile in ((first, MOOD_PROFILE), (second, "older-profile")):
            track = session.get_one(InventoryRecordModel, key)
            snapshot = capture_source_identity(Path(track.path))
            row = observations.save(key, snapshot, profile=profile, reading=measured)
            # The independent reviewer choice cannot replace a numeric observation.
            observations.confirm(key, row.review_id, snapshot, energy="High", valence="Negative")

    ops = PlexPlaylistRecipes(service)
    rule: dict[str, Any] = {"energy_range": {"min": -0.3, "max": -0.3}, "valence": "Negative"}
    if order:
        rule["order"] = order
    recipe_id = ops.save({"name": "Measured Energy and confirmed Valence", "rule": rule})[
        "recipe_id"
    ]
    preview = ops.preview(recipe_id)
    assert [row["id"] for row in preview["after"]] == [first]
    assert preview["unmeasured_energy"] == 1
    assert preview["unknown_valence"] == 0
    assert "less certain" in preview["axis_range_note"]
    assert preview["unindexed"] == 0
    assert preview["include_low_confidence_scores"] is True
    if order:
        assert preview["after"][0]["energy"] == -0.3
        assert preview["order_summary"]["missing_tracks"] == 1
    settings.mood_playlist_include_low_confidence = False
    with pytest.raises(ValueError, match="preview is stale"):
        ops.execute(recipe_id, preview["confirmation_id"])
    preview = ops.preview(recipe_id)
    # Review already confirmed the axis, so the change in policy leaves the order intact.
    assert [row["id"] for row in preview["after"]] == [first]
    assert preview["include_low_confidence_scores"] is False
    if order:
        assert preview["after"][0]["energy"] == -0.3

    result = ops.execute(recipe_id, preview["confirmation_id"])
    assert result["status"] == "applied"
    assert len(plex.lists["7"][1]) == 1
    assert ops.undo(result["change_id"])["status"] == "undone"
    assert not plex.lists

    before_rescan = ops.preview(recipe_id)
    with service.session_factory.begin() as session:
        # Changing the source identity invalidates the indexed measurement in the database.
        track = session.get_one(InventoryRecordModel, first)
        track.modified_time_ns += 1
    with pytest.raises(ValueError, match="preview is stale"):
        ops.execute(recipe_id, before_rescan["confirmation_id"])
    assert not plex.lists


@pytest.mark.allow_loopback
@pytest.mark.parametrize("order", [None, "key_and_energy"])
def test_numeric_axis_recipe_save_has_cli_http_and_mcp_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    order: str | None,
) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-playlist-range-parity")
    operation = "plex.playlists.recipes.save"
    document: dict[str, Any] = {
        "name": "Synthetic range",
        "rule": {
            "energy": "High",
            "valence_range": {"min": -0.2, "max": 0.4},
        },
    }
    if order:
        document["rule"]["order"] = order
        document["file_path"] = str(seed.source_path.parent / "Measured range.m3u")
    synthetic_token = "playlist-test"
    headers = {"Authorization": f"Bearer {synthetic_token}"}

    async def call_tool(service: AutomationService, arguments: dict[str, Any]) -> dict[str, Any]:
        async with Client(create_mcp_server(service)) as client:
            result = await client.call_tool("plex_playlists_recipes_save", arguments)
        assert not result.is_error
        return json.loads("".join(getattr(item, "text", "") for item in result.content))

    with closing(AutomationService.open(seed.app_paths)) as service:
        expected = service.invoke(operation, {"recipe": document})
        arguments = {"recipe": document, "recipe_id": expected["recipe_id"]}
        with TestClient(create_api_app(service, api_token=synthetic_token)) as client:
            response = client.post(
                "/v1/plex/playlists/recipes/save", json=arguments, headers=headers
            )
            assert response.status_code == 200, response.text
            assert response.json() == expected
        assert asyncio.run(call_tool(service, arguments)) == expected

    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: seed.app_paths))
    assert main(["automation", "call", operation, "--input", json.dumps(arguments)]) == 0
    assert json.loads(capsys.readouterr().out) == expected


def test_order_choice_keeps_legacy_recipe_bytes_and_requires_a_matching_rule() -> None:
    previous = PlaylistRecipeInput(name="Mix", rule=PlaylistRule(decade=1990))
    explicit_default = PlaylistRecipeInput.model_validate(
        {"name": "Mix", "rule": {"decade": 1990, "order": "as_listed"}}
    )
    assert explicit_default.model_dump_json() == previous.model_dump_json()
    with pytest.raises(ValidationError, match="Choose at least one playlist rule"):
        PlaylistRule.model_validate({"order": "key_and_energy"})
    with pytest.raises(ValidationError):
        PlaylistRule.model_validate({"decade": 1990, "order": "random"})


def test_harmonic_order_preview_binds_facts_and_undo_restores_exact_prior_order(
    playlist_fixture,
) -> None:
    service, plex, settings, ids, root = playlist_fixture
    first, second = ids
    source = Path(next(iter(plex.by_path.values())).file_path).name
    paths = [root / f"Synthetic extra {index}.mp3" for index in range(3)]
    for path in paths:
        shutil.copy2(root / source, path)
    service.scan(selected_files=paths)
    mapper = PlexPathMapper(str(root), "/synthetic/music")
    plex.by_path.update(
        {
            mapper.to_plex(path): PlexTrack(
                str(key), mapper.to_plex(path), path.stem, "Wide Sky", None, None, False
            )
            for key, path in enumerate(paths, 103)
        }
    )
    with service.session_factory.begin() as session:
        model = InventoryRecordModel
        added = [
            session.scalars(select(model.id).where(model.path == str(path))).one() for path in paths
        ]
        third, fourth, fifth = sorted(added)
        observations = MoodObservations(session)
        for key, note, bpm, energy, confidence in (
            (first, "Abm", 120, -0.3, 0.80),
            (second, "F#m", 126, -0.2, 0.79),
            (third, "C#m", 124, -0.25, 0.92),
            (fourth, "G", None, 0.3, 0.90),
            (fifth, "Eb", 132, 0.35, 0.98),
        ):
            track = session.get_one(model, key)
            track.year = 1994
            track.playlist_audio_ready = True
            track.playlist_musical_key = note
            track.playlist_bpm = bpm
            identity = capture_source_identity(Path(track.path))
            saved = observations.save(
                key,
                identity,
                profile=MOOD_PROFILE,
                reading=MoodReading(
                    AxisReading(energy, None, confidence), AxisReading(None, None, None), None, None
                ),
            )
            if key != second:
                observations.confirm(
                    key, saved.review_id, identity, energy="Low" if energy < 0 else "High"
                )
    settings.plex_playlist_refresh_existing = True
    plex.lists["9"] = ("Original", [plex._item("105"), plex._item("102"), plex._item("101")])
    before = [row.rating_key for row in plex.list_playlist_items("9")]
    ops = PlexPlaylistRecipes(service)
    recipe = ops.save(
        {
            "name": "Mix",
            "playlist_key": "9",
            "rule": {"decade": 1990, "order": "key_and_energy"},
        }
    )
    recipe_id = recipe["recipe_id"]
    inclusive = ops.preview(recipe_id)
    assert [row["id"] for row in inclusive["after"]] == [first, third, second, fifth, fourth]
    assert inclusive["after"][2]["energy"] == -0.2
    assert inclusive["order_summary"]["missing_tracks"] == 1
    assert inclusive["missing_order_tags"] == 1
    assert inclusive["read_tags_operation"] == "plex.playlists.tags.read"
    settings.mood_playlist_include_low_confidence = False
    with pytest.raises(ValueError, match="preview is stale"):
        ops.execute(recipe_id, inclusive["confirmation_id"])
    preview = ops.preview(recipe_id)
    assert [row["id"] for row in preview["after"]] == [first, third, fifth, second, fourth]
    assert [row["camelot_key"] for row in preview["after"]] == ["1A", "12A", "5B", "11A", "9B"]
    assert [row["bpm"] for row in preview["after"]] == [120, 124, 132, 126, None]
    assert [row["energy"] for row in preview["after"]] == [-0.3, -0.25, 0.35, None, 0.3]
    assert preview["order_summary"] == {
        "compatible_transitions": 1,
        "measured_transitions": 2,
        "max_bpm_change": 8.0,
        "max_energy_change": 0.6,
        "missing_tracks": 2,
    }
    assert [row.rating_key for row in plex.list_playlist_items("9")] == before

    with service.session_factory.begin() as session:
        track = session.get_one(InventoryRecordModel, first)
        track.playlist_bpm = 121
    # A changed fact invalidates even a preview with the same order and membership.
    with pytest.raises(ValueError, match="preview is stale"):
        ops.execute(recipe_id, preview["confirmation_id"])
    fresh = ops.preview(recipe_id)
    assert [row["id"] for row in fresh["after"]] == [first, third, fifth, second, fourth]
    result = ops.execute(recipe_id, fresh["confirmation_id"])
    assert [row.rating_key for row in plex.list_playlist_items("9")] == [
        row["rating_key"] for row in fresh["after"]
    ]
    assert ops.undo(result["change_id"])["status"] == "undone"
    assert [row.rating_key for row in plex.list_playlist_items("9")] == before


def test_ordered_preview_keeps_every_match_and_checks_each_page(
    playlist_fixture,
) -> None:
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
        session.execute(
            insert(TrackMoodObservationModel),
            [
                {
                    "track_id": identifier,
                    "size_bytes": 100,
                    "modified_time_ns": 10,
                    "sha256": "a" * 64,
                    "review_id": f"{identifier:032x}",
                    "profile": profile,
                    "energy_raw": -0.5,
                    "energy_confidence": 0.96,
                }
                for identifier, profile in ((first, "previous-profile"), (last, MOOD_PROFILE))
            ],
        )
    ops = PlexPlaylistRecipes(service)
    recipe = ops.save({"name": "All matches", "rule": {"decade": 1970}})
    ready = ops.preview(recipe["recipe_id"])
    assert ready["status"] == "ready"
    assert ready["match_count"] == ready["kept_count"] == 502
    ordered = ops.save(
        {"name": "Ordered matches", "rule": {"decade": 1970, "order": "key_and_energy"}}
    )
    preview = ops.preview(ordered["recipe_id"])
    assert preview["status"] == "ready"
    assert preview["confirmation_id"]
    assert preview["omitted_tracks"] == 0
    assert preview["match_count"] == 502
    assert preview["kept_count"] == 502
    assert [item["id"] for item in preview["after"]] == [last, *range(first, last)]
    assert preview["after"][1]["energy"] is None  # Old model scores do not count.
    assert preview["order_summary"]["missing_tracks"] == 501
    assert not plex.lists

    with service.session_factory.begin() as session:
        session.get_one(InventoryRecordModel, last - 1).year = 2000
    with pytest.raises(ValueError, match="preview is stale"):
        ops.execute(ordered["recipe_id"], preview["confirmation_id"])
    assert not plex.lists
    progress = []
    preview = ops.preview(recipe["recipe_id"])
    applied = ops.execute(
        recipe["recipe_id"],
        preview["confirmation_id"],
        position=lambda n, total, _: progress.append((n, total)),
    )
    assert [len(page) for page in plex.pages] == [250, 250, 1]
    assert (501, 501) in progress
    creation = applied["change_id"]
    original = [row.rating_key for row in plex.list_playlist_items("7")]
    assert original == [row["rating_key"] for row in preview["after"]]
    with service.session_factory.begin() as session:
        session.get_one(InventoryRecordModel, last - 1).year = 1975
    refresh = ops.preview(recipe["recipe_id"])
    applied = ops.execute(recipe["recipe_id"], refresh["confirmation_id"])
    assert len(plex.list_playlist_items("7")) == 502
    ops.undo(applied["change_id"])
    assert [row.rating_key for row in plex.list_playlist_items("7")] == original

    recorded_ids = {
        item for event in ops.journal.events(creation) for item, _ in event.details.get("added", ())
    }
    # A small refresh and its Undo retain every original entry. Only an actual outside
    # addition should survive Undo of the creation.
    assert {row.playlist_item_id for row in plex.list_playlist_items("7")} == recorded_ids
    plex.lists["7"][1].append(plex._item(original[0]))
    remaining = [
        row for row in plex.list_playlist_items("7") if row.playlist_item_id not in recorded_ids
    ]
    assert remaining and ops.undo(creation)["kept_other_entries"]
    assert list(plex.list_playlist_items("7")) == remaining
    plex.lists["8"] = plex.lists.pop("7")
    fresh = ops.preview(ordered["recipe_id"])
    plex.pages.clear()
    stopped = ops.execute(
        ordered["recipe_id"], fresh["confirmation_id"], is_cancelled=lambda: bool(plex.pages)
    )
    assert stopped["status"] == "stopped" and len(plex.pages) == 1
    assert ops.undo(stopped["change_id"])["status"] == "undone"


def test_unordered_genre_preview_counts_in_sql_with_current_and_legacy_genres(
    playlist_fixture,
) -> None:
    service, _, _, ids, root = playlist_fixture
    first, second = ids
    with service.session_factory.begin() as session:
        current = session.get_one(InventoryRecordModel, first)
        current.genres = json.dumps(["classical", "indie rock"])
        current.genre = "classical"
        legacy = session.get_one(InventoryRecordModel, second)
        legacy.genres = None
        legacy.genre = "classical; indie rock"
    recipe = PlaylistRecipeInput.model_validate(
        {"name": "All rock", "rule": {"genre_branch": "rock"}}
    )
    choices = PlexPlaylistRecipes(service).listing(include_targets=True)["rule_counts"]
    assert choices["genre_branch"]["rock"] == choices["genre_branch"]["indie rock"] == 2
    assert "jazz" not in choices["genre_branch"]
    assert choices["musical_key"]["f#m"] == 1
    assert choices["mood"]["quiet"] == 1
    statements: list[str] = []
    bind = service.session_factory.kw["bind"]

    def observe(_conn, _cursor, statement, _args, _context, _batch) -> None:
        if "inventory_records" in statement:
            statements.append(statement.casefold())

    event.listen(bind, "before_cursor_execute", observe)
    try:
        with service.session_factory() as session:
            found = select_playlist_tracks(session, recipe, root)
        assert found.match_count == 2 and [row.id for row in found.tracks] == [first, second]
        assert any("count(" in statement and "limit " in statement for statement in statements)
    finally:
        event.remove(bind, "before_cursor_execute", observe)


def _measure_tempo_key(service: AutomationService, track_id: int, bpm: float, key: str) -> None:
    from beatneat.db.track_measurements import MeasurementOutcome, TrackMeasurements

    with service.session_factory.begin() as session:
        track = session.get_one(InventoryRecordModel, track_id)
        TrackMeasurements(session).save(
            "tempo_key",
            [
                MeasurementOutcome(
                    track_id, track.size_bytes, track.modified_time_ns, "measured", bpm, key
                )
            ],
            run_id=None,
        )


def test_tracks_without_tempo_or_key_tags_match_by_their_measurement(playlist_fixture) -> None:
    """0.8.64: a track without BPM and key tags uses its current measurement; a tag wins."""

    service, _, _, ids, root = playlist_fixture
    untagged, tagged = ids
    recipe = PlaylistRecipeInput(
        name="Fast in F sharp minor",
        rule=PlaylistRule(bpm_min=125.75, bpm_max=126.5, musical_key="f♯m"),
    )
    with service.session_factory() as session:
        assert [row.id for row in select_playlist_tracks(session, recipe, root).tracks] == [tagged]
    _measure_tempo_key(service, untagged, 126.2, "F#m")
    # The tagged track's own tags win over a measurement that disagrees.
    _measure_tempo_key(service, tagged, 90.0, "C")
    with service.session_factory() as session:
        found = select_playlist_tracks(session, recipe, root).tracks
    assert [row.id for row in found] == [untagged, tagged]


def test_a_named_mood_matches_a_confident_mood_measurement(playlist_fixture) -> None:
    service, _, _, ids, root = playlist_fixture
    untagged, _tagged = ids
    measured = MoodReading(
        AxisReading(0.4, "High", 0.9), AxisReading(0.3, "Positive", 0.9), "Upbeat", 0.86
    )
    with service.session_factory.begin() as session:
        track = session.get_one(InventoryRecordModel, untagged)
        MoodObservations(session).save(
            untagged,
            capture_source_identity(Path(track.path)),
            profile=MOOD_PROFILE,
            reading=measured,
        )
    recipe = PlaylistRecipeInput(name="Upbeat", rule=PlaylistRule(mood="upbeat"))
    with service.session_factory() as session:
        assert [row.id for row in select_playlist_tracks(session, recipe, root).tracks] == [
            untagged
        ]


def test_the_ordered_preview_says_which_values_are_measured(playlist_fixture) -> None:
    service, _, _, ids, root = playlist_fixture
    untagged, _tagged = ids
    _measure_tempo_key(service, untagged, 124.0, "Am")
    recipe = PlaylistRecipeInput(
        name="Ordered", rule=PlaylistRule(bpm_min=100, order="key_and_energy")
    )
    with service.session_factory() as session:
        selection = select_playlist_tracks(session, recipe, root)
    by_bpm = {facts.bpm: facts for facts in selection.order_facts}
    assert by_bpm[124.0].measured == ("bpm", "key")
    assert by_bpm[126.0].measured == ()
    assert selection.measured_order_facts == 1
    assert by_bpm[124.0].document()["measured"] == ["bpm", "key"]

    from beatneat.db.track_measurements import MeasurementOutcome, TrackMeasurements

    with service.session_factory.begin() as session:
        row = session.get_one(InventoryRecordModel, untagged)
        TrackMeasurements(session).save(
            "tempo_key",
            [
                MeasurementOutcome(
                    untagged, row.size_bytes, row.modified_time_ns, "insufficient_signal"
                )
            ],
            run_id=None,
        )
    with service.session_factory() as session:
        later = select_playlist_tracks(session, recipe, root)
    kept = next(facts for facts in later.order_facts if facts.bpm == 124.0)
    assert later.measured_order_facts == 0 and kept.measured == ()
    assert kept.document()["retained"] == ["bpm", "key"]
    assert "couldn't confirm" in kept.document()["retained_note"]


def test_playlist_mood_measurement_is_only_a_fallback_for_missing_tags(playlist_fixture) -> None:
    # Codex T1013: a track tagged Quiet and Focused and measured Upbeat was in both playlists.
    service, _, _, ids, root = playlist_fixture
    untagged, tagged = ids
    reading = MoodReading(
        AxisReading(0.4, "High", 0.9), AxisReading(0.3, "Positive", 0.9), "Upbeat", 0.86
    )
    with service.session_factory.begin() as session:
        for track_id in ids:
            item = session.get_one(InventoryRecordModel, track_id)
            MoodObservations(session).save(
                track_id,
                capture_source_identity(Path(item.path)),
                profile=MOOD_PROFILE,
                reading=reading,
            )
    with service.session_factory() as session:
        upbeat = PlaylistRecipeInput(name="Upbeat", rule=PlaylistRule(mood="Upbeat"))
        quiet = PlaylistRecipeInput(name="Quiet", rule=PlaylistRule(mood="Quiet"))
        assert [item.id for item in select_playlist_tracks(session, quiet, root).tracks] == [tagged]
        assert [item.id for item in select_playlist_tracks(session, upbeat, root).tracks] == [
            untagged
        ]


def test_indexed_metadata_and_random_order_extend_the_same_preview(playlist_fixture) -> None:
    service, plex, _, ids, root = playlist_fixture
    with service.session_factory.begin() as session:
        track = session.get_one(InventoryRecordModel, ids[0])
        track.title = "Áster ♭ 50% Mix"
        track.genres = None
        track.genre = "Classical; Indie Rock"
        session.get_one(InventoryRecordModel, ids[1]).title = "Áster b 50X Mix"
    scoped = PlaylistRecipeInput.model_validate(
        {
            "name": "Other tracks",
            "rule": {
                "metadata": [
                    {"field": "filename", "operator": "contains", "value": "Other track"},
                ]
            },
        }
    )
    with service.session_factory() as session:
        match = select_playlist_tracks(session, scoped, root)
        for metadata in (
            {"field": "title", "operator": "contains", "value": "áster ♭ 50%"},
            {"field": "title", "value": "áster ♭ 50% mix"},
            {"field": "genre", "value": "indie rock"},
        ):
            rule = PlaylistRecipeInput.model_validate(
                {"name": "Metadata matches", "rule": {"metadata": [metadata]}}
            )
            assert [track.id for track in select_playlist_tracks(session, rule, root).tracks] == [
                ids[0]
            ]
        a = PlaylistRecipeInput.model_validate(
            {"name": "Shuffled", "track_ids": ids, "sort": {"field": "random", "seed": 0}}
        )
        b = PlaylistRecipeInput.model_validate(
            {"name": "Shuffled", "track_ids": ids, "sort": {"field": "random", "seed": 1}}
        )
        order_a = tuple(track.id for track in select_playlist_tracks(session, a, root).tracks)
        order_b = tuple(track.id for track in select_playlist_tracks(session, b, root).tracks)
        repeated = tuple(track.id for track in select_playlist_tracks(session, a, root).tracks)
    assert [Path(track.path).name for track in match.tracks] == ["Other track.mp3"]
    assert set(order_a) == set(order_b) == set(ids)
    assert order_a == repeated and order_a != order_b
    assert plex.lists == {}


def test_imported_library_and_review_filters_run_as_rules(playlist_fixture) -> None:
    service, plex, _, ids, root = playlist_fixture
    from beatneat.db.review_repository import IdentificationReviewRepository

    with service.session_factory() as session:
        library = PlaylistRecipeInput.model_validate(
            {
                "name": "Other tracks",
                "rule": {
                    "source_filter": {
                        "source": "library",
                        "filter": {"text": "Other track", "formats": ["mp3"]},
                    }
                },
            }
        )
        library_matches = select_playlist_tracks(session, library, root)
        queue = IdentificationReviewRepository(session).list_full_queue(processes=1)
        row = next(item for item in queue if item.inventory_record_id in ids)
        terms = Path(row.path).name.casefold().split()
        review = PlaylistRecipeInput.model_validate(
            {
                "name": "Review tracks",
                "rule": {"source_filter": {"source": "review", "terms": terms}},
            }
        )
        review_matches = select_playlist_tracks(session, review, root)
    assert [Path(track.path).name for track in library_matches.tracks] == ["Other track.mp3"]
    assert [track.id for track in review_matches.tracks] == [row.inventory_record_id]
    assert plex.lists == {}


def test_playlist_order_fields_use_indexed_values_and_preserve_membership(playlist_fixture) -> None:
    from beatneat.domain.playlist_recipe_fields import PLAYLIST_FIELD_LABELS

    service, plex, _, ids, root = playlist_fixture
    with service.session_factory.begin() as session:
        session.execute(
            update(InventoryRecordModel).where(InventoryRecordModel.id == ids[0]).values(year=2001)
        )
        session.execute(
            update(InventoryRecordModel).where(InventoryRecordModel.id == ids[1]).values(year=1983)
        )
        orders = {}
        for field in PLAYLIST_FIELD_LABELS:
            recipe = PlaylistRecipeInput.model_validate(
                {
                    "name": "Ordered tracks",
                    "track_ids": ids,
                    "sort": {"field": field},
                }
            )
            selected = select_playlist_tracks(session, recipe, root)
            orders[field] = tuple(track.id for track in selected.tracks)
        descending = PlaylistRecipeInput.model_validate(
            {
                "name": "Ordered tracks",
                "track_ids": ids,
                "sort": {"field": "decade", "descending": True},
            }
        )
        desc = select_playlist_tracks(session, descending, root)
    assert all(set(order) == set(ids) for order in orders.values())
    assert orders["decade"] == tuple(reversed(ids))
    assert tuple(track.id for track in desc.tracks) == ids
    assert not plex.lists


def test_recipe_keep_protects_personal_edits_and_requires_its_own_confirmation(
    playlist_fixture,
) -> None:
    service, plex, _, ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    key = ops.save({"name": "Folk picks", "track_ids": list(ids)})["recipe_id"]
    plex.failure = True
    with pytest.raises(ValueError, match="interrupted"):
        ops.execute(key, ops.preview(key)["confirmation_id"])
    item = ops.listing()["changes"][0]
    change = item["id"]
    assert item["recovery"] == ["undo", "keep"]
    plex.failure = False
    plex.add_playlist_item("7", "102")
    before = plex.list_playlist_items("7")
    approval = ops.undo(change, mode="preview_keep")
    assert approval["status"] == "confirm_keep"
    token = approval["confirmation_id"]
    with pytest.raises(ValueError):
        ops.undo(change, confirmation_id=token)
    with pytest.raises(ValueError):
        ops.undo(change, mode="keep")
    with pytest.raises(ValueError):
        ops.undo(change, mode="keep", confirmation_id=token[:-1])
    result = ops.undo(change, mode="keep", confirmation_id=token)
    assert result["status"] == "kept"
    with pytest.raises(ValueError):
        ops.undo(change, mode="keep", confirmation_id=token)
    assert ops.journal.entry(change).outcome["kept"] is True
    assert plex.list_playlist_items("7") == before
    assert ops.listing()["changes"][0]["recovery"] == []


@pytest.mark.parametrize("direct", ["404", "empty"])
@pytest.mark.parametrize("lost", [False, True])
def test_confirmed_recipe_delete_needs_no_direct_probe(playlist_fixture, monkeypatch, direct, lost):
    from tests.playlist_absence import absence_replies

    service, plex, _, ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    key = ops.save({"name": "Slow", "track_ids": list(ids)})["recipe_id"]
    change = ops.execute(key, ops.preview(key)["confirmation_id"])["change_id"]
    seen = absence_replies(monkeypatch, plex, "7", direct, lost)
    assert ops.undo(change)["status"] == "undone"
    assert not plex.lists
    assert seen == (["/playlists/7", "/playlists"] if lost else ["/playlists"])


def test_missing_recipe_waits_for_another_open_change(playlist_fixture):
    from beatneat.db.plex_repair_journal import NewJournalEvent

    service, plex, _, ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    key = ops.save({"name": "Slow", "track_ids": list(ids)})["recipe_id"]
    change = ops.execute(key, ops.preview(key)["confirmation_id"])["change_id"]
    plex.lists.clear()
    entry = ops.journal.entry(change)
    ops.journal.append(
        NewJournalEvent("a" * 32, "STARTED", "a" * 32, entry.scope, "Other", entry.started)
    )
    with pytest.raises(ValueError, match="Finish the other playlist change"):
        ops.undo(change)
    assert ops.journal.entry(change).state == "EDITED"


def test_playlist_recipe_rechecks_entries_before_delete_and_verifies_removal(playlist_fixture):
    service, plex, _, ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    key = ops.save({"name": "Slow", "track_ids": list(ids)})["recipe_id"]
    change = ops.execute(key, ops.preview(key)["confirmation_id"])["change_id"]

    def edit(_message):
        plex.add_playlist_item("7", "102")
        return True

    with pytest.raises(ValueError):
        ops.undo(change, begin_write=edit)
    assert plex.list_playlist_items("7")[-1].rating_key == "102"
    plex.lists["7"][1].pop()
    plex.playlist_exists = lambda _: True
    plex.playlist_gone = lambda _: False
    with pytest.raises(PlexIntegrationError):
        ops.undo(change)
    assert ops.journal.entry(change).state == "UNDO_STARTED"
    plex.playlist_gone = lambda _: True
    assert ops.undo(change)["status"] == "undone"


def _database_writes(service: AutomationService) -> tuple[list[str], Any]:
    """Every INSERT, UPDATE or DELETE the service's engine sends, and the listener to remove."""

    writes: list[str] = []

    def observe(_conn, _cursor, statement, _args, _context, _batch) -> None:
        verb = statement.lstrip().split(None, 1)[0].casefold() if statement.strip() else ""
        if verb in {"insert", "update", "delete", "replace"}:
            writes.append(statement)

    event.listen(service.session_factory.kw["bind"], "before_cursor_execute", observe)
    return writes, observe


def test_preview_of_unsaved_rules_needs_no_saved_recipe_and_saves_nothing(
    playlist_fixture,
) -> None:
    """0.9.7: Preview shows the editor's current rules before Save; it saves nothing and
    issues no confirmation, so Apply still needs a saved recipe and its own preview."""

    service, plex, _, ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    draft = {"name": "Unsaved tempo", "rule": {"bpm_min": 120}}
    writes, observe = _database_writes(service)
    try:
        result = ops.preview(recipe=draft)
    finally:
        event.remove(service.session_factory.kw["bind"], "before_cursor_execute", observe)
    assert writes == []
    assert result["status"] == "ready" and result["unsaved"] is True
    assert result["confirmation_id"] is None and result["recipe_id"] is None
    assert result["name"] == "Unsaved tempo" and result["mode"] == "create"
    assert [row["id"] for row in result["after"]] == [ids[1]]
    assert result["match_count"] == 1 and result["kept_count"] == 1
    assert plex.lists == {}
    assert ops.listing()["recipes"] == []
    assert service.invoke("plex.playlists.recipes.preview", {"recipe": draft}) == result

    # Unsaved edits of a saved recipe: the preview follows the edits, the saved rules stay.
    saved = ops.save(draft)
    edited = ops.preview(saved["recipe_id"], recipe={**draft, "rule": {"bpm_min": 200}})
    assert edited["after"] == [] and edited["match_count"] == 0
    assert edited["confirmation_id"] is None and edited["unsaved"] is True
    assert edited["recipe_id"] == saved["recipe_id"]
    assert ops.listing()["recipes"] == [saved]
    with pytest.raises(ValueError, match=r"(?i)preview"):
        ops.execute(saved["recipe_id"], "1" * 32 + "." + "0" * 64)
    assert plex.lists == {}


def test_preview_takes_a_saved_recipe_unsaved_rules_or_edits_of_a_saved_recipe(
    playlist_fixture,
) -> None:
    service, _, _, _, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    saved = ops.save({"name": "Saved tempo", "rule": {"bpm_min": 120}})
    both = ops.preview(saved["recipe_id"], recipe={"name": "Edited", "rule": {"bpm_min": 120}})
    assert both["unsaved"] is True and both["confirmation_id"] is None
    assert both["recipe_id"] == saved["recipe_id"] and both["name"] == "Edited"
    assert ops.listing()["recipes"] == [saved]
    with pytest.raises(ValueError, match="saved recipe ID, unsaved rules, or both"):
        ops.preview()
    with pytest.raises(ValueError):
        ops.preview("f" * 32, recipe={"name": "Edits of nothing", "rule": {"bpm_min": 120}})
    with pytest.raises(ValidationError):
        ops.preview(recipe={"name": "No rules"})


def test_preview_of_unsaved_rules_names_unread_tags_and_never_confirms(playlist_fixture) -> None:
    service, _, _, ids, _ = playlist_fixture
    with service.session_factory.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.id == ids[0])
            .values(playlist_audio_ready=False)
        )
    result = PlexPlaylistRecipes(service).preview(
        recipe={"name": "Unsaved key", "rule": {"musical_key": "F#m"}}
    )
    assert result["status"] == "blocked" and result["unsaved"] is True
    assert result["unindexed"] == 1 and result["confirmation_id"] is None
    assert result["read_tags_operation"] == "plex.playlists.tags.read"


@pytest.mark.allow_loopback
def test_preview_of_unsaved_rules_has_cli_http_and_mcp_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-playlist-draft-parity")
    operation = "plex.playlists.recipes.preview"
    arguments: dict[str, Any] = {"recipe": {"name": "Synthetic draft", "rule": {"bpm_min": 1}}}
    synthetic_token = "playlist-test"
    headers = {"Authorization": f"Bearer {synthetic_token}"}
    mapper = PlexPathMapper(str(seed.media_directory), "/synthetic/music")
    fake = LocalPlex(mapper, [seed.source_path])
    settings = SimpleNamespace(
        plex_playlist_refresh_existing=False,
        mood_playlist_include_low_confidence=True,
        plex_windows_root=str(seed.media_directory),
        plex_library_key="11",
    )
    monkeypatch.setattr(
        AutomationService, "_configured_plex", lambda _self: (settings, fake, mapper)
    )

    async def call_tool(service: AutomationService) -> dict[str, Any]:
        async with Client(create_mcp_server(service)) as client:
            result = await client.call_tool("plex_playlists_recipes_preview", arguments)
        assert not result.is_error
        return json.loads("".join(getattr(item, "text", "") for item in result.content))

    with closing(AutomationService.open(seed.app_paths)) as service:
        service.scan(selected_files=[seed.source_path])
        expected = service.invoke(operation, arguments)
        assert expected["unsaved"] is True and expected["confirmation_id"] is None
        with TestClient(create_api_app(service, api_token=synthetic_token)) as client:
            response = client.post(
                "/v1/plex/playlists/recipes/preview", json=arguments, headers=headers
            )
            assert response.status_code == 200, response.text
            assert response.json() == expected
        assert asyncio.run(call_tool(service)) == expected

    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: seed.app_paths))
    assert main(["automation", "call", operation, "--input", json.dumps(arguments)]) == 0
    assert json.loads(capsys.readouterr().out) == expected


def test_a_cancelled_preview_ends_before_the_next_question_to_plex(
    playlist_fixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.9 review: the page's outdated preview kept asking Plex about every folder."""

    service, plex, _, ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    data = {"name": "Folk picks", "track_ids": list(ids)}
    recipe_id = ops.save(data)["recipe_id"]
    stopped = threading.Event()
    asked: list[tuple[str, ...]] = []
    read = plex.list_tracks_for_paths

    def answers_one(library: str, *, path_titles: dict[str, str], **more: Any) -> tuple:
        assert more["is_cancelled"]() is False
        asked.append(tuple(path_titles))
        first = dict([next(iter(path_titles.items()))])
        stopped.set()
        assert more["is_cancelled"]() is True
        return read(library, path_titles=first)

    monkeypatch.setattr(plex, "list_tracks_for_paths", answers_one)
    known = PlexTrackKeys()
    look: dict[str, Any] = {"is_cancelled": stopped.is_set, "track_keys": known}
    assert ops.preview(recipe=data, **look)["status"] == "cancelled"
    stopped.clear()
    # Never "no single match": the lookup ended early. A saved recipe's preview does the same.
    assert ops.preview(recipe_id, is_cancelled=stopped.is_set)["status"] == "cancelled"
    assert [len(paths) for paths in asked] == [2, 2]
    # What was answered before the stop is not asked again; the page's answers are its own.
    monkeypatch.setattr(
        plex,
        "list_tracks_for_paths",
        lambda library, *, path_titles, **_: (
            asked.append(tuple(path_titles)) or read(library, path_titles=path_titles)
        ),
    )
    stopped.clear()
    assert [row["id"] for row in ops.preview(recipe=data, **look)["after"]] == list(ids)
    assert ops.preview(recipe=data, **look)["status"] == "ready"
    assert [len(paths) for paths in asked[2:]] == [1]
    assert ops.preview(recipe_id)["status"] == "ready"
    assert len(asked[-1]) == 2
    already = threading.Event()
    already.set()
    count = len(asked)
    assert ops.preview(recipe=data, is_cancelled=already.is_set)["status"] == "cancelled"
    assert len(asked) == count and plex.lists == {} and ops.listing()["changes"] == []


def test_a_preview_run_can_be_cancelled_while_plex_is_asked(
    playlist_fixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex, _, ids, _ = playlist_fixture
    recipe = PlexPlaylistRecipes(service).save({"name": "Folk picks", "track_ids": list(ids)})
    service.operation_runs.background = True
    entered = threading.Event()

    def asks_until_stopped(_library: str, *, is_cancelled: Any, progress: Any, **_: Any) -> tuple:
        progress(1, None, "exact_path")
        entered.set()
        for _wait in range(1_500):
            if is_cancelled():
                return ()
            threading.Event().wait(0.01)
        raise TimeoutError("The run did not pass its Cancel on.")

    monkeypatch.setattr(plex, "list_tracks_for_paths", asks_until_stopped)
    operation = "plex.playlists.recipes.preview"
    run_id = service.submit_operation_run(operation, {"recipe_id": recipe["recipe_id"]})["run_id"]
    assert entered.wait(15)
    running = service.get_operation_run(run_id)
    assert running["progress"]["message"] == "Finding the songs in Plex."
    service.cancel_operation_run(run_id)
    assert service.get_operation_run(run_id, wait_seconds=15)["status"] == "cancelled"


def test_the_list_can_hold_one_recipes_changes_only(playlist_fixture) -> None:
    """0.9.9 review: 50 newer changes of other playlists hid the ones of the recipe shown."""

    service, _, _, ids, _root = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    mine, other = (
        ops.save({"name": name, "track_ids": list(ids)})["recipe_id"]
        for name in ("Folk picks", "Quiet picks")
    )

    def make(recipe_id: str) -> str:
        change = ops.execute(recipe_id, ops.preview(recipe_id)["confirmation_id"])["change_id"]
        ops.undo(change)
        return change

    own = [make(mine)]
    others = [make(other), make(other)]
    own.append(make(mine))
    listed = service.invoke("plex.playlists.recipes.list", {"recipe_id": mine, "limit": 1})
    assert [entry["id"] for entry in listed["changes"]] == own[-1:]
    listed = service.invoke("plex.playlists.recipes.list", {"recipe_id": mine})
    assert [entry["id"] for entry in listed["changes"]] == list(reversed(own))
    assert {entry["started"]["recipe_id"] for entry in listed["changes"]} == {mine}
    assert listed["changes"][0]["state"] == "UNDONE" and len(listed["recipes"]) == 2
    everything = service.invoke("plex.playlists.recipes.list", {})["changes"]
    assert {entry["id"] for entry in everything} == {*own, *others}
    with pytest.raises(ValueError, match="playlist recipe ID"):
        service.invoke("plex.playlists.recipes.list", {"recipe_id": "Folk picks"})


def test_a_random_playlist_and_its_file_keep_their_order_when_songs_come_or_go(
    playlist_fixture,
) -> None:
    """0.9.9: one song more used to draw a new order, so an update rewrote the whole playlist."""

    service, plex, _settings, _ids, root = playlist_fixture
    mapper = PlexPathMapper(str(root), "/synthetic/music")
    rule = {"metadata": [{"field": "filename", "operator": "contains", "value": "Mixed"}]}
    order = {"field": "random", "seed": 49}

    def add(numbers: range) -> None:
        for number in numbers:
            path = root / f"Mixed {number:02d}.mp3"
            shutil.copy2(root / "Other track.mp3", path)
            key = mapper.to_plex(path)
            plex.by_path[key] = PlexTrack(
                str(300 + number), key, path.stem, "Wide Sky", None, None, False
            )
        service.scan(roots=[root])

    add(range(12))
    service.update_settings(
        {
            "media_server_navidrome": NavidromeConnection(
                enabled=True,
                url="https://navidrome.example.test",
                username="listener",
                mappings=(NavidromePathMapping(local_root=str(root), library_id=3),),
            )
        }
    )
    ops = PlexPlaylistRecipes(service)
    listed = {"name": "Mixed", "rule": rule, "sort": order}
    filed = {**listed, "name": "Mixed file", "file_path": str(root / "Mixed.m3u")}
    in_plex, in_file = (ops.save(recipe)["recipe_id"] for recipe in (listed, filed))

    def apply(recipe_id: str) -> dict[str, Any]:
        preview = ops.preview(recipe_id)
        assert preview["status"] == "ready"
        ops.execute(recipe_id, preview["confirmation_id"])
        assert ops.preview(recipe_id)["status"] == "unchanged"
        return preview

    def songs(preview: dict[str, Any]) -> list[str]:
        return [Path(row["path"]).stem for row in preview["after"]]

    first = apply(in_plex)
    assert "new_random_order" not in first  # there was no playlist yet
    drawn = songs(first)
    assert songs(apply(in_file)) == drawn != sorted(drawn)

    # Two songs more and one less: all others stay as they were, in Plex and in the file.
    add(range(12, 14))
    with service.session_factory.begin() as session:
        leaves = session.query(InventoryRecordModel).filter_by(filename="Mixed 05.mp3").one()
        leaves.status = "missing"
    again = apply(in_plex)
    assert len(again["after"]) == 13
    kept = [song for song in drawn if song != "Mixed 05"]
    assert again["new_random_order"] is False
    assert [song for song in songs(again) if song in drawn] == kept
    filed_again = apply(in_file)
    assert filed_again["new_random_order"] is False
    assert songs(filed_again) == songs(again)

    # A playlist drawn before 0.9.9 (or by hand) takes the lasting order once, and says so.
    name, items = plex.lists["7"]
    plex.lists["7"] = (name, items[::-1])
    look = service.invoke("plex.playlists.recipes.preview", {"recipe_id": in_plex})
    assert look["new_random_order"] is True and look["status"] == "ready"
    anew = {**filed, "sort": {**order, "seed": 50}}
    look = ops.preview(in_file, recipe=anew)
    assert look["new_random_order"] is True
    # Another order says nothing of a random one.
    assert "new_random_order" not in ops.preview(in_file, recipe={**filed, "sort": None})


def test_two_field_recipe_keeps_single_sort_documents_unchanged(playlist_fixture):
    service, _, _, ids, _ = playlist_fixture
    ops = PlexPlaylistRecipes(service)
    order = {"field": "format", "then_by": "bpm", "then_descending": True}
    key = ops.save({"name": "Steps", "track_ids": list(ids), "sort": order})["recipe_id"]
    saved = ops.listing(recipe_id=key)["recipes"][0]["sort"]
    assert saved["then_by"] == "bpm" and saved["then_descending"]
    assert len(ops.preview(key)["after"]) == len(ids)


def test_secondary_breaks_only_ties_and_leaves_missing_last():
    from beatneat.application.playlist_recipe_query import playlist_ordered_ids
    from beatneat.domain.playlist_recipe_fields import PlaylistRecipeSort

    class Session:
        def __init__(self):
            self.rows = iter(
                (["b", None, "a", "a", "z", "a", None], ["T", "T", "A", None, None, "A", None])
            )

        def execute(self, _query):
            return enumerate(next(self.rows))

    assert playlist_ordered_ids(
        Session(),
        tuple((i, str(i)) for i in range(7)),
        PlaylistRecipeSort(field="album", then_by="title", then_descending=True),
        include_low_confidence=False,
        fixed_days=30,
    ) == (2, 5, 0, 1, 4, 3, 6)
