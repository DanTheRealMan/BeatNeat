"""The terminal, the API and MCP take the same patterns as desktop Settings."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.naming_fixtures import YEAR_PATTERN, NamedLibrary, named_library

from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server

PLAIN = "{album_artist}/{album}/{disc_track} - {title}.mp3"
UNKNOWN = "{album}/{mood} - {title}.mp3"


@pytest.fixture
def library(tmp_path: Path) -> Iterator[NamedLibrary]:
    with named_library(tmp_path, naming_template=PLAIN) as found:
        yield found


@pytest.fixture(
    params=(
        YEAR_PATTERN,
        "{album_artist}/{album}< ({year})>< [{edition}]>< [{release_type}]>/{title}.mp3",
    ),
    ids=("year", "year-and-release"),
)
def pattern(request: pytest.FixtureRequest) -> str:
    return str(request.param)


def test_settings_update_takes_the_parts_and_refuses_a_pattern_that_does_not_work(
    library: NamedLibrary,
    pattern: str,
) -> None:
    service = library.service
    service.invoke("settings.update", {"changes": {"naming_template": pattern}})
    assert service._settings().naming_template == pattern
    with pytest.raises(ValueError, match=r"BeatNeat has no part named \{mood\}"):
        service.invoke("settings.update", {"changes": {"naming_template": UNKNOWN}})
    assert service._settings().naming_template == pattern


@pytest.mark.allow_loopback
def test_the_http_api_takes_the_parts(library: NamedLibrary, pattern: str) -> None:
    with TestClient(create_api_app(library.service, api_token="synthetic-token")) as client:
        headers = {"Authorization": "Bearer synthetic-token"}
        saved = client.patch(
            "/v1/settings", json={"changes": {"naming_template": pattern}}, headers=headers
        )
        assert saved.status_code == 200, saved.text
        refused = client.patch(
            "/v1/settings", json={"changes": {"naming_template": UNKNOWN}}, headers=headers
        )
        assert refused.status_code >= 400
        assert "BeatNeat has no part named {mood}" in refused.text
        song = library.album("The Alders/Coastlines", 1, year="1969")[0]
        preview = client.post(
            "/v1/library/rename/preview", json={"paths": [str(song)]}, headers=headers
        )
        assert preview.status_code == 200, preview.text
        (change,) = preview.json()["changes"]
        assert Path(change["target"]).parent.name == "Coastlines (1969)"
    assert library.service._settings().naming_template == pattern


@pytest.mark.allow_loopback
def test_mcp_takes_the_parts(library: NamedLibrary, pattern: str) -> None:
    async def exercise() -> None:
        async with Client(create_mcp_server(library.service)) as client:
            saved = await client.call_tool(
                "settings_update", {"changes": {"naming_template": pattern}}
            )
            assert not saved.is_error, saved
            refused = await client.call_tool(
                "settings_update", {"changes": {"naming_template": UNKNOWN}}
            )
            assert refused.is_error
            assert "no part named {mood}" in json.dumps(
                [getattr(item, "text", "") for item in refused.content]
            )

    asyncio.run(exercise())
    assert library.service._settings().naming_template == pattern


def test_full_auto_takes_a_pattern_for_one_run(library: NamedLibrary, pattern: str) -> None:
    """``naming_template`` of library.full_auto.preview overrides the saved pattern."""

    service = library.service
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
        }
    )
    song = library.album("Incoming", 1, year="1969")[0]
    preview = service.preview_full_auto([song], naming_template=pattern)
    assert preview["preview"]["settings"]["naming_template"] == pattern
    with pytest.raises(ValueError, match=r"BeatNeat has no part named \{mood\}"):
        service.preview_full_auto([song], naming_template=UNKNOWN)
