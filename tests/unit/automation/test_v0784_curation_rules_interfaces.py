"""0.7.84: rules (p)-(z) in Full Auto and on every interface.

Ruling s's band credit and ruling u's Review choice hold a proposal for Review; ruling r keeps a
much later album saved before it out of automatic writes and is bound into the Full Auto preview
only when not the default; and every setting is read and written through HTTP, MCP, the generic
call and the terminal (``beatneat automation call``), and named by ``system.capabilities``.
Synthetic data and the UAT sandbox only.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from sqlalchemy import select

from beatneat.application.release_policy import (
    BAND_RELEASE_MARKER,
    DUET_SECOND_ARTIST_ALBUM_MARKER,
    DUET_SECOND_ARTIST_REVIEW_MARKER,
    EDITION_ONLY_RELEASE_MARKER,
    LATE_EDITION_CATALOG_PROOF_MARKER,
    ORIGINAL_ALBUM_VERIFICATION_MARKER,
    PRECISION_GUARDS_POLICY_MARKER,
    SINGLE_MUCH_LATER_ALBUM_MARKER,
    AlbumChoicePolicy,
)
from beatneat.application.settings_profile import V0784_PROFILE_FIELDS
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import (
    AutomationService,
    _approved_album_artist,
    _full_auto_candidate_has_canonical_original_release,
)
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.models import InventoryRecordModel

pytestmark = pytest.mark.allow_loopback

_PROVEN = (
    "Deep Research used canonical recording data and original-release chronology "
    f"({ORIGINAL_ALBUM_VERIFICATION_MARKER}), canonical primary Album release context. Human "
    f"review remains required. {PRECISION_GUARDS_POLICY_MARKER}."
)
_CONTEXT = {
    "current_album": "Christmas Hits",
    "current_album_artist": "Various Artists",
    "current_date": "1999",
}


def _candidate(*markers: str, **changes: object) -> Any:
    summary = _PROVEN.replace(
        ". Human review", "".join(f"; {marker}" for marker in markers) + ". Human review"
    )
    values: dict[str, object] = {
        "id": "candidate",
        "provider": "musicbrainz-deep-research",
        "provider_recording_id": "recording",
        "provider_release_id": "release",
        "release_group_id": "group",
        "title": "Jingle Bell Rock",
        "artist": "Bobby Helms",
        "album": "Jingle Bell Rock",
        "release_date": "1970",
        "original_release_date": "1970",
        "edition": "Official",
        "confidence_score": 0.97,
        "recording_confidence_score": 0.97,
        "release_confidence_score": 0.49,
        "query_summary": summary,
    }
    values.update(changes)
    return SimpleNamespace(**values)


@pytest.mark.parametrize(
    "marker", [EDITION_ONLY_RELEASE_MARKER, BAND_RELEASE_MARKER, DUET_SECOND_ARTIST_REVIEW_MARKER]
)
def test_the_rulings_review_markers_hold_the_proposal(marker: str) -> None:
    assert _full_auto_candidate_has_canonical_original_release(_candidate(), **_CONTEXT)
    assert not _full_auto_candidate_has_canonical_original_release(_candidate(marker), **_CONTEXT)


@pytest.mark.parametrize("marker", [DUET_SECOND_ARTIST_ALBUM_MARKER])
def test_the_rulings_informational_markers_leave_the_usual_gates(marker: str) -> None:
    assert _full_auto_candidate_has_canonical_original_release(_candidate(marker), **_CONTEXT)


def test_ruling_r_keeps_a_much_later_album_saved_before_it_out_of_automatic_writes() -> None:
    proven_late = _candidate(SINGLE_MUCH_LATER_ALBUM_MARKER, LATE_EDITION_CATALOG_PROOF_MARKER)

    # The 0.7.73 rule: a catalog's proof of the tracklist lets the much later album through.
    assert _full_auto_candidate_has_canonical_original_release(
        proven_late, **_CONTEXT, policy=AlbumChoicePolicy(single_much_later_album="later_album")
    )
    # Ruling r (the default): the single stays the album, proof or not.
    assert not _full_auto_candidate_has_canonical_original_release(proven_late, **_CONTEXT)


@pytest.mark.parametrize(
    ("written", "album_artist"),
    [
        # credit_model_classical_artist=performer (ruling t): the performer as released.
        ("Dame Janet Baker, Geoffrey Parsons", "Dame Janet Baker, Geoffrey Parsons"),
        ("Franz Schubert", "Franz Schubert"),
        (
            "Franz Schubert; Dame Janet Baker, Geoffrey Parsons",
            "Franz Schubert; Dame Janet Baker, Geoffrey Parsons",
        ),
    ],
)
def test_ruling_t_the_album_artist_follows_the_classical_credit(
    written: str, album_artist: str
) -> None:
    """The credit model writes the artist by ``credit_model_classical_artist``; a changed album's
    album artist follows the written artist, so the performer is album artist by default."""

    assert (
        _approved_album_artist(
            current_artist="Franz Schubert",
            current_album_artist="Schubert; Janet Baker, Gerald Moore, Geoffrey Parsons",
            artist=written,
            album_locked=False,
        )
        == album_artist
    )


# ---- the UAT sandbox ---------------------------------------------------------------------------


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0784-curation-rules")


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


def test_ruling_r_is_bound_into_the_full_auto_preview_only_when_changed(
    service: AutomationService,
) -> None:
    path = _path(service)
    assert (
        "album_choice_single_much_later_album"
        not in (service.preview_full_auto([path])["preview"]["settings"])
    )
    service.update_settings({"album_choice_single_much_later_album": "later_album"})
    changed = service.preview_full_auto([path])["preview"]["settings"]
    assert changed["album_choice_single_much_later_album"] == "later_album"
    # The other rulings are research's: part of its stamp, not of the preview.
    service.update_settings({"album_choice_band_credit": "off"})
    assert (
        "album_choice_band_credit" not in (service.preview_full_auto([path])["preview"]["settings"])
    )


# ---- every interface ----------------------------------------------------------------------------

TOKEN = "curation-rules-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
_CHANGED: dict[str, str] = {
    "album_choice_edition_only_release": "review",
    "album_choice_same_day_single_soundtrack": "review",
    "album_choice_single_much_later_album": "later_album",
    "album_choice_band_credit": "singer_name",
    "album_choice_duet_without_primary_album": "duet_single",
    "album_choice_longer_take": "song_album",
    "album_choice_collection_remix": "original_album",
    "album_choice_promo_release": "any_official",
    "album_choice_split_soundtrack": "various_artists",
    "album_choice_repackage_release": "album",
}


def _mcp(server: Any, name: str, arguments: dict[str, Any]) -> Any:
    async def call() -> Any:
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(call())


def test_every_interface_reads_and_writes_the_curation_rule_settings(
    service: AutomationService,
) -> None:
    assert set(_CHANGED) == set(V0784_PROFILE_FIELDS)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert set(current.json()) >= V0784_PROFILE_FIELDS
        assert current.json()["album_choice_band_credit"] == "band"
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"album_choice_longer_take": "song_album"}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["album_choice_longer_take"] == "song_album"
        invalid = client.patch(
            "/v1/settings",
            json={"changes": {"album_choice_promo_release": "sometimes"}},
            headers=HEADERS,
        )
        assert invalid.status_code == 400

    server = create_mcp_server(service)
    updated = _mcp(
        server, "settings_update", {"changes": {"album_choice_split_soundtrack": "various_artists"}}
    )
    assert not updated.is_error, updated
    read = _mcp(server, "settings_get", {})
    assert not read.is_error, read
    text = "".join(getattr(item, "text", "") for item in read.content)
    assert '"album_choice_split_soundtrack": "various_artists"' in text
    refused = _mcp(server, "settings_update", {"changes": {"album_choice_band_credit": "either"}})
    assert refused.is_error

    generic = service.invoke("settings.update", {"changes": _CHANGED})
    assert {field: generic[field] for field in _CHANGED} == _CHANGED
    with pytest.raises(ValueError):
        service.invoke("settings.update", {"changes": {"album_choice_repackage_release": "any"}})
    settings = service.invoke("settings.get", {})
    assert {field: settings[field] for field in _CHANGED} == _CHANGED
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    summary = capabilities["settings.get"]["summary"]
    for field in _CHANGED:
        assert field in summary, field
    assert "credit_model_classical_artist" in summary


def test_the_terminal_reads_and_writes_the_curation_rule_settings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "update.json"
    request.write_text(
        json.dumps({"changes": {"album_choice_same_day_single_soundtrack": "soundtrack"}}),
        encoding="utf-8",
    )

    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["album_choice_same_day_single_soundtrack"] == (
        "soundtrack"
    )
    assert main(["automation", "call", "settings.get"]) == 0
    current = json.loads(capsys.readouterr().out)
    assert current["album_choice_same_day_single_soundtrack"] == "soundtrack"
    assert current["album_choice_edition_only_release"] == "edition"
