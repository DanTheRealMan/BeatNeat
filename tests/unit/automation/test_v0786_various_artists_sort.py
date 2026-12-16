"""0.7.86: the Various Artists consolidation also fixes the primary's sort title.

Example after 0.7.85 (read-only): 0.7.85's consolidation merged six Various Artists
items into artist 21 and verified it, but artist 21 kept the sort title "Destiny's Child" (its
title "Various Artists"; only ``thumb`` locked), so Various Artists sorted under D, and
``plex.artists.repair`` refuses Various Artists by design (``various_artists_container``). The
preview now reports ``retitle_sort`` and execute sets the sort title "Various Artists", locked,
journaled and verified, with or without items to merge. The synthetic Plex is 0.7.85's
(``AddedPlex``: Plex omits ``titleSort`` when it equals the title).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.automation import test_v0762_plex_artist_repair as v0762
from tests.unit.automation.test_v0785_various_artists import PLEX_VA, AddedPlex, _production

from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache
from beatneat.automation.plex_artist_repair_operations import invalidate_plex_artist_cache
from beatneat.automation.plex_various_artists_operations import (
    PlexVariousArtistsOperations,
)
from beatneat.automation.service import AutomationService
from beatneat.db.plex_artist_repair_repository import PlexArtistRepairEventStore

DESTINYS_CHILD = "Destiny" + chr(0x2019) + "s Child"
VA = "Various Artists"


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    invalidate_plex_artist_cache()
    invalidate_artist_name_model_cache()
    monkeypatch.setattr(v0762, "FakePlex", AddedPlex)
    monkeypatch.setattr(PlexVariousArtistsOperations, "various_verify_delays_seconds", (0.0, 0.0))


def _sorted_under_d(plex: AddedPlex) -> None:
    """The example's artist 21: titled Various Artists, sorted under D, only ``thumb`` locked."""

    plex.artists["21"]["guid"] = PLEX_VA
    plex.artists["21"]["titleSort"] = DESTINYS_CHILD
    plex.artists["21"]["locked"] = {"thumb"}


def _only_the_primary(tmp_path: Path) -> tuple[AutomationService, AddedPlex]:
    """After 0.7.85's consolidation: one Various Artists item, nothing to merge."""

    service, plex, _library = v0762._library(tmp_path)
    assert isinstance(plex, AddedPlex)
    _sorted_under_d(plex)
    return service, plex


def test_a_sort_title_only_consolidation_sets_various_artists_locked(tmp_path: Path) -> None:
    service, plex = _only_the_primary(tmp_path)

    preview = service.preview_plex_various_artists()

    assert plex.writes() == []
    assert preview["status"] == "ready" and isinstance(preview["confirmation_id"], str)
    assert preview["kind"] == "title_only"
    assert preview["duplicates"] == [] and preview["duplicate_count"] == 0
    assert preview["primary"]["rating_key"] == "21" and preview["retitle"] is None
    assert preview["retitle_sort"] == {
        "title_sort": VA,
        "title_sort_lock": True,
        "title_lock": False,
        "from": DESTINYS_CHILD,
    }
    assert "retitle_sort" in preview["plex_effects"]

    result = service.execute_plex_various_artists(confirmation_id=preview["confirmation_id"])

    assert result["status"] == "completed" and result["outcome"] == "verified", result
    assert result["kind"] == "title_only" and result["merged_rating_keys"] == []
    (edit,) = plex.writes()  # no merge request: only the sort title
    assert edit[1] == "/library/sections/1/all" and edit[2]["id"] == ["21"]
    assert edit[2]["titleSort.value"] == [VA] and edit[2]["titleSort.locked"] == ["1"]
    assert edit[2]["title.value"] == [VA] and edit[2]["title.locked"] == ["0"]  # unchanged
    artist = plex.artists["21"]
    assert (artist["title"], artist["titleSort"]) == (VA, VA)
    assert artist["locked"] == {"thumb", "titleSort"}
    # Plex omits a sort title equal to the title; its lock shows it is the one sent.
    sort = result["verification"]["title_sort"]
    assert sort["title_sort_set"] is True and sort["title_sort_omitted_as_title"] is True
    assert sort["title_sort_lock_set"] is True and sort["title_unchanged"] is True
    assert "merge" not in result["verification"]

    store = PlexArtistRepairEventStore(service.session_factory)
    events = store.events(result["operation_id"])
    assert [event.event_type for event in events] == ["STARTED", "STEP", "VERIFIED"]
    started = events[0].details
    assert (started["class"], started["kind"], started["consolidation"]) == (
        "various_artists",
        "merge",
        "title_only",
    )
    assert started["before"]["title_sort"] == DESTINYS_CHILD
    assert [step["kind"] for step in started["steps"]] == ["retitle_sort"]
    assert events[1].details["step"]["kind"] == "retitle_sort"
    operation = store.operation(result["operation_id"])
    assert operation is not None and operation.undo_available is False

    again = service.preview_plex_various_artists()
    assert again["status"] == "nothing_to_consolidate" and again["confirmation_id"] is None
    assert again["primary"]["rating_key"] == "21"


def test_the_merge_also_fixes_the_primary_sort_title(tmp_path: Path) -> None:
    service, plex, _library = _production(tmp_path)
    _sorted_under_d(plex)

    preview = service.preview_plex_various_artists()

    assert preview["kind"] == "merge" and preview["duplicate_count"] == 3
    assert preview["retitle"] is None and preview["retitle_sort"]["from"] == DESTINYS_CHILD

    result = service.execute_plex_various_artists(confirmation_id=preview["confirmation_id"])

    assert result["outcome"] == "verified", result["verification"]
    merge, edit = plex.writes()
    assert merge[1] == "/library/metadata/21/merge"
    assert edit[2]["titleSort.value"] == [VA] and edit[2]["titleSort.locked"] == ["1"]
    assert plex.artists["21"]["titleSort"] == VA and "titleSort" in plex.artists["21"]["locked"]
    events = PlexArtistRepairEventStore(service.session_factory).events(result["operation_id"])
    assert [event.event_type for event in events] == ["STARTED", "STEP", "STEP", "VERIFIED"]
    assert [event.details.get("step", {}).get("kind") for event in events[1:3]] == [
        "merge",
        "retitle_sort",
    ]
    assert events[0].details["consolidation"] == "merge"


def test_a_sort_title_change_after_the_preview_refuses_and_a_refusal_is_journaled(
    tmp_path: Path,
) -> None:
    service, plex = _only_the_primary(tmp_path)
    preview = service.preview_plex_various_artists()

    plex.artists["21"]["titleSort"] = "Beyonc" + chr(0xE9)
    with pytest.raises(ValueError, match="changed since the preview"):
        service.execute_plex_various_artists(confirmation_id=preview["confirmation_id"])
    assert plex.writes() == []

    preview = service.preview_plex_various_artists()
    plex.refuse_edits = True
    result = service.execute_plex_various_artists(confirmation_id=preview["confirmation_id"])

    assert result["status"] == "failed" and result["outcome"] == "failed"
    assert "sort title" in result["message"]
    events = PlexArtistRepairEventStore(service.session_factory).events(result["operation_id"])
    assert [event.event_type for event in events] == ["STARTED", "FAILED"]
    assert events[1].details["steps_done"] == []


def test_a_primary_sorted_as_various_artists_or_unsorted_needs_nothing(tmp_path: Path) -> None:
    service, plex = _only_the_primary(tmp_path)
    plex.artists["21"]["titleSort"] = VA  # read back without titleSort (equal to the title)

    preview = service.preview_plex_various_artists()

    assert preview["status"] == "nothing_to_consolidate" and preview["retitle_sort"] is None
    with pytest.raises(ValueError, match="nothing was sent"):
        service.execute_plex_various_artists(confirmation_id="0" * 64)
    assert plex.writes() == []
