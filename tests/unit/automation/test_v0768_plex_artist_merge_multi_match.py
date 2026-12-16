"""0.7.68: a duplicate artist with two agent-matched spellings merges with the chosen spelling.

The synthetic Plex of the 0.7.62/0.7.63 tests holds Alan O'Day twice: the agent-matched 249728
"Alan O<U+2019>Day" (three tracks) and 310614, here matched by the agent to another online
artist under the ASCII spelling "Alan O'Day" (one track). The artist-name authority then has no
canonical spelling (two Plex matches); the tool stores the artist's MusicBrainz name. The setting
``plex_artist_merge_multi_match_spelling`` (default ``musicbrainz``) decides the spelling;
the merge stays previewed, journaled and verified.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation import test_v0762_plex_artist_repair as v0762
from tests.unit.automation.test_v0762_plex_artist_repair import ALAN
from tests.unit.automation.test_v0763_plex_artist_merge import MergingPlex, _alan_library

from beatneat.application.plex_artist_audit import IdentityResolver
from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache
from beatneat.automation.plex_artist_merge_operations import PlexArtistMergeOperations
from beatneat.automation.plex_artist_repair_operations import (
    PlexArtistRepairOperations,
    invalidate_plex_artist_cache,
)
from beatneat.db.plex_artist_repair_repository import PlexArtistRepairEventStore
from beatneat.domain.plex_artist_repair import IdentityRef

OTHER_GUID = "plex://artist/5d07bc27403c640290000000"
MBID = "0f6a3d8e-3c1a-4b9e-9d34-2d3b6f0a6a11"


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


def _undecided(monkeypatch: pytest.MonkeyPatch, *, musicbrainz_name: str | None = ALAN) -> None:
    """Two Plex matches: the authority has no spelling; the stored MusicBrainz name is kept."""

    original = IdentityResolver._resolve

    def resolve(self: IdentityResolver, clean: str) -> IdentityRef:
        reference = original(self, clean)
        if reference.key == "alanoday":
            return replace(
                reference,
                canonical=None,
                source=None,
                status="needs_decision",
                musicbrainz_name=musicbrainz_name,
                musicbrainz_id=MBID,
                musicbrainz_ids=(MBID,),
            )
        return reference

    monkeypatch.setattr(IdentityResolver, "_resolve", resolve)


def _two_matches(tmp_path: Path, **settings: Any) -> tuple[Any, MergingPlex]:
    service, plex, _library = _alan_library(tmp_path, local_title="Alan O'Day", **settings)
    plex.artists["310614"]["guid"] = OTHER_GUID
    return service, plex


def test_musicbrainz_spelling_merges_the_other_agent_match_verified_and_journaled(
    tmp_path: Path, merging: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _undecided(monkeypatch)
    service, plex = _two_matches(tmp_path)
    try:
        audit = service.audit_plex_artists(classes=["duplicate_items"])
        merge = {item["rating_key"]: item for item in audit["items"]}["310614"]["merge"]
        assert merge["canonical"] == ALAN
        assert merge["canonical_source"] == "musicbrainz_name"
        assert merge["mergeable"] is True and merge["spelling_review"] is None
        assert audit["summary"]["merge"]["canonical_sources"] == {"musicbrainz_name": 1}

        preview = service.preview_plex_artist_merge(["310614"])
        assert preview["refused"] == []
        (group,) = preview["groups"]
        assert group["canonical"] == ALAN and group["canonical_source"] == "musicbrainz_name"
        assert group["primary"]["rating_key"] == "249728"
        assert group["primary_reason"] == "agent_canonical"
        # Plex matched 310614 to another online artist; the multi-match rule merges it anyway.
        assert [item["rating_key"] for item in group["duplicates"]] == ["310614"]
        assert group["duplicates"][0]["guid"] == OTHER_GUID
        assert group["refused_items"] == []
        assert any("MusicBrainz names the artist" in note for note in group["notes"])
        assert preview["settings"]["plex_artist_merge_multi_match_spelling"] == "musicbrainz"
        assert plex.writes() == []

        result = service.execute_plex_artist_merge(
            ["310614"], confirmation_id=preview["confirmation_id"]
        )
        assert result["status"] == "completed" and result["verified_count"] == 1
        (outcome,) = result["groups"]
        assert outcome["canonical_source"] == "musicbrainz_name"
        events = PlexArtistRepairEventStore(service.session_factory).events(outcome["operation_id"])
        started = events[0].details
        assert started["canonical_source"] == "musicbrainz_name"
        assert started["settings"]["plex_artist_merge_multi_match_spelling"] == "musicbrainz"
        assert events[-1].event_type == "VERIFIED"
        assert [(request[1], request[2]) for request in plex.writes()] == [
            ("/library/metadata/249728/merge", {"ids": ["310614"]})
        ]
        assert "310614" not in plex.artists
    finally:
        service.close()


def test_the_spelling_of_the_item_with_more_tracks(
    tmp_path: Path, merging: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _undecided(monkeypatch, musicbrainz_name=None)
    service, _plex = _two_matches(tmp_path, plex_artist_merge_multi_match_spelling="most_tracks")
    try:
        preview = service.preview_plex_artist_merge(["310614"])
        (group,) = preview["groups"]
        assert group["canonical"] == ALAN and group["canonical_source"] == "most_tracks"
        assert group["primary"]["rating_key"] == "249728"
        assert [item["rating_key"] for item in group["duplicates"]] == ["310614"]
        assert preview["settings"]["plex_artist_merge_multi_match_spelling"] == "most_tracks"
        result = service.execute_plex_artist_merge(
            ["310614"], confirmation_id=preview["confirmation_id"]
        )
        assert result["verified_count"] == 1
        assert result["groups"][0]["canonical_source"] == "most_tracks"
    finally:
        service.close()


@pytest.mark.parametrize(
    ("setting", "musicbrainz_name", "reason"),
    [
        ("review", ALAN, "spelling_review_setting"),
        ("musicbrainz", None, "no_musicbrainz_name"),
        ("musicbrainz", "Dan O'Day", "musicbrainz_agrees_with_none"),
    ],
)
def test_a_group_left_for_review_is_refused_and_says_why(
    tmp_path: Path,
    merging: None,
    monkeypatch: pytest.MonkeyPatch,
    setting: str,
    musicbrainz_name: str | None,
    reason: str,
) -> None:
    _undecided(monkeypatch, musicbrainz_name=musicbrainz_name)
    service, plex = _two_matches(tmp_path, plex_artist_merge_multi_match_spelling=setting)
    try:
        preview = service.preview_plex_artist_merge(["310614"])
        assert preview["groups"] == [] and preview["confirmation_id"] is None
        (refused,) = preview["refused"]
        assert refused["reason"] == "not_mergeable"
        assert [entry["code"] for entry in refused["blockers"]] == ["identity_needs_decision"]
        assert refused["canonical_source"] is None
        assert refused["spelling_review"]["code"] == reason
        audit = service.audit_plex_artists(classes=["duplicate_items"])
        assert audit["summary"]["merge"]["spelling_review_reasons"] == {reason: 1}
        assert plex.writes() == []
    finally:
        service.close()


def test_the_catalog_and_interfaces_describe_the_choice(tmp_path: Path) -> None:
    from beatneat.automation import api, mcp_server
    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths

    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        catalog = {item["name"]: item for item in service.capabilities()["operations"]}
        assert service.get_settings()["plex_artist_merge_multi_match_spelling"] == "musicbrainz"
        updated = service.update_settings({"plex_artist_merge_multi_match_spelling": "review"})
        assert updated["plex_artist_merge_multi_match_spelling"] == "review"
        with pytest.raises(ValueError):
            service.update_settings({"plex_artist_merge_multi_match_spelling": "most"})
    finally:
        service.close()
    summary = catalog["plex.artists.merge.preview"]["summary"]
    for text in ("plex_artist_merge_multi_match_spelling", "musicbrainz_name", "most_tracks"):
        assert text in summary
    for module in (api, mcp_server):
        source = Path(module.__file__).read_text(encoding="utf-8")
        assert "plex_artist_merge_multi_match_spelling" in source, module.__name__
