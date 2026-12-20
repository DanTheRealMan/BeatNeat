"""0.7.73: the album-choice rules in Full Auto and on every interface.

The rules' Review markers hold a proposal; the artist's own soundtrack album is a proven album
like any other; Full Auto's pre-LP single year and the edit rule are settings bound into the
preview only when not the default; a reviewer's approval is written as it stands; and every
setting is read and written through HTTP, MCP and the generic call. Synthetic data and the UAT
sandbox only.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from sqlalchemy import select

import beatneat.automation.service as automation_module
from beatneat.application.artwork_service import ArtworkDiscovery
from beatneat.application.release_policy import (
    ARTIST_SOUNDTRACK_MARKER,
    B_SIDE_SINGLE_MARKER,
    DUET_PARTNER_ALBUM_MARKER,
    EDIT_IDENTITY_MARKER,
    EXACT_CATALOG_TRACK_MARKER,
    HITS_COLLECTION_DEBUT_MARKER,
    MIXED_CREDIT_SOUNDTRACK_MARKER,
    ORIGINAL_ALBUM_VERIFICATION_MARKER,
    ORIGINAL_SINGLE_MARKER,
    PRECISION_GUARDS_POLICY_MARKER,
    SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER,
    SOUNDTRACK_CREDIT_UNVERIFIED_MARKER,
    AlbumChoicePolicy,
)
from beatneat.application.settings_profile import V0773_PROFILE_FIELDS
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import (
    AutomationService,
    _candidate_has_parent_album_track_proof,
    _full_auto_candidate_has_canonical_original_release,
    _single_only_original_is_automatic,
)
from beatneat.db.models import InventoryRecordModel

pytestmark = pytest.mark.allow_loopback

_PROVEN = (
    "Deep Research used canonical recording data and original-release chronology "
    f"({ORIGINAL_ALBUM_VERIFICATION_MARKER}), canonical primary Album release context. Human "
    f"review remains required. {PRECISION_GUARDS_POLICY_MARKER}."
)
_CONTEXT = {
    "current_album": "Movie Hits of 1999",
    "current_album_artist": "Various Artists",
    "current_date": "2001",
}


def _candidate(summary: str = _PROVEN, **changes: object) -> Any:
    values: dict[str, object] = {
        "id": "candidate",
        "provider": "musicbrainz-deep-research",
        "provider_recording_id": "recording",
        "provider_release_id": "release",
        "release_group_id": "group",
        "title": "Save Me",
        "artist": "Aimee Mann",
        "album": "Magnolia",
        "release_date": "1999-12-07",
        "original_release_date": "1999",
        "edition": "Official",
        "confidence_score": 0.97,
        "recording_confidence_score": 0.97,
        "release_confidence_score": 0.49,
        "query_summary": summary,
    }
    values.update(changes)
    return SimpleNamespace(**values)


def _marked(marker: str) -> str:
    return _PROVEN.replace(". Human review", f"; {marker}. Human review")


def test_the_artists_own_soundtrack_album_is_a_proven_album() -> None:
    assert _full_auto_candidate_has_canonical_original_release(_candidate(), **_CONTEXT)
    # Ruling e: an informational marker.
    soundtrack = _candidate(_marked(ARTIST_SOUNDTRACK_MARKER))
    assert _full_auto_candidate_has_canonical_original_release(soundtrack, **_CONTEXT)


@pytest.mark.parametrize(
    "marker",
    [
        MIXED_CREDIT_SOUNDTRACK_MARKER,
        SOUNDTRACK_CREDIT_UNVERIFIED_MARKER,
        B_SIDE_SINGLE_MARKER,
        SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER,
        DUET_PARTNER_ALBUM_MARKER,
        HITS_COLLECTION_DEBUT_MARKER,
    ],
)
def test_the_rules_review_markers_hold_the_proposal(marker: str) -> None:
    assert not _full_auto_candidate_has_canonical_original_release(
        _candidate(_marked(marker)), **_CONTEXT
    )


def test_the_single_only_year_is_a_setting() -> None:
    single = _candidate(
        _marked(ORIGINAL_SINGLE_MARKER),
        album="Save Me",
        original_release_date="1970",
        release_date="1970",
    )
    assert not _single_only_original_is_automatic(single)
    assert _single_only_original_is_automatic(single, last_year=1970)
    assert not _full_auto_candidate_has_canonical_original_release(single, **_CONTEXT)
    assert _full_auto_candidate_has_canonical_original_release(
        single,
        **_CONTEXT,
        policy=AlbumChoicePolicy(single_only_automatic_last_year=1970),
    )


def test_the_edit_rule_is_a_setting() -> None:
    track = _candidate(_marked(EXACT_CATALOG_TRACK_MARKER))
    assert _candidate_has_parent_album_track_proof(track)
    assert not _candidate_has_parent_album_track_proof(track, edit_album="exact_version")
    edit = _candidate(_marked(EDIT_IDENTITY_MARKER))
    assert _full_auto_candidate_has_canonical_original_release(edit, **_CONTEXT)
    assert not _full_auto_candidate_has_canonical_original_release(
        edit, **_CONTEXT, policy=AlbumChoicePolicy(edit_album="exact_version")
    )


# ---- the UAT sandbox ---------------------------------------------------------------------------


class _NoArtwork:
    def discover(self, _release_id: str | None, **kwargs: Any) -> ArtworkDiscovery:
        return ArtworkDiscovery(release=None, candidates=(), context_id=str(kwargs["context_id"]))


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0773-album-choice")


@pytest.fixture
def service(seeded: Any) -> Iterator[AutomationService]:
    opened = AutomationService.open(seeded.app_paths)
    try:
        opened.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        yield opened
    finally:
        opened.close()


def _path(service: AutomationService) -> Path:
    with service.session_factory() as session:
        record = session.scalar(select(InventoryRecordModel))
        assert record is not None
        return Path(record.path)


def test_full_autos_two_settings_are_bound_into_the_preview_only_when_changed(
    service: AutomationService,
) -> None:
    path = _path(service)
    default = service.preview_full_auto([path])["preview"]["settings"]
    assert "full_auto_single_only_automatic_last_year" not in default
    assert "album_choice_edit_album" not in default
    service.update_settings(
        {
            "full_auto_single_only_automatic_last_year": 1970,
            "album_choice_edit_album": "exact_version",
        }
    )
    changed = service.preview_full_auto([path])["preview"]["settings"]
    assert changed["full_auto_single_only_automatic_last_year"] == 1970
    assert changed["album_choice_edit_album"] == "exact_version"
    # Research's own settings are part of its stamp, not of the preview.
    service.update_settings({"album_choice_duet_album": "earliest_album"})
    assert "album_choice_duet_album" not in service.preview_full_auto([path])["preview"]["settings"]


def test_a_reviewers_soundtrack_album_is_written_as_it_stands(
    service: AutomationService, seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A soundtrack title and its lead artist, which research would hold (rulings e, i)."""

    service.approve_values(
        seeded.source_path,
        album="The Bodyguard: Original Soundtrack Album",
        album_artist="Whitney Houston",
        date="1992-11-17",
        evidence_note="The Bodyguard is Whitney Houston's album for her songs.",
    )
    monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
    monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
    monkeypatch.setattr(
        automation_module, "create_artwork_discovery_service", lambda *_a, **_k: _NoArtwork()
    )
    path = _path(service)
    preview = service.preview_full_auto([path])
    item = service.execute_full_auto([path], confirmation_id=str(preview["confirmation_id"]))[
        "items"
    ][0]
    written = inspect_media(Path(str(item.get("target_path") or _path(service)))).metadata

    assert item["outcome"] == "applied", item
    assert written.album == "The Bodyguard: Original Soundtrack Album"
    assert written.album_artist == "Whitney Houston"


# ---- every interface ----------------------------------------------------------------------------

TOKEN = "album-choice-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


def _mcp(server: Any, name: str, arguments: dict[str, Any]) -> Any:
    async def call() -> Any:
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(call())


def test_every_interface_reads_and_writes_the_album_choice_settings(
    service: AutomationService,
) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert set(current.json()) >= V0773_PROFILE_FIELDS
        assert current.json()["album_choice_artist_soundtrack"] == "artist_album"
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"album_choice_mixed_credit_soundtrack": "various_artists"}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["album_choice_mixed_credit_soundtrack"] == "various_artists"
        invalid = client.patch(
            "/v1/settings",
            json={"changes": {"album_choice_archival_score_years": 0}},
            headers=HEADERS,
        )
        assert invalid.status_code == 400

    server = create_mcp_server(service)
    updated = _mcp(
        server, "settings_update", {"changes": {"album_choice_duet_album": "earliest_album"}}
    )
    assert not updated.is_error, updated
    refused = _mcp(server, "settings_update", {"changes": {"album_choice_duet_album": "either"}})
    assert refused.is_error
    # 0.7.73: MCP names the refusal (typed tool error) instead of an opaque crash.
    text = "".join(getattr(item, "text", "") for item in refused.content)
    assert '"status": 400' in text and '"error": "refused"' in text

    generic = service.invoke(
        "settings.update", {"changes": {"full_auto_single_only_automatic_last_year": 1969}}
    )
    assert generic["full_auto_single_only_automatic_last_year"] == 1969
    with pytest.raises(ValueError):
        service.invoke("settings.update", {"changes": {"album_choice_edit_album": "any"}})
    settings = service.invoke("settings.get", {})
    assert (
        settings["album_choice_mixed_credit_soundtrack"],
        settings["album_choice_duet_album"],
        settings["full_auto_single_only_automatic_last_year"],
    ) == ("various_artists", "earliest_album", 1969)
