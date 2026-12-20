"""0.7.96 part C: research and discovery features of the analysis's Tier 3.

- A3: forced research skips a copy whose recording another copy's active reviewer hold holds,
  unless the resolver or the evidence changed (``research_skip_known_holds``);
- A6: ``artwork.discover`` says when it could not search a source (``status`` ``incomplete``,
  ``sources_not_searched``) and may wait for a cooldown (``artwork_discover_cooldown``);
- F7: a research call beside a write runs on the files the write does not hold and reports the
  held ones (``research_lane_conflict``);
- N3: the Deep Research lanes (``processing_lanes_deep_research``).

The synthetic UAT seed, no network.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.retry_clock import clock_with_sleep
from tests.unit.automation.test_v0782_tranche_jobs import Library

import beatneat.application.deep_research_service as deep_research_module
import beatneat.automation.service as automation_module
from beatneat.application import discovery_completeness
from beatneat.application.artwork_service import ArtworkDiscovery, ArtworkSourceOutcome
from beatneat.application.provider_runtime import deep_research_lanes
from beatneat.automation.activity import ActivityRegistry
from beatneat.automation.lanes import LanePolicy, LaneUnavailableError
from beatneat.config import UserSettings


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Library]:
    opened = Library(tmp_path, monkeypatch, "v0796c-research")
    researched: list[list[str]] = []

    def lanes(selected: Any, _settings: Any, **_kwargs: Any) -> list[Any]:
        researched.append([str(record.path) for record in selected])
        return [
            {"source_path": str(record.path), "disposition": "researched"} for record in selected
        ]

    monkeypatch.setattr(opened.service, "_deep_research_in_lanes", lanes)
    opened.researched = researched  # type: ignore[attr-defined]
    try:
        yield opened
    finally:
        opened.close()


# ---- A3 ----------------------------------------------------------------------------------------


def _resolver_of(library: Library, path: Path) -> str:
    with library.service.session_factory() as session:
        return str(
            session.execute(
                text(
                    "SELECT r.resolver_version FROM identification_runs r JOIN inventory_records i "
                    "ON i.id = r.inventory_record_id WHERE i.path = :path "
                    "ORDER BY r.created_at DESC LIMIT 1"
                ),
                {"path": str(path)},
            ).scalar_one()
        )


def test_a_copy_of_a_held_recording_is_skipped_until_something_changed(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = library.service
    service.record_reviewer_decision(
        library.paths[0], kind="hold", note="First release unverified (78-era, reissues only)."
    )
    monkeypatch.setattr(
        deep_research_module,
        "DEEP_RESEARCH_RESOLVER_VERSION",
        _resolver_of(library, library.paths[0]),
    )

    result = service.identify(library.paths[1:], deep=True, complete_deferred=False)

    assert library.researched == [[]]  # type: ignore[attr-defined]
    for item in result["items"]:
        assert item["disposition"] == "skipped_known_hold"
        held = item["held_for"]
        assert held["matched_by"] == "fingerprint" and held["path"] == str(library.paths[0])
        assert (
            item["message"]
            == "held for an earlier review: First release unverified (78-era, reissues only)."
        )
    # The held file itself is not skipped by its own hold.
    own = service.identify([library.paths[0]], deep=True, complete_deferred=False)
    assert own["items"][0]["disposition"] == "researched" and "held_for" not in own["items"][0]

    service.update_settings({"research_skip_known_holds": "research_again"})
    again = service.identify(library.paths[1:], deep=True, complete_deferred=False)
    assert [item["disposition"] for item in again["items"]] == ["researched", "researched"]
    assert all(item["held_for"]["skipped"] is False for item in again["items"])

    service.update_settings({"research_skip_known_holds": "skip_unless_new_evidence"})
    monkeypatch.setattr(deep_research_module, "DEEP_RESEARCH_RESOLVER_VERSION", "41-a-new-resolver")
    changed = service.identify(library.paths[1:], deep=True, complete_deferred=False)
    assert [item["disposition"] for item in changed["items"]] == ["researched", "researched"]
    assert "resolver changed" in changed["items"][0]["held_for"]["new_evidence"]


# ---- F7 ----------------------------------------------------------------------------------------

_EFFECTS = {
    "library.full_auto.execute": "writes media and database",
    "library.deep_research": "writes database",
}


def test_research_beside_a_write_is_admitted_on_the_files_the_write_does_not_hold(
    tmp_path: Path,
) -> None:
    held, free = str(tmp_path / "held.mp3"), str(tmp_path / "free.mp3")
    policy = LanePolicy(concurrent=True, skip_conflicting=True)
    registry = ActivityRegistry(effects=_EFFECTS, lanes=policy)
    registry.begin("library.full_auto.execute", transport="http", arguments={"paths": [held]})

    registry.begin("library.deep_research", transport="mcp", arguments={"paths": [held, free]})
    narrowing = registry.take_narrowing("library.deep_research", [held, free])
    assert narrowing is not None
    assert narrowing.skipped == (held,) and narrowing.allowed([held, free]) == [free]
    assert narrowing.document()["skipped_lane_conflict_count"] == 1
    assert registry.take_narrowing("library.deep_research", [held, free]) is None  # once

    with pytest.raises(LaneUnavailableError, match="working on some of these files") as refused:
        registry.begin("library.deep_research", transport="http", arguments={"paths": [held]})
    assert refused.value.code == "lane_conflict"
    with pytest.raises(LaneUnavailableError):
        # Internal chunked research admits itself and waits instead.
        registry.begin(
            "library.deep_research",
            transport="library.fingerprints",
            arguments={"paths": [held, free]},
        )
    policy.set_skip_conflicting(False)
    with pytest.raises(LaneUnavailableError):
        registry.begin("library.deep_research", transport="http", arguments={"paths": [held, free]})


def test_a_narrowed_deep_research_reports_the_held_files(
    library: Library,
) -> None:
    service = library.service
    service.update_settings({"research_lane_conflict": "skip_conflicting"})
    held, free = library.paths[0], library.paths[1]
    write = service.activity.begin(
        "library.full_auto.execute", transport="http", arguments={"paths": [str(held)]}
    )
    try:
        with service.activity.track(
            "library.deep_research", transport="http", arguments={"paths": [str(held), str(free)]}
        ):
            result = service.identify([held, free], deep=True, complete_deferred=False)
    finally:
        service.activity.end(write)

    assert library.researched == [[str(free)]]  # type: ignore[attr-defined]
    assert result["skipped_lane_conflict"] == [str(held)]
    assert result["items"][0]["disposition"] == "skipped_lane_conflict"
    assert result["items"][1]["disposition"] == "researched"
    assert result["lane_conflicts"][0]["operation"] == "library.full_auto.execute"


# ---- A6 ----------------------------------------------------------------------------------------


def test_completeness_names_the_sources_a_search_could_not_search() -> None:
    outcomes = [
        {"source": "MusicBrainz reviewer album", "state": "failed", "summary": "unavailable"},
        {"source": "Deezer album", "state": "failed", "summary": "Catalog source was unavailable."},
        {"source": "Artwork search time budget", "state": "failed", "summary": "55 s reached"},
        {"source": "Deezer preview validation", "state": "failed", "summary": "bad preview"},
        {"source": "Cover Art Archive", "state": "succeeded", "summary": "2 images"},
    ]
    breakers = [
        {"provider": "MusicBrainz", "cooldown_remaining_seconds": 37.5},
        {"provider": "Deezer", "cooldown_remaining_seconds": 0.0},
    ]

    found = discovery_completeness.completeness(outcomes, breakers)

    assert found["status"] == "incomplete"
    reasons = {entry["source"]: entry["reason"] for entry in found["sources_not_searched"]}
    assert reasons == {
        "MusicBrainz reviewer album": "cooldown",
        "Deezer album": "failed",
        "Artwork search time budget": "deadline",
    }
    assert discovery_completeness.cooldown_wait_seconds(found["sources_not_searched"]) == 37.5
    assert discovery_completeness.completeness(outcomes[4:], breakers) == {
        "status": "complete",
        "sources_not_searched": [],
    }


def test_artwork_discover_reports_and_may_wait_for_a_cooldown(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = library.service
    monkeypatch.setattr(
        automation_module,
        "shared_provider_circuit_status",
        lambda: [{"provider": "MusicBrainz", "cooldown_remaining_seconds": 20.0}],
    )
    discovery = ArtworkDiscovery(
        release=None,
        candidates=(),
        context_id="candidate-1",
        source_outcomes=(
            ArtworkSourceOutcome("MusicBrainz reviewer album", "failed", "unavailable"),
        ),
    )
    document = service._artwork_discovery_document(discovery)
    assert document["status"] == "incomplete"
    assert document["sources_not_searched"][0]["cooldown_remaining_seconds"] == 20.0

    answers = iter([document, {**document, "status": "complete", "sources_not_searched": []}])
    monkeypatch.setattr(service, "_discover_artwork", lambda *_a, **_k: dict(next(answers)))
    slept: list[float] = []
    # A background task in this same service module can also wait during discovery.
    # Only this thread's cooldown belongs in the result.
    test_thread = threading.get_ident()
    real_sleep = automation_module.time.sleep

    def sleep(seconds: float) -> None:
        if threading.get_ident() == test_thread:
            slept.append(seconds)
        else:
            real_sleep(seconds)

    monkeypatch.setattr(automation_module, "time", clock_with_sleep(sleep))

    reported = service.discover_artwork(library.paths[0], "candidate-1")
    assert reported["status"] == "incomplete" and slept == []

    answers = iter([document, {**document, "status": "complete", "sources_not_searched": []}])
    service.update_settings({"artwork_discover_cooldown": "wait"})
    waited = service.discover_artwork(library.paths[0], "candidate-1")
    assert waited["status"] == "complete" and waited["searched_again"] is True
    assert slept == [21.0] and waited["cooldown_waited_seconds"] == 21.0


# ---- N3 ----------------------------------------------------------------------------------------


def test_more_deep_research_lanes_need_a_musicbrainz_mirror() -> None:
    assert deep_research_lanes(UserSettings()) == 6
    assert deep_research_lanes(UserSettings(processing_lanes_deep_research=3)) == 3
    assert deep_research_lanes(UserSettings(processing_lanes_deep_research=12)) == 6
    mirrored = UserSettings(
        processing_lanes_deep_research=12, musicbrainz_mirror_url="http://localhost:5000"
    )
    assert deep_research_lanes(mirrored) == 12
