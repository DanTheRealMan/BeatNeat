"""Private Last.fm genre evidence uses an explicit, scoped read-only operation."""

import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.settings_profile import SettingsProfileService
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation import genre_repair_operations
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings
from beatneat.providers import lastfm_top_tags
from beatneat.providers.credentials import SecureCredentialResolver
from beatneat.providers.lastfm_top_tags import LastFmTag, LastFmTopTags

_OPERATION = "library.genres.lastfm.review"


@pytest.mark.allow_loopback
def test_lastfm_review_is_opt_in_scoped_and_read_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lastfm_top_tags, "_ATTRIBUTION_APPROVED", True)
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-lastfm")
    service = AutomationService.open(seed.app_paths)
    calls: list[tuple[str, str | None]] = []

    class Gateway:
        def lookup(self, *, artist: str, album: str | None) -> LastFmTopTags:
            calls.append((artist, album))
            return LastFmTopTags((LastFmTag("shoegaze", 80), LastFmTag("synthetic fandom", 60)))

    monkeypatch.setattr(
        genre_repair_operations,
        "create_lastfm_top_tags_gateway",
        lambda *_: Gateway(),
        raising=False,
    )
    path = str(seed.source_path)
    original = seed.source_path.read_bytes()
    try:
        with pytest.raises(ValueError, match=r"Last\.fm genre evidence"):
            service.invoke(_OPERATION, {"path": path})
        service.update_settings({"genre_lastfm_tags": True, "online_lookup_enabled": False})
        with pytest.raises(ValueError, match="online lookups"):
            service.invoke(_OPERATION, {"path": path})
        service.update_settings({"online_lookup_enabled": True})
        with pytest.raises(ValueError, match="saved library root"):
            service.invoke(_OPERATION, {"path": str(tmp_path / "untracked.mp3")})
        with pytest.raises(ValueError, match="album or artist"):
            service.invoke(_OPERATION, {"path": path, "scope": "untrusted"})
        assert calls == []

        album = service.invoke(_OPERATION, {"path": path})
        artist = service.invoke(_OPERATION, {"path": path, "scope": "artist"})
        assert len(calls) == 2
        assert calls[0][0] == calls[1][0]
        assert calls[0][1] and calls[1][1] is None
        assert album["scope"] == "album" and artist["scope"] == "artist"
        assert album["source_url"].startswith(artist["source_url"] + "/")
        for evidence in (artist, album):
            assert evidence["credit"] == {
                "text": "Data from Last.fm",
                "url": evidence["source_url"],
            }
        assert album["attribution"] == {
            "text": "Powered by AudioScrobbler and Last.fm",
            "url": "https://www.last.fm/",
        }
        assert [item["genre"] for item in album["tags"]] == ["shoegaze", None]
        assert album["tags"][0]["weighted_count"] == 80
        token = "synthetic-test-token"
        with TestClient(create_api_app(service, api_token=token)) as client:
            headers = {"Authorization": f"Bearer {token}"}
            dedicated = client.post(
                "/v1/library/genres/lastfm/review", json={"path": path}, headers=headers
            )
            generic = client.post(
                f"/v1/operations/{_OPERATION}", json={"arguments": {"path": path}}, headers=headers
            )
            assert dedicated.status_code == generic.status_code == 200
            assert dedicated.json() == generic.json() == album
            assert (
                dedicated.headers["Cache-Control"] == generic.headers["Cache-Control"] == "no-store"
            )
        assert seed.source_path.read_bytes() == original
        assert not (seed.app_paths.data_dir / "genre-repair").exists()
    finally:
        service.close()


@pytest.mark.allow_loopback
def test_lastfm_refuses_live_lookup_until_attribution_is_approved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-lastfm-hold")
    service = AutomationService.open(seed.app_paths)
    arguments = {"path": str(seed.source_path)}
    hold = lastfm_top_tags.LASTFM_TAGS_ATTRIBUTION_HOLD

    def no_gateway(*_args: object) -> None:
        pytest.fail("The attribution hold reached the provider gateway")

    def no_credentials(*_args: object) -> None:
        pytest.fail("The attribution hold reached the credential resolver")

    monkeypatch.setattr(genre_repair_operations, "create_lastfm_top_tags_gateway", no_gateway)
    monkeypatch.setattr(SecureCredentialResolver, "resolve", no_credentials)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: seed.app_paths))
    try:
        service.update_settings({"genre_lastfm_tags": True, "online_lookup_enabled": True})
        with pytest.raises(ValueError, match="approves the attribution badge"):
            service.invoke(_OPERATION, arguments)

        with TestClient(create_api_app(service, api_token="synthetic-test-token")) as client:
            headers = {"Authorization": "Bearer synthetic-test-token"}
            responses = (
                client.post("/v1/library/genres/lastfm/review", json=arguments, headers=headers),
                client.post(
                    f"/v1/operations/{_OPERATION}",
                    json={"arguments": arguments},
                    headers=headers,
                ),
            )
        for response in responses:
            assert response.status_code == 400
            assert response.json()["detail"] == hold

        async def check_mcp() -> None:
            async with Client(create_mcp_server(service)) as client:
                results = (
                    await client.call_tool("library_genres_lastfm_review", arguments),
                    await client.call_tool(
                        "operation_call", {"operation": _OPERATION, "arguments": arguments}
                    ),
                )
                for result in results:
                    assert result.is_error
                    assert hold in " ".join(getattr(item, "text", "") for item in result.content)

        asyncio.run(check_mcp())
    finally:
        service.close()
    assert main(["automation", "call", _OPERATION, "--input", json.dumps(arguments)]) == 2
    assert hold in capsys.readouterr().err


def test_private_lastfm_opt_in_stays_out_of_portable_profiles() -> None:
    profiles = SettingsProfileService()
    opted_in = UserSettings(genre_lastfm_tags=True)
    document = profiles.portable_document(opted_in)
    assert "genre_lastfm_tags" not in document["settings"]
    assert not profiles.preview_document(document, UserSettings()).settings.genre_lastfm_tags
    assert profiles.preview_document(document, opted_in).settings.genre_lastfm_tags
