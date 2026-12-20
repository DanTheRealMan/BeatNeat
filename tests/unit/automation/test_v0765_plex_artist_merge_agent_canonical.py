"""0.7.65: the merge preview takes the only agent-matched item's title when no spelling is decided.

An audit refused 64 of 80 duplicate-artist groups as
``identity_needs_decision`` ("5th Dimension" beside the agent-matched "The 5th Dimension"). Here
the synthetic Plex of the 0.7.62/0.7.63 tests holds Alan O'Day twice (a local item and the
agent-matched one), and the artist-name authority is made undecided for the artist.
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


@pytest.fixture
def undecided(monkeypatch: pytest.MonkeyPatch) -> None:
    """The artist-name authority has no canonical spelling for Alan O'Day (needs a decision)."""

    original = IdentityResolver._resolve

    def resolve(self: IdentityResolver, clean: str) -> IdentityRef:
        reference = original(self, clean)
        if reference.key == "alanoday":
            return replace(reference, canonical=None, source=None, status="needs_decision")
        return reference

    monkeypatch.setattr(IdentityResolver, "_resolve", resolve)


def _preview(tmp_path: Path, **settings: Any) -> tuple[Any, Any, dict[str, Any]]:
    service, plex, _library = _alan_library(tmp_path, **settings)
    return service, plex, service.preview_plex_artist_merge(["310614"])


def test_the_agent_matched_items_title_is_the_canonical_spelling(
    tmp_path: Path, merging: None, undecided: None
) -> None:
    service, plex, preview = _preview(tmp_path)
    try:
        audit = service.audit_plex_artists(classes=["duplicate_items"])
        merge = {item["rating_key"]: item for item in audit["items"]}["310614"]["merge"]
        assert merge["canonical"] == ALAN
        assert merge["canonical_source"] == "agent_matched_item"
        assert merge["mergeable"] is True
        assert audit["summary"]["merge"]["canonical_sources"] == {"agent_matched_item": 1}

        assert preview["refused"] == []
        (group,) = preview["groups"]
        assert group["canonical"] == ALAN
        assert group["canonical_source"] == "agent_matched_item"
        assert group["primary"]["rating_key"] == "249728"
        assert group["primary_reason"] == "agent_canonical"
        assert [item["rating_key"] for item in group["duplicates"]] == ["310614"]
        assert any("only agent-matched item (249728)" in note for note in group["notes"])
        assert preview["settings"]["plex_artist_merge_agent_match_canonical"] is True
        assert plex.writes() == []

        # The merge stays previewed, journaled and verified.
        result = service.execute_plex_artist_merge(
            ["310614"], confirmation_id=preview["confirmation_id"]
        )
        assert result["status"] == "completed" and result["verified_count"] == 1
        (outcome,) = result["groups"]
        assert outcome["canonical_source"] == "agent_matched_item"
        started = PlexArtistRepairEventStore(service.session_factory).events(
            outcome["operation_id"]
        )[0]
        assert started.details["canonical_source"] == "agent_matched_item"
        assert started.details["settings"]["plex_artist_merge_agent_match_canonical"] is True
        assert [(request[1], request[2]) for request in plex.writes()] == [
            ("/library/metadata/249728/merge", {"ids": ["310614"]})
        ]
    finally:
        service.close()


def test_with_the_setting_off_the_artist_is_refused_as_before(
    tmp_path: Path, merging: None, undecided: None
) -> None:
    service, plex, preview = _preview(tmp_path, plex_artist_merge_agent_match_canonical=False)
    try:
        assert preview["groups"] == [] and preview["confirmation_id"] is None
        (refused,) = preview["refused"]
        assert refused["reason"] == "not_mergeable"
        assert [entry["code"] for entry in refused["blockers"]] == ["identity_needs_decision"]
        assert refused["canonical_source"] is None
        assert plex.writes() == []
    finally:
        service.close()


def test_without_an_agent_matched_item_the_artist_is_refused(
    tmp_path: Path, merging: None, undecided: None
) -> None:
    service, plex, _library = _alan_library(tmp_path, agent=False)
    try:
        preview = service.preview_plex_artist_merge(["310614"])
        assert preview["groups"] == []
        (refused,) = preview["refused"]
        assert [entry["code"] for entry in refused["blockers"]] == ["identity_needs_decision"]
        assert plex.writes() == []
    finally:
        service.close()


def test_a_decided_spelling_reports_the_authoritys_source(tmp_path: Path, merging: None) -> None:
    service, _plex, preview = _preview(tmp_path)
    try:
        (group,) = preview["groups"]
        assert group["canonical"] == ALAN
        assert group["canonical_source"] not in {None, "agent_matched_item"}
    finally:
        service.close()


def test_the_catalog_and_interfaces_describe_the_merge_spelling(tmp_path: Path) -> None:
    from beatneat.automation import api, mcp_server
    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths

    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        catalog = {item["name"]: item for item in service.capabilities()["operations"]}
    finally:
        service.close()
    summary = catalog["plex.artists.merge.preview"]["summary"]
    assert "agent_matched_item" in summary
    assert "plex_artist_merge_agent_match_canonical" in summary
    for module in (api, mcp_server):
        source = Path(module.__file__).read_text(encoding="utf-8")
        assert "agent_matched_item" in source, module.__name__
