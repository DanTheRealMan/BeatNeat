"""v0.7.63: duplicate Plex artist items merged into one; Plex's omitted sort title verified.

The synthetic Plex of the 0.7.62 tests (``FakePlex``) gains Plex's merge (``PUT
/library/metadata/{primary}/merge?ids=``: the duplicates' albums move under the primary, the
duplicates are removed) and, with ``plex_sort``, Plex's sort-title behaviour seen read-only on a
real server: an item stores its title as its sort title until one is set, a title
edit leaves the stored sort title, and a read omits ``titleSort`` when it equals the title.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from tests.unit.automation import test_v0762_plex_artist_repair as v0762
from tests.unit.automation.test_v0762_plex_artist_repair import ALAN, FakePlex, write_mp3

from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache
from beatneat.automation.plex_artist_merge_operations import PlexArtistMergeOperations
from beatneat.automation.plex_artist_repair_operations import (
    PlexArtistRepairOperations,
    invalidate_plex_artist_cache,
)
from beatneat.automation.service import AutomationService
from beatneat.db.plex_artist_repair_repository import PlexArtistRepairEventStore
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore

ALAN_GUID = "plex://artist/5d07bc27403c6402904c6e24"
LOCAL = "tv.plex.agents.none://310614"


class MergingPlex(FakePlex):
    """FakePlex with Plex's artist merge and (``plex_sort``) its sort-title behaviour."""

    def __init__(self) -> None:
        super().__init__()
        self.plex_sort = True
        self.ignore_merge = False

    def artist(
        self,
        key: str,
        title: str,
        guid: str | None = None,
        *,
        title_sort: str | None = None,
        locked: tuple[str, ...] = (),
    ) -> None:
        super().artist(key, title, guid, title_sort=title_sort, locked=locked)
        if self.plex_sort and title_sort is None:
            # Plex stores the title as the sort title until a sort title is set.
            self.artists[key]["titleSort"] = title

    def _artist_item(self, key: str) -> dict[str, Any]:
        item = super()._artist_item(key)
        if self.plex_sort and item.get("titleSort") == item["title"]:
            del item["titleSort"]  # Plex omits a sort title equal to the title
        return item

    def __call__(self, method: str, url: str, headers: Any, timeout: float, maximum: int) -> bytes:
        parsed = urlparse(url)
        if method == "PUT" and parsed.path.endswith("/merge"):
            self.requests.append((method, parsed.path, parse_qs(parsed.query)))
            if self.refuse_edits:
                from beatneat.application.plex_integration import PlexIntegrationError

                raise PlexIntegrationError("Plex rejected the request with HTTP 400.")
            if self.ignore_merge:
                return b""
            primary = parsed.path.split("/")[3]
            for duplicate in parse_qs(parsed.query)["ids"][0].split(","):
                for album in self.albums.values():
                    if album["artist"] == duplicate:
                        album["artist"] = primary
                del self.artists[duplicate]
            return b""
        return super().__call__(method, url, headers, timeout, maximum)


@pytest.fixture
def merging(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(v0762, "FakePlex", MergingPlex)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    invalidate_plex_artist_cache()
    invalidate_artist_name_model_cache()
    for operations in (PlexArtistRepairOperations, PlexArtistMergeOperations):
        monkeypatch.setattr(operations, "verify_delays_seconds", (0.0, 0.0))
        monkeypatch.setattr(operations, "unmatch_delays_seconds", (0.0, 0.0))
    monkeypatch.setattr(PlexArtistMergeOperations, "merge_verify_delays_seconds", (0.0, 0.0))


def _alan_library(
    tmp_path: Path, *, agent: bool = True, local_title: str = ALAN, **settings: Any
) -> tuple[AutomationService, MergingPlex, Path]:
    """Alan O'Day as a server held him: a local item 310614 (left by an unmatch) holding one
    track, beside the agent-matched 249728 holding three (``agent=False``: a second local item)."""

    service, plex, library = v0762._library(tmp_path, **settings)
    assert isinstance(plex, MergingPlex)
    for name in ("Skinny Girls", "Gimme Love", "Soldier of Fortune"):
        write_mp3(
            library / "Alan" / f"Alan O'Day - {name}.mp3",
            title=name,
            artist=ALAN,
            album_artist=ALAN,
            album="Appetizers",
        )
    service.scan(roots=[library])
    plex.artist("310614", local_title, LOCAL)
    plex.artist("249728", ALAN, ALAN_GUID if agent else "local://249728")
    plex.album("1010", "249728", "Appetizers")
    for key, name in (("31", "Skinny Girls"), ("32", "Gimme Love"), ("33", "Soldier of Fortune")):
        plex.track(key, "1010", f"/music/Alan/Alan O'Day - {name}.mp3")
    return service, plex, library


def test_the_local_alan_oday_merges_into_the_agent_match_verified_and_journaled(
    tmp_path: Path, merging: None
) -> None:
    service, plex, _library_root = _alan_library(tmp_path)
    audit = service.audit_plex_artists(classes=["duplicate_items"])
    items = {item["rating_key"]: item for item in audit["items"]}
    assert set(items) == {"310614", "249728"}
    local = items["310614"]
    assert local["mergeable"] is True and local["next_action"] == "plex.artists.merge.preview"
    assert local["merge"]["primary_rating_key"] == "249728"
    assert local["merge"]["duplicate_rating_keys"] == ["310614"]
    assert local["plan"]["blockers"][0]["code"] == "duplicate_items"
    merge_summary = audit["summary"]["merge"]
    assert (merge_summary["groups"], merge_summary["mergeable_groups"]) == (1, 1)

    preview = service.preview_plex_artist_merge(["310614", "185471"])
    assert plex.writes() == []
    assert preview["group_count"] == 1 and preview["duplicate_count"] == 1
    (group,) = preview["groups"]
    assert group["primary"]["rating_key"] == "249728"
    assert group["primary"]["track_rating_keys"] == ["31", "32", "33"]
    assert group["primary_reason"] == "agent_canonical" and group["retitle"] is None
    assert [item["rating_key"] for item in group["duplicates"]] == ["310614"]
    assert group["duplicates"][0]["track_rating_keys"] == ["292614"]
    assert group["track_count"] == 4 and group["requested_rating_keys"] == ["310614"]
    assert preview["refused"] == [
        {
            "rating_key": "185471",
            "reason": "not_a_duplicate",
            "message": preview["refused"][0]["message"],
        }
    ]
    assert preview["undo"]["available"] is False
    with pytest.raises(ValueError, match="changed since the preview"):
        service.execute_plex_artist_merge(["310614"], confirmation_id="0" * 64)
    assert plex.writes() == []

    result = service.execute_plex_artist_merge(
        ["310614", "185471"], confirmation_id=preview["confirmation_id"]
    )
    assert result["status"] == "completed" and result["verified_count"] == 1
    assert result["merged_count"] == 1 and result["media_files_changed"] is False
    assert [(request[1], request[2]) for request in plex.writes()] == [
        ("/library/metadata/249728/merge", {"ids": ["310614"]})
    ]
    assert "310614" not in plex.artists and plex.albums["1002"]["artist"] == "249728"
    (outcome,) = result["groups"]
    merge = outcome["verification"]["merge"]
    assert merge["tracks_kept_rating_keys"] and merge["duplicates_remaining"] == []
    assert merge["primary_guid_unchanged"] and merge["track_count"] == 4
    store = PlexArtistRepairEventStore(service.session_factory)
    operation = store.operation(outcome["operation_id"])
    assert operation is not None and operation.kind == "merge"
    assert operation.artist_rating_key == "249728" and operation.state == "VERIFIED"
    assert operation.undo_available is False
    assert [event.event_type for event in store.events(outcome["operation_id"])] == [
        "STARTED",
        "STEP",
        "VERIFIED",
    ]
    started = store.events(outcome["operation_id"])[0].details
    assert started["duplicates"][0]["title"] == ALAN
    assert started["duplicates"][0]["guid"] == LOCAL
    assert started["expected_track_rating_keys"] == ["31", "32", "33", "292614"]
    undone = service.undo_plex_artist_repair(result["batch_id"])
    assert undone["items"][0]["outcome"] == "not_undoable"
    assert "can't undo a merge of Plex artists" in undone["items"][0]["message"]
    assert undone["items"][0]["merged_items"][0]["rating_key"] == "310614"
    assert len(plex.writes()) == 1
    journal = service.plex_artist_repair_journal(rating_key="249728")
    assert journal["items"][0]["kind"] == "merge"
    activity = WorkflowActivityEventStore(service.session_factory).list_recent(limit=5)
    assert any("Plex artist merge" in event.message for event in activity)
    after = service.audit_plex_artists(rating_keys=["249728"], refresh=True)
    assert after["items"][0]["class"] == "ok" and after["items"][0]["track_count"] == 4


def test_a_primary_with_another_spelling_is_retitled_with_its_sort_title_after_the_merge(
    tmp_path: Path, merging: None
) -> None:
    service, plex, _library_root = _alan_library(tmp_path, agent=False, local_title="Alan O'Day")
    plex.artists["249728"]["title"] = "ALAN O'DAY"
    plex.artists["249728"]["titleSort"] = "Earlier order"
    preview = service.preview_plex_artist_merge(["249728"])
    (group,) = preview["groups"]
    assert group["primary"]["rating_key"] == "249728" and group["primary_reason"] == "local"
    # An explicit different sort title is corrected along with the spelling.
    assert group["retitle"] == {
        "kind": "retitle",
        "title": ALAN,
        "title_sort": ALAN,
        "lock": True,
    }
    result = service.execute_plex_artist_merge(
        ["249728"], confirmation_id=preview["confirmation_id"]
    )
    assert result["status"] == "completed"
    artist = plex.artists["249728"]
    assert (artist["title"], artist["titleSort"], artist["locked"]) == (
        ALAN,
        ALAN,
        {"title", "titleSort"},
    )
    title = result["groups"][0]["verification"]["title"]
    assert title["sort_title_set"] and title["sort_title_omitted_equal_to_title"]
    assert title["item"]["title_sort"] is None  # Plex omits a sort title equal to the title
    store = PlexArtistRepairEventStore(service.session_factory)
    operation = store.operation(result["groups"][0]["operation_id"])
    assert operation is not None
    assert [step["kind"] for step in operation.steps_done] == ["merge", "retitle"]


def test_a_refused_unverified_or_unreadable_merge_and_a_group_that_cannot_merge(
    tmp_path: Path, merging: None
) -> None:
    service, plex, _library_root = _alan_library(tmp_path)
    preview = service.preview_plex_artist_merge(["310614"])
    plex.refuse_edits = True
    failed = service.execute_plex_artist_merge(
        ["310614"], confirmation_id=preview["confirmation_id"]
    )
    assert failed["status"] == "attention" and failed["failed_count"] == 1
    store = PlexArtistRepairEventStore(service.session_factory)
    operation = store.operation(failed["groups"][0]["operation_id"])
    assert operation is not None and operation.state == "FAILED"
    assert "310614" in plex.artists

    plex.refuse_edits = False
    plex.ignore_merge = True
    preview = service.preview_plex_artist_merge(["310614"])
    unverified = service.execute_plex_artist_merge(
        ["310614"], confirmation_id=preview["confirmation_id"]
    )
    outcome = unverified["groups"][0]
    assert outcome["outcome"] == "unverified"
    assert outcome["verification"]["merge"]["duplicates_remaining"] == ["310614"]

    # A track added to the duplicate since the preview refuses the merge.
    plex.ignore_merge = False
    preview = service.preview_plex_artist_merge(["310614"])
    plex.track("34", "1002", "/music/Alan/Alan O'Day - Skinny Girls.mp3")
    with pytest.raises(ValueError, match="changed since the preview"):
        service.execute_plex_artist_merge(["310614"], confirmation_id=preview["confirmation_id"])

    # The local item is matched to another online artist now: two acts for Plex.
    del plex.tracks["34"]
    plex.artists["310614"]["guid"] = "plex://artist/another"
    refused = service.preview_plex_artist_merge(["310614"])
    assert refused["confirmation_id"] is None and refused["group_count"] == 0
    (entry,) = refused["refused"]
    assert entry["reason"] == "not_mergeable"
    assert entry["refused_items"][0]["code"] == "distinct_agent_match"
    with pytest.raises(ValueError, match="nothing was sent to Plex"):
        service.execute_plex_artist_merge(["310614"], confirmation_id="0" * 64)
    with pytest.raises(ValueError, match="1-256"):
        service.preview_plex_artist_merge([str(key) for key in range(257)])


def test_the_retitle_is_verified_when_plex_omits_a_sort_title_equal_to_the_title(
    tmp_path: Path, merging: None
) -> None:
    """The 0.7.62 pilot reported two retitles unverified only because Plex returned no sort
    title after the title and the sort title were set to one value."""

    service, plex, _library_root = v0762._library(tmp_path)
    plex.artists["310614"]["titleSort"] = "Earlier sort"
    preview = service.preview_plex_artist_repair(["310614"])
    (entry,) = preview["items"]
    assert entry["before"]["title_sort"] == "Earlier sort"
    retitle = entry["plan"]["steps"][-1]
    # The explicit sort differs, so the canonical form is requested.
    assert retitle["title_sort"] == ALAN
    result = service.execute_plex_artist_repair(
        ["310614"], confirmation_id=preview["confirmation_id"]
    )
    (outcome,) = result["items"]
    assert outcome["outcome"] == "verified"
    verification = outcome["verification"]
    assert verification["item"]["title_sort"] is None
    assert verification["sort_title_set"] and verification["sort_title_omitted_equal_to_title"]
    assert plex.artists["310614"]["titleSort"] == ALAN
    # Undo puts the distinct earlier sort back.
    undone = service.undo_plex_artist_repair(outcome["operation_id"])
    assert undone["items"][0]["outcome"] == "undone"
    assert undone["items"][0]["verification"]["sort_title_restored"] is True
    assert plex.artists["310614"]["titleSort"] == "Earlier sort"

    # A sort title Plex shows that is not the requested one is still not verified.
    plex.artists["310614"]["titleSort"] = "Earlier sort"
    preview = service.preview_plex_artist_repair(["310614"])
    plex.refuse_edits = False
    original = plex.__call__

    def keep_sort(method: str, url: str, headers: Any, timeout: float, maximum: int) -> bytes:
        if method == "PUT" and "titleSort.value" in url:
            url = url.replace("titleSort.value", "ignored.value")
        return original(method, url, headers, timeout, maximum)

    client = service._configured_plex()[1]
    client._transport = keep_sort  # type: ignore[attr-defined]
    result = service.execute_plex_artist_repair(
        ["310614"], confirmation_id=preview["confirmation_id"]
    )
    # The field recorder now stops the write at its own read-back, before
    # the outer artist verification. The server changed only the title.
    (failed,) = result["items"]
    assert failed["outcome"] == "failed" and "field locks" in failed["message"]
    assert [step["kind"] for step in failed["steps_done"]] == ["unmatch"]
    (actual,) = client.read_artist_details(["310614"])
    assert actual.title == ALAN and actual.title_sort == "Earlier sort"
    assert actual.title_sort_locked


def test_a_sort_title_a_0762_retitle_left_stale_is_listed_and_set(
    tmp_path: Path, merging: None
) -> None:
    service, plex, _library_root = v0762._library(tmp_path)
    # After 0.7.62: the item was retitled while Plex showed no sort title, so its
    # sort title is still the previous title.
    plex.artists["310614"].update(
        {"title": ALAN, "guid": LOCAL, "titleSort": "Dan O'Day", "locked": {"title"}}
    )
    store = PlexArtistRepairEventStore(service.session_factory)
    operation = "c" * 32
    store.append(
        operation_id=operation,
        event_type="STARTED",
        artist_rating_key="310614",
        message="Repairing.",
        details={"batch_id": "d" * 32, "class": "unrelated", "before": {"title": "Dan O'Day"}},
    )
    store.append(
        operation_id=operation,
        event_type="STEP",
        artist_rating_key="310614",
        message="Set the title.",
        details={
            "step": {
                "kind": "retitle",
                "title_before": "Dan O'Day",
                "title_locked_before": False,
                "title_sort_before": None,
                "title_sort_locked_before": False,
                "title_after": ALAN,
                "title_sort_after": None,
                "lock": True,
            }
        },
    )
    store.append(
        operation_id=operation,
        event_type="VERIFIED",
        artist_rating_key="310614",
        message="Verified.",
    )
    audit = service.audit_plex_artists(classes=["ok"], repairable_only=True)
    (item,) = audit["items"]
    assert (item["rating_key"], item["class"], item["plan"]["remedy"]) == (
        "310614",
        "ok",
        "retitle",
    )
    assert "previous title" in item["plan"]["notes"][0]
    preview = service.preview_plex_artist_repair(["310614"])
    (entry,) = preview["items"]
    assert entry["plan"]["steps"] == [
        {"kind": "retitle", "title": ALAN, "title_sort": ALAN, "lock": True}
    ]
    result = service.execute_plex_artist_repair(
        ["310614"], confirmation_id=preview["confirmation_id"]
    )
    assert result["items"][0]["outcome"] == "verified"
    assert plex.artists["310614"]["titleSort"] == ALAN
    # Fixed: nothing left to do.
    again = service.preview_plex_artist_repair(["310614"])
    assert again["refused"][0]["blockers"][0]["code"] == "nothing_to_repair"


def test_a_refused_duplicate_of_a_mergeable_artist_names_its_own_next_step(
    tmp_path: Path, merging: None
) -> None:
    service, plex, library = _alan_library(tmp_path)
    write_mp3(
        library / "Alan" / "Alan O'Day - Started Out Dancing.mp3",
        title="Started Out Dancing",
        artist="Alan O'Day",
        album_artist="Alan O'Day",
        album="Oh Johnny",
    )
    service.scan(roots=[library])
    plex.artist("310700", "Alan O'Day", "local://310700")
    plex.album("1011", "310700", "Oh Johnny")
    plex.track("35", "1011", "/music/Alan/Alan O'Day - Started Out Dancing.mp3")
    audit = service.audit_plex_artists(classes=["duplicate_items"], refresh=True)
    items = {item["rating_key"]: item for item in audit["items"]}
    assert items["310614"]["mergeable"] and items["249728"]["mergeable"]
    ascii_item = items["310700"]
    assert ascii_item["mergeable"] is False
    assert ascii_item["merge"]["refused"][0]["code"] == "tags_still_differ"
    assert ascii_item["next_action"] == "library.artist_names.unify.preview"
    preview = service.preview_plex_artist_merge(["310700"])
    (group,) = preview["groups"]
    assert [item["rating_key"] for item in group["duplicates"]] == ["310614"]
    assert group["refused_items"][0]["rating_key"] == "310700"
