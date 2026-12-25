"""0.9.9: a merge in Plex has no Undo, so each one is read once more just before it.

A batch can take long. An album or artist that changes while the others are merged is left out and
named; the others go on. Synthetic files and fake Plex servers only.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation import test_v0762_plex_artist_repair as v0762
from tests.unit.automation.test_v0744_plex_album_duplicates import (
    FakeAlbumPlex,
    _library,
    write_track,
)
from tests.unit.automation.test_v0762_plex_artist_repair import ALAN
from tests.unit.automation.test_v0763_plex_artist_merge import MergingPlex, _alan_library

from beatneat.application.plex_integration import PlexClient, PlexIntegrationError
from beatneat.automation import AutomationService
from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache
from beatneat.automation.plex_album_duplicate_operations import (
    PlexAlbumDuplicateOperations,
    invalidate_album_catalog_cache,
)
from beatneat.automation.plex_artist_merge_operations import PlexArtistMergeOperations
from beatneat.automation.plex_artist_repair_operations import (
    PlexArtistRepairOperations,
    invalidate_plex_artist_cache,
)
from beatneat.db.plex_album_merge_repository import PlexAlbumMergeEventStore

REVOLVER = "100:revolver"
DANCE = "300:essentialdance2000"


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    invalidate_album_catalog_cache()
    invalidate_plex_artist_cache()
    invalidate_artist_name_model_cache()
    monkeypatch.setattr(PlexAlbumDuplicateOperations, "verify_delays_seconds", (0.0,))
    for operations in (PlexArtistRepairOperations, PlexArtistMergeOperations):
        monkeypatch.setattr(operations, "verify_delays_seconds", (0.0,))
        monkeypatch.setattr(operations, "unmatch_delays_seconds", (0.0,))
    monkeypatch.setattr(PlexArtistMergeOperations, "merge_verify_delays_seconds", (0.0,))
    monkeypatch.setattr(v0762, "FakePlex", MergingPlex)


def during_the_first_merge(monkeypatch: pytest.MonkeyPatch, change: Callable[[], None]) -> None:
    """``change`` happens in Plex while the first album or artist is merged."""

    real = PlexClient.merge_metadata_items
    waiting = [change]

    def merge(self: PlexClient, primary: str, duplicates: Sequence[str]) -> Any:
        result = real(self, primary, duplicates)
        if waiting:
            waiting.pop()()
        return result

    monkeypatch.setattr(PlexClient, "merge_metadata_items", merge)


def gains_a_track(plex: FakeAlbumPlex, _music: Path) -> None:
    plex.track("97", "302", "/music/Club Style/Somebody Else - Unseen.mp3")


def moves(plex: FakeAlbumPlex, _music: Path) -> None:
    plex.tracks["11"]["file"] = "/music/Elsewhere/DJ Skribble - Wanna Be.mp3"


def has_another_title(plex: FakeAlbumPlex, _music: Path) -> None:
    plex.albums["302"]["title"] = "Something Else"


def is_gone(plex: FakeAlbumPlex, _music: Path) -> None:
    plex.albums.pop("302")
    plex.tracks.pop("11")


def has_a_new_copy(plex: FakeAlbumPlex, _music: Path) -> None:
    plex.album("309", "300", "DJ Skribble", "Essential Dance 2000")
    plex.track("96", "309", "/music/Club Style/DJ Skribble - Newer.mp3")


@pytest.mark.parametrize(
    "change", [gains_a_track, moves, has_another_title, is_gone, has_a_new_copy]
)
def test_an_album_that_changes_during_the_merges_is_left_out(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: Callable[[FakeAlbumPlex, Path], None],
) -> None:
    service, plex, music = _library(tmp_path)
    preview = service.preview_plex_album_consolidation([REVOLVER, DANCE])
    during_the_first_merge(monkeypatch, lambda: change(plex, music))
    result = service.execute_plex_album_consolidation(
        [REVOLVER, DANCE], confirmation_id=preview["confirmation_id"]
    )
    assert plex.merges == [("201", ["202", "203"])]
    assert [group["outcome"] for group in result["groups"]] == ["verified", "changed"]
    left = result["groups"][1]
    assert (left["artist"], left["title"]) == ("DJ Skribble", "Essential Dance 2000")
    assert left["operation_id"] is None and "not merged" in left["message"]
    assert (result["status"], result["changed_count"]) == ("attention", 1)
    # Nothing was sent for it, so the journal has no merge of it.
    journal = PlexAlbumMergeEventStore(service.session_factory).list_recent(limit=10)
    assert [operation.group_id for operation in journal] == [REVOLVER]


def test_an_album_plex_does_not_list_again_is_not_merged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex, _music = _library(tmp_path)
    preview = service.preview_plex_album_consolidation([REVOLVER, DANCE])

    def stop_listing() -> None:
        def unreadable(*_args: Any, **_options: Any) -> Any:
            raise PlexIntegrationError("Plex did not answer.")

        monkeypatch.setattr(PlexClient, "list_albums_of_artist", unreadable)

    during_the_first_merge(monkeypatch, stop_listing)
    result = service.execute_plex_album_consolidation(
        [REVOLVER, DANCE], confirmation_id=preview["confirmation_id"]
    )
    assert plex.merges == [("201", ["202", "203"])]
    assert [group["outcome"] for group in result["groups"]] == ["unverified", "failed"]
    assert "nothing was merged: Plex did not answer." in result["groups"][1]["message"]


def test_the_folders_of_one_album_are_merged_one_after_the_other(tmp_path: Path) -> None:
    """The first merge takes a copy away that the second one's plan still knows."""

    service, plex, music = _library(tmp_path)
    for album, track, path in (
        ("204", "91", "Main Library/Beatles/Revolver/04 Extra.mp3"),
        ("205", "92", "Collection/Beatles, The/Revolver/Extra Two.mp3"),
    ):
        plex.album(album, "100", "The Beatles", "Revolver", year=1966)
        write_track(
            music / path,
            album="Revolver",
            album_artist="The Beatles",
            title=f"Extra {album}",
            release_group="72d15666-99a7-321e-b1f3-a3f8c09dff9f",
        )
        plex.track(track, album, f"/music/{path}")
    preview = service.preview_plex_album_consolidation([REVOLVER])
    result = service.execute_plex_album_consolidation(
        [REVOLVER], confirmation_id=preview["confirmation_id"]
    )
    assert plex.merges == [("201", ["204"]), ("202", ["205"])]
    assert result["status"] == "completed" and result["changed_count"] == 0


def test_a_copy_that_moved_is_not_the_one_that_was_confirmed(tmp_path: Path) -> None:
    service, plex, music = _library(tmp_path)
    preview = service.preview_plex_album_consolidation([DANCE])
    moves(plex, music)
    with pytest.raises(ValueError, match="changed since the preview"):
        service.execute_plex_album_consolidation(
            [DANCE], confirmation_id=preview["confirmation_id"]
        )
    assert not plex.merges


def test_the_look_before_a_merge_never_reads_the_library(tmp_path: Path) -> None:
    service, plex, _music = _library(tmp_path)
    preview = service.preview_plex_album_consolidation([DANCE])
    plex.requests.clear()
    service.execute_plex_album_consolidation([DANCE], confirmation_id=preview["confirmation_id"])
    paths = [path for method, path, _headers in plex.requests if method == "GET"]
    # The plan again, the look before the merge, and the check after it: albums of one artist and
    # the tracks of its copies.
    assert len(paths) == 3 + 3 + 3
    before = plex.requests.index(next(call for call in plex.requests if call[0] == "PUT"))
    assert before == 6


# Artists -----------------------------------------------------------------------------------------


def two_artists(tmp_path: Path) -> tuple[AutomationService, MergingPlex, list[str]]:
    """Alan O\u2019Day twice, and a second artist twice; the keys to merge, in order."""

    service, plex, library = _alan_library(tmp_path)
    for name, folder in (("One", "Pines A"), ("Two", "Pines B")):
        v0762.write_mp3(
            library / folder / f"{name}.mp3",
            title=name,
            artist="Glass Pines",
            album_artist="Glass Pines",
            album=f"Side {name}",
        )
    service.scan(roots=[library])
    plex.artist("700", "Glass Pines", "local://700")
    plex.artist("701", "Glass Pines", "local://701")
    plex.album("7000", "700", "Side One")
    plex.album("7010", "701", "Side Two")
    plex.track("71", "7000", "/music/Pines A/One.mp3")
    plex.track("72", "7010", "/music/Pines B/Two.mp3")
    return service, plex, ["249728", "700"]


def test_an_artist_that_changes_during_the_merges_is_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex, keys = two_artists(tmp_path)
    preview = service.preview_plex_artist_merge(keys)
    assert preview["group_count"] == 2
    during_the_first_merge(
        monkeypatch, lambda: plex.track("73", "7010", "/music/Pines B/Three.mp3")
    )
    result = service.execute_plex_artist_merge(keys, confirmation_id=preview["confirmation_id"])
    assert [group["outcome"] for group in result["groups"]] == ["verified", "changed"]
    assert result["groups"][1]["canonical"] == "Glass Pines"
    assert (result["merged_count"], result["changed_count"]) == (1, 1)
    assert result["status"] == "attention" and "701" in plex.artists


def test_an_artist_that_gets_a_third_item_during_the_merges_is_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex, keys = two_artists(tmp_path)
    preview = service.preview_plex_artist_merge(keys)
    during_the_first_merge(monkeypatch, lambda: plex.artist("702", "Glass Pines", "local://702"))
    result = service.execute_plex_artist_merge(keys, confirmation_id=preview["confirmation_id"])
    assert [group["outcome"] for group in result["groups"]] == ["verified", "changed"]
    assert {"700", "701", "702"} <= plex.artists.keys()


def test_an_item_added_after_the_audit_stops_the_merge_of_its_artist_only(tmp_path: Path) -> None:
    service, plex, keys = two_artists(tmp_path)
    service.audit_plex_artists(classes=["duplicate_items"])
    plex.artist("555", ALAN, "local://555")
    plex.artist("556", "Somebody New", "local://556")
    preview = service.preview_plex_artist_merge(keys)
    assert [group["canonical"] for group in preview["groups"]] == ["Glass Pines"]
    [refused] = preview["refused"]
    assert refused["reason"] == "new_item" and refused["new_rating_keys"] == ["555"]
    assert refused["requested_rating_keys"] == ["249728"]


def test_a_stopped_merge_names_the_artists_it_did_not_start(tmp_path: Path) -> None:
    service, plex, keys = two_artists(tmp_path)
    preview = service.preview_plex_artist_merge(keys)
    result = service.execute_plex_artist_merge(
        keys,
        confirmation_id=preview["confirmation_id"],
        is_cancelled=lambda: "310614" not in plex.artists,
    )
    assert result["cancelled"] and result["remaining_rating_keys"] == ["700"]
