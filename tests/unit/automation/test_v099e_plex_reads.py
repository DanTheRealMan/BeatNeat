"""0.9.9: what the redesigned Plex tools read after a change, and what an audit tells them.

* An album group says how its copies are merged when a folder holds two of them and another folder
  one more.
* A few artist items can be read again as an audit lists them, without every track of the library.
* An Undo of repairs says which items can be tried again.
* Filing split compilations drops the kept album list: Plex joins albums there.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation import test_v0762_plex_artist_repair as v0762
from tests.unit.automation import test_v0763_plex_artist_merge as v0763
from tests.unit.automation import test_v0789_va_splits as va
from tests.unit.automation.test_v0744_plex_album_duplicates import _library as _albums
from tests.unit.automation.test_v0744_plex_album_duplicates import write_track
from tests.unit.automation.test_v0789_va_splits import world  # noqa: F401

from beatneat.application.plex_integration import PlexIntegrationError
from beatneat.automation import plex_album_duplicate_operations as albums
from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache
from beatneat.automation.plex_artist_merge_operations import PlexArtistMergeOperations
from beatneat.automation.plex_artist_repair_operations import (
    PlexArtistRepairOperations,
    invalidate_plex_artist_cache,
)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    albums.invalidate_album_catalog_cache()
    invalidate_plex_artist_cache()
    invalidate_artist_name_model_cache()
    for kind in (PlexArtistRepairOperations, PlexArtistMergeOperations):
        monkeypatch.setattr(kind, "verify_delays_seconds", (0.0, 0.0))
        monkeypatch.setattr(kind, "unmatch_delays_seconds", (0.0, 0.0))
    monkeypatch.setattr(PlexArtistMergeOperations, "merge_verify_delays_seconds", (0.0, 0.0))


def test_a_group_with_copies_in_several_folders_says_what_is_merged_and_what_stays(
    tmp_path: Path,
) -> None:
    service, plex, music = _albums(tmp_path)
    before = {item["title"]: item for item in service.audit_plex_album_duplicates()["items"]}
    assert all(item["same_folder_parts"] is None for item in before.values())
    plex.album("204", "100", "The Beatles", "Revolver", year=1966)
    write_track(
        music / "Main Library/Beatles/Revolver/04 Extra.mp3",
        album="Revolver",
        album_artist="The Beatles",
        title="Extra",
        release_group="72d15666-99a7-321e-b1f3-a3f8c09dff9f",
    )
    plex.track("91", "204", "/music/Main Library/Beatles/Revolver/04 Extra.mp3")
    listed = service.audit_plex_album_duplicates(refresh=True)["items"]
    group = next(item for item in listed if item["title"] == "Revolver")
    [part] = group["same_folder_parts"]["merged"]
    assert (part["primary_rating_key"], part["duplicate_rating_keys"]) == ("201", ["204"])
    assert group["same_folder_parts"]["staying_rating_keys"] == ["202", "203"]
    # The plan merges exactly that.
    [planned] = service.preview_plex_album_consolidation([group["group_id"]])["groups"]
    assert planned["primary"]["rating_key"] == "201"
    assert [item["rating_key"] for item in planned["duplicates"]] == ["204"]
    # One group alone, from the album list of its artist.
    settings, client, mapper = service._configured_plex()
    alone = service._plex_album_duplicates().artist_groups(
        client, mapper, settings, ["100"], group_ids=[group["group_id"]]
    )
    [found] = alone["items"]
    assert found == {name: group[name] for name in found}


@pytest.mark.parametrize("kind", ["repairs", "merge"])
def test_a_few_artist_items_are_read_as_the_audit_lists_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    if kind == "merge":
        monkeypatch.setattr(v0762, "FakePlex", v0763.MergingPlex)
        service, plex, _music = v0763._alan_library(tmp_path)
    else:
        service, plex, _music = v0762._library(tmp_path)
    audit = v0762._items(service.audit_plex_artists(limit=100))
    plex.requests.clear()
    for key, item in audit.items():
        found = v0762._items({"items": service._plex_artists().items_now([key])})
        assert found[key] == item
        # The other items of the same artist come along, and nothing else.
        assert set(found) == {key, *(other["rating_key"] for other in item["other_items"])}
    # Neither the artists nor the tracks of the library are listed again.
    assert not any(path.startswith("/library/sections") for _method, path, _q in plex.requests)
    plex.artists.pop("500")
    assert service._plex_artists().items_now(["500"]) == []


def test_an_undo_says_which_items_can_be_tried_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex, _music = v0762._library(tmp_path)
    plan = service.preview_plex_artist_repair(["185471"])
    repaired = service.execute_plex_artist_repair(
        ["185471"], confirmation_id=plan["confirmation_id"]
    )
    batch = repaired["undo"]["batch_id"]
    # A failed preflight read has not spent the single-use field receipt.
    # A refused PUT is different: even if the old value still appears, no
    # second request may be sent under that receipt.
    with monkeypatch.context() as unavailable:
        original = plex.__class__.__call__

        def no_locks(self: Any, method: str, url: str, *args: Any) -> bytes:
            if method == "GET" and "/library/metadata/185471?skipRefresh=1" in url:
                raise PlexIntegrationError("No lock details.")
            return original(self, method, url, *args)

        unavailable.setattr(type(plex), "__call__", no_locks)
        [item] = service.undo_plex_artist_repair(batch)["items"]
        assert (item["outcome"], item["can_retry"]) == ("failed", True)

    settings, client, mapper = service._configured_plex()
    with monkeypatch.context() as offline:

        def silent(_keys: Any) -> Any:
            raise PlexIntegrationError("No answer.")

        offline.setattr(client, "read_artist_details", silent, raising=False)
        offline.setattr(service, "_configured_plex", lambda **_k: (settings, client, mapper))
        [item] = service.undo_plex_artist_repair(batch)["items"]
        assert (item["outcome"], item["can_retry"]) == ("failed", True)
    [item] = service.undo_plex_artist_repair(batch)["items"]
    assert item["outcome"] == "undone" and "can_retry" not in item


def test_an_attempted_artist_undo_is_never_sent_twice(tmp_path: Path) -> None:
    service, plex, _music = v0762._library(tmp_path)
    plan = service.preview_plex_artist_repair(["185471"])
    repaired = service.execute_plex_artist_repair(
        ["185471"], confirmation_id=plan["confirmation_id"]
    )
    batch = repaired["undo"]["batch_id"]
    plex.refuse_edits = True
    [item] = service.undo_plex_artist_repair(batch)["items"]
    assert item["outcome"] == "failed" and not item.get("can_retry")
    count = len(plex.writes())
    plex.refuse_edits = False
    [again] = service.undo_plex_artist_repair(batch)["items"]
    assert again["outcome"] == "failed" and not again.get("can_retry")
    assert len(plex.writes()) == count


def test_filing_split_compilations_drops_the_kept_album_list(
    world: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    files = va._jukebox(world)
    service = world.service
    plan = service.preview_plex_various_artists_splits_repair(folders=[str(files["guy"].parent)])
    dropped: list[bool] = []
    real = albums.invalidate_album_catalog_cache
    monkeypatch.setattr(
        "beatneat.automation.plex_va_split_operations.invalidate_album_catalog_cache",
        lambda: (dropped.append(True), real())[1],
    )
    service.execute_plex_various_artists_splits_repair(
        plan["paths"], confirmation_id=plan["confirmation_id"]
    )
    assert dropped
