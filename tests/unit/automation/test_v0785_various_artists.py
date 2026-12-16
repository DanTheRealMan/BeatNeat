"""0.7.85: Plex's Various Artists items consolidated into one "Various Artists".

The problem: a search for 'Various Artists' in Plex returns several different albums that
should be combined under one 'Various Artists' group.
Example (read-only): a library held the agent-matched "Various Artists" (21,
plex://artist/5d07bbfc403c6402904a5ec9), "Vários artistas" (186122, MusicBrainz's Various
Artists mbid, named in Portuguese by Plex's agent) and five unmatched "Various Artists" items
(tv.plex.agents.none://) Plex created when syncs set the album artist on new albums. The
synthetic Plex (``MergingPlex`` of the 0.7.63 tests) gains the artists' added times.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from tests.unit.automation import test_v0762_plex_artist_repair as v0762
from tests.unit.automation.test_v0763_plex_artist_merge import MergingPlex

from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache
from beatneat.automation.plex_artist_repair_operations import invalidate_plex_artist_cache
from beatneat.automation.plex_various_artists_operations import (
    PlexVariousArtistsOperations,
)
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.plex_artist_repair_repository import PlexArtistRepairEventStore
from beatneat.domain.various_artists import (
    MUSICBRAINZ_VARIOUS_ARTISTS_ID,
    VariousArtistsItem,
    is_various_artists_name,
    names_musicbrainz_various_artists,
    plan_consolidation,
)

PLEX_VA = "plex://artist/5d07bbfc403c6402904a5ec9"
MBID_VA = f"mbid://{MUSICBRAINZ_VARIOUS_ARTISTS_ID}"


class AddedPlex(MergingPlex):
    """MergingPlex whose artists carry Plex's addedAt, filtered by ``addedAt>>``."""

    def __init__(self) -> None:
        super().__init__()
        self.added: dict[str, int] = {}

    def __call__(self, method: str, url: str, headers: Any, timeout: float, maximum: int) -> bytes:
        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        if (
            method == "GET"
            and parsed.path == "/library/sections/1/all"
            and query.get("type") == ["8"]
            and "addedAt>>" in query
        ):
            self.requests.append((method, parsed.path, query))
            since = int(query["addedAt>>"][0])
            keys = sorted((key for key in self.artists if self.added.get(key, 0) >= since), key=int)
            return self._page([self._artist_item(key) for key in keys], headers)
        return super().__call__(method, url, headers, timeout, maximum)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    invalidate_plex_artist_cache()
    invalidate_artist_name_model_cache()
    monkeypatch.setattr(v0762, "FakePlex", AddedPlex)
    monkeypatch.setattr(PlexVariousArtistsOperations, "various_verify_delays_seconds", (0.0, 0.0))


def _production(tmp_path: Path, **settings: Any) -> tuple[AutomationService, AddedPlex, Path]:
    """The v0762 library with the example's Various Artists items."""

    service, plex, library = v0762._library(tmp_path, **settings)
    assert isinstance(plex, AddedPlex)
    plex.artists["21"]["guid"] = PLEX_VA  # the agent-matched Various Artists
    plex.artist("186122", "Vários artistas", MBID_VA)
    plex.album("2001", "186122", "Now That's What I Call Music")
    plex.track("2101", "2001", "/music/VA/Now/01.mp3")
    plex.track("2102", "2001", "/music/VA/Now/02.mp3")
    plex.artist("192401", "Various Artists", "tv.plex.agents.none://192401")
    plex.album("2002", "192401", "Pure Moods")
    plex.track("2201", "2002", "/music/VA/Pure Moods/01.mp3")
    plex.artist("311072", "Various Artists", "tv.plex.agents.none://311072")
    plex.album("2003", "311072", "Billboard Top 100 of 1973")
    plex.track("2301", "2003", "/music/VA/1973/01.mp3")
    # A real act titled "Various", matched by Plex's agent to that act: never merged.
    plex.artist("400", "Various", "plex://artist/a-band-called-various")
    plex.album("2004", "400", "Their Album")
    plex.track("2401", "2004", "/music/Various/01.mp3")
    for key in plex.artists:
        plex.added[key] = 1_000
    return service, plex, library


def test_names_ids_and_the_plan_of_productions_seven_items() -> None:
    for name in (
        "Various Artists",
        "VARIOUS ARTISTS",
        "Various",
        "V.A.",
        "Vários artistas",
        "Varios Artistas",
        "Verschiedene Interpreten",
        "Artistes divers",
    ):
        assert is_various_artists_name(name), name
    for name in ("Diverse", "Various Artists Tribute", "The Various", "", None):
        assert not is_various_artists_name(name), name
    assert names_musicbrainz_various_artists(MBID_VA)
    assert not names_musicbrainz_various_artists(PLEX_VA)

    def item(key: str, title: str, guid: str, matched: bool, albums: int) -> VariousArtistsItem:
        return VariousArtistsItem(key, title, guid, matched, albums)

    items = [
        item("21", "Various Artists", PLEX_VA, True, 900),
        item("186122", "Vários artistas", MBID_VA, True, 40),
        *(
            item(key, "Various Artists", f"tv.plex.agents.none://{key}", False, 3)
            for key in ("192401", "263479", "311072", "311076", "311078")
        ),
        item("500", "Alan O'Day", "plex://artist/alan", True, 2),
    ]
    plan = plan_consolidation(items)
    assert plan.primary is not None and plan.primary.rating_key == "21"
    assert plan.primary_reason == "agent_matched_various_artists"
    assert [entry.rating_key for entry in plan.duplicates] == [
        "186122",
        "192401",
        "263479",
        "311072",
        "311076",
        "311078",
    ]
    assert not plan.retitle and not plan.refused
    # Without the plex:// item, MusicBrainz's localized item is the primary and is retitled.
    localized = plan_consolidation(items[1:])
    assert localized.primary is not None and localized.primary.rating_key == "186122"
    assert localized.retitle and localized.primary_reason == "agent_matched_item"
    # Only unmatched items: the one titled exactly Various Artists with the most albums.
    unmatched = plan_consolidation(
        [
            item("7", "VA", "local://7", False, 9),
            item("8", "Various Artists", "local://8", False, 1),
        ]
    )
    assert unmatched.primary is not None and unmatched.primary.rating_key == "8"
    assert UserSettings().plex_various_artists_after_sync is True


def test_preview_and_execute_merge_every_various_artists_item_into_the_agent_match(
    tmp_path: Path,
) -> None:
    service, plex, _library = _production(tmp_path)

    preview = service.preview_plex_various_artists()

    assert plex.writes() == []
    assert preview["status"] == "ready" and isinstance(preview["confirmation_id"], str)
    assert preview["primary"]["rating_key"] == "21"
    assert preview["primary_reason"] == "agent_matched_various_artists"
    assert [entry["rating_key"] for entry in preview["duplicates"]] == [
        "186122",
        "192401",
        "311072",
    ]
    assert preview["track_count"] == 4 and preview["retitle"] is None
    (refused,) = preview["refused"]
    assert (refused["rating_key"], refused["code"]) == ("400", "matched_to_another_artist")

    with pytest.raises(ValueError, match="changed since the preview"):
        service.execute_plex_various_artists(confirmation_id="0" * 64)
    assert plex.writes() == []

    result = service.execute_plex_various_artists(confirmation_id=preview["confirmation_id"])

    assert result["status"] == "completed" and result["outcome"] == "verified"
    (merge,) = plex.writes()
    assert merge[1] == "/library/metadata/21/merge"
    assert merge[2]["ids"] == ["186122,192401,311072"]
    assert {"186122", "192401", "311072"}.isdisjoint(plex.artists)
    assert {plex.artist_of(track) for track in ("2101", "2102", "2201", "2301")} == {"21"}
    assert plex.artist_of("2401") == "400" and plex.artists["21"]["title"] == "Various Artists"
    verification = result["verification"]["merge"]
    assert verification["duplicates_remaining"] == []
    assert verification["tracks_not_under_primary"] == []
    events = PlexArtistRepairEventStore(service.session_factory).events(result["operation_id"])
    assert [event.event_type for event in events] == ["STARTED", "STEP", "VERIFIED"]
    assert events[0].details["class"] == "various_artists"
    assert events[0].details["kind"] == "merge"
    # Nothing left to merge.
    again = service.preview_plex_various_artists()
    assert again["status"] == "nothing_to_consolidate" and again["confirmation_id"] is None


def test_a_localized_primary_is_titled_various_artists_locked(tmp_path: Path) -> None:
    service, plex, _library = _production(tmp_path)
    plex.artists["21"]["guid"] = "local://21"  # no plex:// match: MusicBrainz's item leads
    plex.artists["21"]["title"] = "Various"

    preview = service.preview_plex_various_artists()
    assert preview["primary"]["rating_key"] == "186122"
    assert preview["retitle"] == {
        "title": "Various Artists",
        "title_sort": "Various Artists",
        "lock": True,
        "from": "Vários artistas",
    }

    result = service.execute_plex_various_artists(confirmation_id=preview["confirmation_id"])

    assert result["outcome"] == "verified", result["verification"]
    assert plex.artists["186122"]["title"] == "Various Artists"
    assert "title" in plex.artists["186122"]["locked"]
    assert result["verification"]["title"]["title_set"] is True


def test_after_a_sync_only_the_new_various_artists_item_merges_into_the_primary(
    tmp_path: Path,
) -> None:
    service, plex, _library = _production(tmp_path)
    plex.artist("311078", "Various Artists", "tv.plex.agents.none://311078")
    plex.album("2005", "311078", "Pure Moods II")
    plex.track("2501", "2005", "/music/VA/Pure Moods II/01.mp3")
    plex.added["311078"] = 5_000

    outcome = service._plex_various_artists_after_sync(4_000)

    assert outcome["status"] == "completed"
    assert [item["rating_key"] for item in outcome["new_items"]] == ["311078"]
    (merge,) = plex.writes()
    assert merge[1] == "/library/metadata/21/merge" and merge[2]["ids"] == ["311078"]
    assert plex.artist_of("2501") == "21"
    # The older items wait for the consolidation; the real act is never touched.
    assert {"186122", "192401", "311072", "400"} <= set(plex.artists)
    # Nothing new: one listing, no write.
    before = len(plex.writes())
    assert service._plex_various_artists_after_sync(6_000) == {"status": "none"}
    assert len(plex.writes()) == before


def test_the_after_sync_step_is_off_with_the_setting(tmp_path: Path) -> None:
    service, plex, _library = _production(tmp_path, plex_various_artists_after_sync=False)
    plex.added["311072"] = 5_000

    assert service._plex_various_artists_after_sync(4_000) == {"status": "off"}
    assert plex.writes() == []


def test_a_sync_of_various_artists_files_runs_the_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _plex, library = _production(tmp_path)
    calls: list[int] = []
    monkeypatch.setattr(
        service,
        "_execute_plex_sync",
        lambda *_args, **_kwargs: {"status": "completed", "progress_events": []},
    )
    monkeypatch.setattr(
        service,
        "_plex_various_artists_after_sync",
        lambda since: calls.append(since) or {"status": "none"},
    )

    various = service.execute_plex_sync(
        [library / "VA" / "Various - Theme.mp3"], confirmation_id="x" * 64
    )
    other = service.execute_plex_sync(
        [library / "Jay" / "Jay-Z - Izzo.mp3"], confirmation_id="x" * 64
    )

    assert various["various_artists"] == {"status": "none"} and len(calls) == 1
    assert "various_artists" not in other
