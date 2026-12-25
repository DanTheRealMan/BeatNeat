"""0.9.9: the confirmation of Artist names binds the exact Plex artists it merges.

Plex can't undo an artist merge. The confirmation names the artist kept, the artists that join it
and the songs each of them holds; right before a merge, Plex is compared with that, and what
differs is left out with the reason. Synthetic MP3 fixtures and an in-process fake of Plex only.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0746_artist_names import (
    SLASH,
    FakeArtistPlex,
    _library,
    write_mp3,
)

from beatneat.application.plex_integration import PlexUnavailableError
from beatneat.automation import artist_name_operations as operations
from beatneat.automation.artist_name_operations import (
    ArtistNameOperations,
    invalidate_artist_name_model_cache,
)
from beatneat.automation.service import AutomationService

KEPT, JOINING = "31967", "272586"
ACDC, BTO = "k:acdc", "k:bachmanturneroverdrive"
KEPT_OF = {ACDC: KEPT, BTO: "35856"}
JOINING_OF = {ACDC: JOINING, BTO: "40001"}
THUNDERSTRUCK = "/music/AC/AC_DC - Thunderstruck.mp3"


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    invalidate_artist_name_model_cache()
    monkeypatch.setattr(ArtistNameOperations, "verify_delays_seconds", (0.0, 0.0))


def _preview(service: AutomationService, *identities: str, **options: Any) -> dict[str, Any]:
    return service.preview_artist_name_unify(
        identity_ids=list(identities or ("k:acdc",)), synchronize_plex=False, **options
    )


def _execute(
    service: AutomationService, preview: dict[str, Any], *identities: str
) -> dict[str, Any]:
    return service.execute_artist_name_unify(
        confirmation_id=preview["confirmation_id"],
        identity_ids=list(identities or ("k:acdc",)),
        synchronize_plex=False,
    )


def _merge(result: dict[str, Any], identity: str = "k:acdc") -> dict[str, Any]:
    [found] = [item for item in result["plex_artist_merges"] if item["identity_id"] == identity]
    return found


def _merged(plex: FakeArtistPlex) -> list[str]:
    return [path for method, path in plex.writes() if path.endswith("/merge") and method == "PUT"]


def _forget_the_preview() -> None:
    """Another process executes: it never saw the preview's own answer."""

    operations._CONFIRMED_MERGES.clear()


def test_the_preview_names_the_artists_and_counts_their_songs(tmp_path: Path) -> None:
    service, _root, plex = _library(tmp_path, plex_enabled=True)
    plex.album("910", KEPT, "The Razors Edge")
    plex.track("10", "910", THUNDERSTRUCK)
    try:
        preview = _preview(service)
        again = _preview(service)
        plex.purge("3")
        fewer = _preview(service)
        without = _preview(service, merge_plex_artists=False)
        before = len(plex.requests)
        _preview(service, merge_plex_artists=False)
        unasked = len(plex.requests) - before
    finally:
        service.close()

    [planned] = preview["plex_artist_merges_planned"]
    assert planned["identity_id"] == "k:acdc" and planned["canonical"] == "AC/DC"
    kept, [joining] = planned["canonical_item"], planned["duplicate_items"]
    assert (kept["rating_key"], kept["title"], kept["track_count"]) == (KEPT, "AC/DC", 1)
    assert (joining["rating_key"], joining["title"], joining["track_count"]) == (
        JOINING,
        f"AC{SLASH}DC",
        2,
    )
    assert preview["plex_artist_merges_left_out"] == []
    # The songs they hold are part of what is confirmed.
    assert again["confirmation_id"] == preview["confirmation_id"]
    assert fewer["confirmation_id"] != preview["confirmation_id"]
    # Without merges nothing about them is asked or confirmed.
    assert without["plex_artist_merges_planned"] == [] and unasked == 0


def test_a_duplicate_that_appears_after_the_preview_is_not_merged(tmp_path: Path) -> None:
    service, library, plex = _library(tmp_path, plex_enabled=True)
    try:
        preview = _preview(service)
        plex.artist("300001", "AC DC")  # nobody was asked about this one
        result = _execute(service, preview)
    finally:
        service.close()

    merge = _merge(result)
    assert merge["outcome"] == "verified" and merge["duplicate_rating_keys"] == [JOINING]
    [left] = merge["refused"]
    assert (left["rating_key"], left["title"], left["reason"]) == (
        "300001",
        "AC DC",
        "not_confirmed",
    )
    assert "confirmed" in left["message"]
    assert "300001" in plex.artists and JOINING not in plex.artists
    assert result["status"] == "completed"
    assert (library / "AC/AC_DC - Back in Black.mp3").exists()


def test_an_artist_without_a_confirmed_merge_is_never_merged(tmp_path: Path) -> None:
    service, _root, plex = _library(tmp_path, plex_enabled=True)
    del plex.artists[JOINING]
    try:
        preview = _preview(service)
        plex.artist("300001", f"AC{SLASH}DC")
        result = _execute(service, preview)
    finally:
        service.close()

    assert preview["plex_artist_merges_planned"] == []
    merge = _merge(result)
    assert (merge["outcome"], merge["reason"]) == ("skipped", "not_confirmed")
    assert [item["rating_key"] for item in merge["refused"]] == ["300001"]
    assert result["file_count"] == 2
    assert _merged(plex) == [] and "300001" in plex.artists


@pytest.mark.parametrize("change", ["replaced", "renamed", "matched_elsewhere"])
def test_another_artist_to_keep_leaves_the_merge_out(tmp_path: Path, change: str) -> None:
    service, _root, plex = _library(tmp_path, plex_enabled=True)
    try:
        preview = _preview(service)
        if change == "replaced":
            del plex.artists[KEPT]
            plex.artist("31999", "AC/DC", "plex://artist/acdc")
        elif change == "renamed":
            plex.artists[KEPT]["title"] = "AC-DC"
        else:
            plex.artists[KEPT]["guid"] = "plex://artist/another-act"
        result = _execute(service, preview)
    finally:
        service.close()

    merge = _merge(result)
    assert (merge["outcome"], merge["reason"]) == ("changed", "kept_artist_changed")
    assert merge["message"] and merge["duplicate_rating_keys"] == []
    # The files are written all the same; only the merge waits.
    assert result["file_count"] == 2
    assert _merged(plex) == [] and JOINING in plex.artists


@pytest.mark.parametrize("holder", ["joining", "kept"])
def test_songs_that_came_after_the_preview_leave_the_merge_out(tmp_path: Path, holder: str) -> None:
    service, _root, plex = _library(tmp_path, plex_enabled=True)
    plex.album("910", KEPT, "The Razors Edge")
    try:
        preview = _preview(service)
        # A song of the library with the right name, so only the confirmation stops the merge.
        plex.track("10", "902" if holder == "joining" else "910", THUNDERSTRUCK)
        result = _execute(service, preview)
    finally:
        service.close()

    merge = _merge(result)
    assert merge["outcome"] == "changed"
    [left] = merge["refused"]
    reason = "changed_since_preview" if holder == "joining" else "kept_artist_changed"
    assert (left["rating_key"], left["reason"]) == (JOINING, reason)
    assert merge["reason"] == reason and "1 song" in left["message"]
    assert result["file_count"] == 2
    assert _merged(plex) == [] and JOINING in plex.artists


@pytest.mark.parametrize("change", ["renamed", "matched"])
def test_a_joining_artist_that_became_another_is_left_out(tmp_path: Path, change: str) -> None:
    service, _root, plex = _library(tmp_path, plex_enabled=True)
    try:
        preview = _preview(service)
        if change == "renamed":
            plex.artists[JOINING]["title"] = "Ac Dc"
        else:
            # The same online artist as the kept one: until 0.9.8 it merged as a duplicate.
            plex.artists[JOINING]["guid"] = "plex://artist/acdc"
        result = _execute(service, preview)
    finally:
        service.close()

    merge = _merge(result)
    [left] = merge["refused"]
    assert (left["rating_key"], left["reason"]) == (JOINING, "changed_since_preview")
    assert _merged(plex) == [] and JOINING in plex.artists


def test_what_the_run_itself_moves_in_plex_does_not_stop_the_merge(tmp_path: Path) -> None:
    """The run's own Plex update files a renamed song as a new one under either artist, and
    songs it retagged leave the joining artist for the kept one."""

    service, library, plex = _library(tmp_path, plex_enabled=True)
    plex.album("910", KEPT, "Back in Black")
    service.preview_plex_sync = lambda paths, **_kw: {"confirmation_id": "c"}  # type: ignore[method-assign,assignment,misc]

    def sync(paths: list[Path], **_kwargs: Any) -> dict[str, Any]:
        for number, (path, album) in enumerate(zip(sorted(paths), ("902", "910"), strict=True)):
            plex.track(
                str(500 + number), album, "/music/" + "/".join(path.relative_to(library).parts)
            )
        plex.purge("2")
        plex.tracks["3"]["album"] = "910"
        return {"status": "accepted"}

    service.execute_plex_sync = sync  # type: ignore[method-assign,assignment]
    try:
        preview = service.preview_artist_name_unify(identity_ids=["k:acdc"])
        result = service.execute_artist_name_unify(
            confirmation_id=preview["confirmation_id"], identity_ids=["k:acdc"]
        )
    finally:
        service.close()

    merge = _merge(result)
    assert merge["outcome"] == "verified", merge
    assert merge["duplicate_rating_keys"] == [JOINING] and merge["refused"] == []


def test_only_the_merge_that_differs_is_left_out(tmp_path: Path) -> None:
    service, _root, plex = _library(tmp_path, plex_enabled=True)
    identities = ("k:acdc", "k:bachmanturneroverdrive")
    try:
        preview = _preview(service, *identities)
        plex.track("10", "902", THUNDERSTRUCK)
        result = _execute(service, preview, *identities)
    finally:
        service.close()

    assert len(preview["plex_artist_merges_planned"]) == 2
    assert _merge(result)["outcome"] == "changed"
    assert _merge(result, "k:bachmanturneroverdrive")["outcome"] == "verified"
    assert JOINING in plex.artists and "40001" not in plex.artists


def test_another_process_merges_only_what_plex_still_shows(tmp_path: Path) -> None:
    """The preview's answer is not remembered there, so Plex is read again: the same artists
    with the same songs give the same confirmation, anything else refuses before a write."""

    service, library, plex = _library(tmp_path, plex_enabled=True)
    try:
        preview = _preview(service)
        plex.track("10", "902", THUNDERSTRUCK)
        _forget_the_preview()
        with pytest.raises(ValueError, match=r"Plex.*Nothing was written\. Preview again"):
            _execute(service, preview)
        assert not (library / "AC/AC_DC - Back in Black.mp3").exists() and _merged(plex) == []
        plex.purge("10")
        result = _execute(service, preview)
    finally:
        service.close()

    assert _merge(result)["outcome"] == "verified" and JOINING not in plex.artists


def test_an_artist_plex_cannot_list_whole_is_not_planned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.plex_integration import PlexClient, PlexIntegrationError

    service, _root, plex = _library(tmp_path, plex_enabled=True)
    listed = PlexClient.list_artist_tracks

    def unlisted(self: PlexClient, rating_key: str) -> Any:
        if rating_key == JOINING:
            raise PlexIntegrationError("Plex did not list this artist's songs completely.")
        return listed(self, rating_key)

    try:
        monkeypatch.setattr(PlexClient, "list_artist_tracks", unlisted)
        preview = _preview(service)
        monkeypatch.setattr(PlexClient, "list_artist_tracks", listed)
        result = _execute(service, preview)
    finally:
        service.close()

    assert preview["plex_artist_merges_planned"] == []
    [left] = preview["plex_artist_merges_left_out"]
    assert (left["identity_id"], left["rating_key"], left["reason"]) == (
        "k:acdc",
        JOINING,
        "unreadable",
    )
    assert "completely" in left["message"]
    assert _merge(result)["reason"] == "not_confirmed" and JOINING in plex.artists


def test_a_silent_plex_is_asked_once_not_for_every_artist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.plex_integration import PlexClient

    service, _root, _plex = _library(tmp_path, plex_enabled=True)
    asked: list[str] = []

    def silent(_self: PlexClient, rating_key: str) -> Any:
        asked.append(rating_key)
        raise PlexUnavailableError("Plex did not answer.", cause="timeout")

    monkeypatch.setattr(PlexClient, "list_artist_tracks", silent)
    monkeypatch.setattr(operations, "PLEX_MERGE_READ_WORKERS", 1)
    try:
        preview = _preview(service, "k:acdc", "k:bachmanturneroverdrive", "k:eagles")
    finally:
        service.close()

    assert len(asked) == 1
    assert preview["confirmation_id"] and preview["plex_artist_merges_planned"] == []
    assert {item["reason"] for item in preview["plex_artist_merges_left_out"]} == {"unreadable"}
    assert {item["identity_id"] for item in preview["plex_artist_merges_left_out"]} == {
        "k:acdc",
        "k:bachmanturneroverdrive",
        "k:eagles",
    }


def test_without_an_artist_to_keep_nothing_is_merged_yet(tmp_path: Path) -> None:
    """Plex lists no artist of the chosen spelling: which one it makes later can't be named in
    the question, so the merge waits for the next preview."""

    service, _root, plex = _library(tmp_path, plex_enabled=True)
    service.set_artist_name_override("Ac-Dc", identity_id="k:acdc")
    del plex.artists[KEPT]
    try:
        preview = _preview(service)
        plex.artist("300001", "Ac-Dc")
        result = _execute(service, preview)
        for item in result["renamed_paths"]:  # Plex's next scan reads the new names
            old, new = ("/music/AC/" + Path(item[side]).name for side in ("from", "to"))
            for track in plex.tracks.values():
                track["file"] = new if track["file"] == old else track["file"]
        invalidate_artist_name_model_cache()
        later = _preview(service)
        merged = _execute(service, later)
    finally:
        service.close()

    assert preview["plex_artist_merges_planned"] == []
    [left] = preview["plex_artist_merges_left_out"]
    assert (left["identity_id"], left["reason"]) == ("k:acdc", "no_canonical_plex_artist")
    assert "Ac-Dc" in left["message"]
    assert _merge(result)["reason"] == "not_confirmed"
    assert [
        item["rating_key"] for item in later["plex_artist_merges_planned"][0]["duplicate_items"]
    ] == [JOINING]
    assert _merge(merged)["outcome"] == "verified" and JOINING not in plex.artists


def test_a_run_plans_no_more_merges_than_it_does(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Until 0.9.8 the question counted every artist, and the run merged only the first ones."""

    monkeypatch.setattr(operations, "MAX_PLEX_MERGES", 1)
    service, _root, plex = _library(tmp_path, plex_enabled=True)
    # The first identity has nothing to merge, so it doesn't use the one place up.
    del plex.artists[JOINING]
    identities = ("k:acdc", "k:bachmanturneroverdrive", "k:missyelliott")
    try:
        preview = _preview(service, *identities)
        result = _execute(service, preview, *identities)
    finally:
        service.close()

    [planned] = preview["plex_artist_merges_planned"]
    assert planned["identity_id"] == "k:bachmanturneroverdrive"
    [left] = preview["plex_artist_merges_left_out"]
    assert (left["identity_id"], left["reason"]) == ("k:missyelliott", "merge_limit")
    assert _merge(result, "k:bachmanturneroverdrive")["outcome"] == "verified"
    assert _merge(result, "k:missyelliott")["reason"] == "not_confirmed"
    assert "251358" in plex.artists and "40001" not in plex.artists


def _during_the_first_merge(monkeypatch: pytest.MonkeyPatch, change: Callable[[], object]) -> None:
    """``change`` happens in Plex while the first artist is merged."""

    whole = ArtistNameOperations._execute_artist_merge
    merges = {"count": 0}

    def merge(self: ArtistNameOperations, client: Any, plan: Any, **kwargs: Any) -> Any:
        outcome = whole(self, client, plan, **kwargs)
        merges["count"] += 1
        if merges["count"] == 1:
            change()
        return outcome

    monkeypatch.setattr(ArtistNameOperations, "_execute_artist_merge", merge)


@pytest.mark.parametrize("changed", ["joining title", "joining match", "kept title", "new song"])
def test_an_artist_that_changes_during_another_merge_is_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changed: str
) -> None:
    """Plex has no Undo of an artist merge, so each is compared again just before its own."""

    service, _root, plex = _library(tmp_path, plex_enabled=True)
    try:
        preview = _preview(service, ACDC, BTO)
        first, second = [item["identity_id"] for item in preview["plex_artist_merges_planned"]]
        entry = plex.artists[(KEPT_OF if changed == "kept title" else JOINING_OF)[second]]

        def change() -> None:
            if changed.endswith("title"):
                entry["title"] = "Somebody Else"
            elif changed.endswith("match"):
                entry["guid"] = "plex://artist/somebody-else"
            else:
                album = next(
                    key for key, item in plex.albums.items() if item["artist"] == JOINING_OF[second]
                )
                plex.track("10", album, "/music/AC/Another song.mp3")

        _during_the_first_merge(monkeypatch, change)
        result = _execute(service, preview, ACDC, BTO)
    finally:
        service.close()

    assert _merge(result, first)["outcome"] == "verified"
    merge = _merge(result, second)
    assert merge["outcome"] == "changed"
    assert merge["message"].endswith("than were confirmed; not merged.")
    assert [item["rating_key"] for item in merge["refused"]] == [JOINING_OF[second]]
    assert merge["refused"][0]["reason"] in {"changed_since_preview", "kept_artist_changed"}
    assert JOINING_OF[second] in plex.artists and len(_merged(plex)) == 1
    assert result["status"] == "attention"


def test_plex_that_stops_answering_before_a_merge_leaves_it_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.plex_integration import PlexClient

    service, _root, plex = _library(tmp_path, plex_enabled=True)
    try:
        preview = _preview(service)

        def silent(_self: PlexClient, _rating_keys: Any) -> Any:
            raise PlexUnavailableError("Plex did not answer.", cause="timeout")

        monkeypatch.setattr(PlexClient, "read_artists", silent)
        result = _execute(service, preview)
    finally:
        service.close()

    merge = _merge(result)
    assert merge["outcome"] == "failed"
    assert merge["message"] == (
        "Plex did not list the artist's items just before the merge, so nothing was merged: "
        "Plex did not answer."
    )
    assert _merged(plex) == [] and JOINING in plex.artists


def test_an_artist_joined_by_a_preferred_spelling_is_merged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its name has nothing in common with the kept one's, so only the confirmed entry of Plex
    says that it belongs to the merge."""

    service, library, plex = _library(tmp_path, plex_enabled=True)
    configured = service._configured_plex()
    settings = configured[0].model_copy(
        update={"artist_name_preferred_spellings": "Acca Dacca = AC/DC"}
    )
    monkeypatch.setattr(service, "_settings", lambda: settings)
    monkeypatch.setattr(service, "_configured_plex", lambda **_kw: (settings, *configured[1:]))
    write_mp3(
        library / "AC/Acca Dacca - Live Wire.mp3",
        title="Live Wire",
        artist="Acca Dacca",
        album_artist="Acca Dacca",
        album="High Voltage",
    )
    service.scan(roots=[library])
    invalidate_artist_name_model_cache()
    plex.artist("555", "Acca Dacca")
    plex.album("955", "555", "High Voltage")
    plex.track("55", "955", "/music/AC/Acca Dacca - Live Wire.mp3")
    try:
        preview = _preview(service)
        result = _execute(service, preview)
    finally:
        service.close()

    [planned] = preview["plex_artist_merges_planned"]
    assert {item["rating_key"] for item in planned["duplicate_items"]} == {JOINING, "555"}
    merge = _merge(result)
    assert merge["outcome"] == "verified", merge
    assert set(merge["duplicate_rating_keys"]) == {JOINING, "555"} and merge["refused"] == []
    assert "555" not in plex.artists and JOINING not in plex.artists


def test_an_artist_plex_removed_itself_has_nothing_left_to_merge(tmp_path: Path) -> None:
    """The files' new names empty an entry, and Plex removes it: nothing is left to do for it,
    and the result says so."""

    service, _root, plex = _library(tmp_path, plex_enabled=True)
    try:
        preview = _preview(service)
        for song in ("2", "3"):
            plex.purge(song)
        del plex.albums["902"], plex.artists[JOINING]
        result = _execute(service, preview)
    finally:
        service.close()

    merge = _merge(result)
    assert (merge["outcome"], merge["reason"], merge["refused"]) == (None, "already_gone", [])
    assert merge["already_gone"] == [{"rating_key": JOINING, "title": f"AC{SLASH}DC"}]
    assert result["status"] == "completed" and _merged(plex) == []
