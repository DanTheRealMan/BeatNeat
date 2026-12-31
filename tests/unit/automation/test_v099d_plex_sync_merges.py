"""0.9.9: a sync merges no album in Plex that Sync to Plex has not listed.

A merge has no Undo, so the page names every one before the question. The service can still leave
a listed one alone; the page then says that it is still split. The Plex server is the
in-process stand-in of ``test_v0749_plex_album_splits``; synthetic MP3 files only."""

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation import test_v0749_plex_album_splits as splits

from beatneat.application.activity_feed import _tool_entries, read_activity
from beatneat.automation.plex_album_duplicate_operations import invalidate_album_catalog_cache
from beatneat.ui import messages_tools_plex as msg
from beatneat.ui.plex_sync_rows import needs_review, sync_review
from beatneat.ui.plex_sync_table import SyncRowsModel


class DatedPlex(splits.SplittingPlex):
    """Each track has the date an update sends, as Plex shows it."""

    def _edit(self, query: dict[str, list[str]]) -> None:
        super()._edit(query)
        if "originallyAvailableAt.value" in query:
            self.tracks[query["id"][0]]["date"] = query["originallyAvailableAt.value"][0]

    def _track_item(self, key: str) -> dict[str, Any]:
        item = super()._track_item(key)
        if date := self.tracks[key].get("date"):
            item["originallyAvailableAt"] = date
        return item


# The stand-in's own fixture: no waiting between the checks of a sync.
_fast = splits._fast


@pytest.mark.parametrize(
    ("years", "in_preview", "merged"),
    [
        pytest.param((1994, 1994), True, True, id="the dates agree"),
        # The dates keep the parts apart until they are sent; the comparison lists it all the same.
        pytest.param((1999, 1999), True, True, id="the sync corrects the dates"),
        # The rules that keep two releases of an album apart decide at the end.
        pytest.param((1994, 1999), True, False, id="two albums of different years"),
    ],
)
def test_every_album_a_sync_merges_is_listed_before(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    years: tuple[int, int],
    in_preview: bool,
    merged: bool,
) -> None:
    monkeypatch.setattr(splits, "SplittingPlex", DatedPlex)
    service, library, plex = splits._service(tmp_path, splits._buddha())
    paths = sorted((library / "Blink 182/Buddha").glob("*.mp3"))
    blink = plex.artist("Blink")
    parts = [plex.album(blink, "Buddha", year=year) for year in years]
    for index, path in enumerate(paths):
        plex.track(parts[index % 2], path)
    try:
        preview = service.preview_plex_sync(paths)
        review = sync_review(preview)
        result = service.execute_plex_sync(
            paths, confirmation_id=str(preview["confirmation_id"]), merges_confirmed=True
        )
    finally:
        service.close()
        invalidate_album_catalog_cache()

    [listed] = [row for row in review.rows if row.kind == "split"]
    assert (listed.title, listed.plex_value) == ("Buddha", "2 albums")
    assert {review.tracks[track].path for track in listed.tracks} == {str(path) for path in paths}
    assert set(review.merging) == set(listed.tracks)
    selection = SyncRowsModel()
    selection.set_review(review)
    # Every change starts ticked but the merge.
    assert [row for row in review.sent if not selection.ticked(row)] == [listed]
    assert bool(preview["album_split_merges"]) is in_preview
    if merged:
        assert set(result["sent_paths"]) == set(map(str, paths))
        assert {
            r["path"]
            for r in result["sync_rows"]
            if r["field"] == "album_merge" and r["state"] == "verified"
        } == set(map(str, paths))
    assert len(plex.merges) == int(merged), result
    assert len({plex.album_of(path) for path in paths}) == (1 if merged else 2)
    left = [
        (row.title, row.label) for row in needs_review(result, review).rows if row.kind != "sent"
    ]
    assert left == ([] if merged else [("Buddha", msg.PLEX_SYNC_STILL_SPLIT())])


# Only what was confirmed, or the owner's rule for one folder -------------------------------------


def _split_library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, files: dict[str, dict[str, Any]] | None = None
) -> tuple[Any, DatedPlex, list[Path], str]:
    """The album in one container of Plex, with one wrong title to correct."""

    monkeypatch.setattr(splits, "SplittingPlex", DatedPlex)
    service, library, plex = splits._service(tmp_path, files or splits._buddha())
    paths = sorted(library.rglob("*.mp3"))
    artist = plex.artist("Blink")
    album = plex.album(artist, "Buddha", year=1994)
    for path in paths:
        key = plex.track(album, path)
    plex.tracks[key]["title"] = "Old title"
    return service, plex, paths, artist


def _split(plex: DatedPlex, artist: str, paths: list[Path]) -> None:
    """Plex files these tracks into a second container of the album."""

    second = plex.album(artist, "Buddha", year=1994)
    wanted = {splits.Mapper(plex.library).to_plex(path) for path in paths}
    for track in plex.tracks.values():
        if track["file"] in wanted:
            track["album"] = second


@pytest.mark.parametrize("folder", [False, True])
def test_an_album_split_after_the_comparison_is_never_merged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, folder: bool
) -> None:
    """The confirmed list is up to 5 minutes old; Plex can split an album in between."""

    service, plex, paths, artist = _split_library(tmp_path, monkeypatch)
    root = plex.library
    try:
        preview = (
            service.preview_plex_folder_sync([root]) if folder else service.preview_plex_sync(paths)
        )
        review = sync_review(preview)
        assert preview["album_split_merges"] == [] and not review.merging
        _split(plex, artist, paths[:2])
        confirmed: dict[str, Any] = {"confirmation_id": str(preview["confirmation_id"])}
        result = (
            service.execute_plex_folder_sync([root], **confirmed)
            if folder
            else service.execute_plex_sync(paths, **confirmed, merges_confirmed=True)
        )
        # A new comparison names the album; then a sync merges it.
        again = service.preview_plex_sync(paths)
    finally:
        service.close()
        invalidate_album_catalog_cache()

    assert plex.merges == []
    [skipped] = result["album_consolidation_skipped_items"]
    assert skipped["reason"] == "unconfirmed"
    assert [
        (row.title, row.label) for row in needs_review(result, review).rows if row.kind != "sent"
    ] == [("Buddha", msg.PLEX_SYNC_STILL_SPLIT())]
    [listed] = again["album_split_merges"]
    assert listed["album"] == "Buddha" and sync_review(again).merging


def test_tracks_that_a_sync_moves_still_join_the_album_that_is_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Their confirmed rows name the album. Without that, see ``test_v0910_own_album_splits``."""

    monkeypatch.setattr(splits, "SplittingPlex", DatedPlex)
    service, library, plex = splits._service(tmp_path, splits._buddha())
    paths = sorted(library.rglob("*.mp3"))
    there = plex.album(plex.artist("Blink"), "Buddha", year=1994)
    other = plex.album(plex.artist("Blink feat. Someone"), "Buddha", year=1994)
    for index, path in enumerate(paths):
        plex.track(there if index < 2 else other, path)
    try:
        preview = service.preview_plex_sync(paths)
        review = sync_review(preview)
        service.execute_plex_sync(
            paths, confirmation_id=str(preview["confirmation_id"]), merges_confirmed=True
        )
    finally:
        service.close()
        invalidate_album_catalog_cache()

    assert {plex.album_of(path) for path in paths} == {there}
    joins = {row.joins for row in review.rows if row.label == msg.PLEX_SYNC_ALBUM_ARTIST()}
    assert joins == {msg.PLEX_SYNC_JOINS(album="Buddha")} and not review.merging


def test_activity_names_the_albums_that_a_follow_up_merged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(splits, "SplittingPlex", DatedPlex)
    service, library, plex = splits._service(tmp_path, splits._buddha())
    paths = sorted(library.rglob("*.mp3"))
    artist = plex.artist("Blink")
    parts = [plex.album(artist, "Buddha", year=1994) for _part in range(2)]
    for index, path in enumerate(paths):
        plex.track(parts[index % 2], path)
    options: dict[str, Any] = {"automatic_followup": True, "scan_required": False}
    try:
        preview = service.preview_plex_sync(paths, **options)
        service.execute_plex_sync(paths, confirmation_id=str(preview["confirmation_id"]), **options)
        named = [
            entry.title
            for entry in _tool_entries(service.session_factory, ())
            if entry.journal == "plex_album_merge"
        ]
    finally:
        service.close()
        invalidate_album_catalog_cache()

    assert len(plex.merges) == 1
    assert len(named) == 1 and "Blink · Buddha" in named[0]


def test_merge_interrupted_at_dispatch_is_visible_on_every_member(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Interrupted(BaseException):
        pass

    service, plex, paths, artist = _split_library(tmp_path, monkeypatch)
    _split(plex, artist, paths[:1])
    client = service._configured_plex()[1]
    merge = client.merge_metadata_items

    def interrupted(*args: Any) -> None:
        merge(*args)
        raise Interrupted()

    monkeypatch.setattr(client, "merge_metadata_items", interrupted)
    try:
        preview = service.preview_plex_sync(paths)
        with pytest.raises(Interrupted):
            service.execute_plex_sync(
                paths, confirmation_id=preview["confirmation_id"], merges_confirmed=True
            )
        [entry] = [
            e for e in read_activity(service.session_factory).entries if e.source == "plex_sync"
        ]
        assert plex.merges and len(entry.tracks) == len(paths)
        assert all("not confirmed" in track.detail for track in entry.tracks)
    finally:
        service.close()
        invalidate_album_catalog_cache()
