"""0.8.61: ``library.albums.add_to_musicbrainz.prepare`` on every interface (the UAT sandbox only).

An album research looked for and found nothing for gets a local page that seeds MusicBrainz's Add
Release form; an album with an identified track, or one research hasn't finished looking for, is
refused; nothing is sent, and the media files are not touched.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.unit.automation.test_v08xi_assistant_reads import _add_tracks

from beatneat.application.musicbrainz_add_release import ADD_RELEASE_URL
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.db.models import InventoryRecordModel

pytestmark = pytest.mark.allow_loopback

TOKEN = "add-to-musicbrainz-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
OPERATION = "library.albums.add_to_musicbrainz.prepare"


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-add-to-musicbrainz")
    opened = AutomationService.open(seeded.app_paths)
    try:
        yield opened
    finally:
        opened.close()


def _tracks(service: AutomationService) -> None:
    unknown = {"album": "Harbour Lights", "album_artist": "The Example Band", "date": "1999-04-07"}
    _add_tracks(
        service,
        [
            {
                **unknown,
                "title": "Night Ferry",
                "track_number": 2,
                "disc_number": 1,
                "duration_seconds": 187.0,
                "artist": "The Example Band",
                "identification_state": "unresolved",
                "publisher": "Example Records",
            },
            {
                **unknown,
                "title": "Low Tide",
                "track_number": 1,
                "disc_number": 1,
                "duration_seconds": 201.4,
                "artist": "The Example Band",
                "identification_state": "unresolved",
                "publisher": "Example Records",
            },
            {
                **unknown,
                "title": "Lighthouse",
                "track_number": 1,
                "disc_number": 2,
                "duration_seconds": 243.6,
                "artist": "The Example Band & Guest Singer",
                "identification_state": "unresolved",
                "publisher": "Example Records",
            },
            {
                "album": "Known Album",
                "album_artist": "Someone",
                "title": "Known",
                "identification_state": "identified",
            },
            # Research hasn't looked for this album yet: it may well find it on MusicBrainz.
            *(
                {
                    "album": "Not Researched",
                    "album_artist": "Someone Else",
                    "title": f"Waiting {number}",
                    "track_number": number,
                    "identification_state": "not_started",
                }
                for number in (1, 2)
            ),
            # Research found nothing for one track and failed on the other.
            {
                "album": "Research Failed",
                "album_artist": "Another Act",
                "title": "Found Nothing",
                "track_number": 1,
                "identification_state": "unresolved",
            },
            {
                "album": "Research Failed",
                "album_artist": "Another Act",
                "title": "Failed",
                "track_number": 2,
                "identification_state": "failed",
            },
        ],
    )


def _key(service: AutomationService, album: str) -> str:
    listed = service.invoke("library.albums.list", {"text": album, "limit": 10})
    (entry,) = [item for item in listed["albums"] if item["album"] == album]
    return str(entry["key"])


class _Hidden(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.fields: list[tuple[str, str]] = []
        self.action = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key: value or "" for key, value in attrs}
        if tag == "form":
            self.action = values.get("action", "")
        if tag == "input" and values.get("type") == "hidden":
            self.fields.append((values["name"], values["value"]))


def test_an_unidentified_album_gets_a_page_that_seeds_the_add_release_form(
    service: AutomationService,
) -> None:
    _tracks(service)
    key = _key(service, "Harbour Lights")
    with service.session_factory() as session:
        seeded = [Path(path) for (path,) in session.query(InventoryRecordModel.path)]
    media = {path: path.stat().st_mtime_ns for path in seeded if path.is_file()}
    assert media  # the sandbox's own seeded file

    result = service.invoke(OPERATION, {"album_key": key})

    assert result["sent"] is False and result["url"] == ADD_RELEASE_URL
    assert (result["title"], result["artist"]) == ("Harbour Lights", "The Example Band")
    assert (result["tracks"], result["discs"]) == (3, 2)
    fields = dict((name, value) for name, value in result["fields"])
    assert fields["name"] == "Harbour Lights"
    assert fields["events.0.date.year"] == "1999"
    assert fields["labels.0.name"] == "Example Records"
    # Disc then track number, whatever order the rows were added in.
    assert fields["mediums.0.track.0.name"] == "Low Tide"
    assert fields["mediums.0.track.0.length"] == "201400"
    assert fields["mediums.0.track.1.name"] == "Night Ferry"
    assert fields["mediums.1.track.0.name"] == "Lighthouse"
    assert (
        fields["mediums.1.track.0.artist_credit.names.0.name"] == "The Example Band & Guest Singer"
    )
    page = Path(result["page_path"])
    assert page.is_file() and page.is_relative_to(service.paths.cache_dir)
    parsed = _Hidden()
    parsed.feed(page.read_text("utf-8"))
    assert parsed.action == ADD_RELEASE_URL
    assert parsed.fields == [(name, value) for name, value in result["fields"]]
    # No media file was touched.
    assert {path: path.stat().st_mtime_ns for path in media} == media


def test_an_identified_album_or_an_unknown_key_is_refused(service: AutomationService) -> None:
    _tracks(service)
    with pytest.raises(ValueError, match="already identifies 1 of"):
        service.invoke(OPERATION, {"album_key": _key(service, "Known Album")})
    folder = service.paths.cache_dir / "musicbrainz-add-release"
    assert not folder.exists() or not any(folder.iterdir())  # nothing written for a refusal
    with pytest.raises(ValueError, match="No Library album"):
        service.invoke(OPERATION, {"album_key": "nothing\u0000here"})
    with pytest.raises(ValueError):
        service.invoke(OPERATION, {})


def test_an_album_research_hasnt_finished_is_refused_with_the_next_step(
    service: AutomationService,
) -> None:
    _tracks(service)
    with pytest.raises(ValueError, match="hasn't looked for it on MusicBrainz yet") as never:
        service.invoke(OPERATION, {"album_key": _key(service, "Not Researched")})
    assert str(never.value).startswith("Identify this album first")
    with pytest.raises(ValueError, match="hasn't finished looking for 1 of its 2 tracks") as failed:
        service.invoke(OPERATION, {"album_key": _key(service, "Research Failed")})
    assert str(failed.value).startswith("Identify this album first")
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        refused = client.post(
            "/v1/library/albums/add-to-musicbrainz/prepare",
            json={"album_key": _key(service, "Not Researched")},
            headers=HEADERS,
        )
        assert refused.status_code == 400
        assert "Identify this album first" in refused.text
    folder = service.paths.cache_dir / "musicbrainz-add-release"
    assert not folder.exists() or not any(folder.iterdir())


def test_the_page_is_one_per_album_and_says_how_the_release_is_seeded(
    service: AutomationService,
) -> None:
    _tracks(service)
    key = _key(service, "Harbour Lights")
    first = service.invoke(OPERATION, {"album_key": key})
    again = service.invoke(OPERATION, {"album_key": key})
    assert first["page_path"] == again["page_path"]  # written over, not piled up
    assert len(list(Path(first["page_path"]).parent.iterdir())) == 1
    assert any("official album" in note for note in first["notes"])
    page = Path(first["page_path"]).read_text("utf-8")
    assert "Research found no MusicBrainz release for this album." in page


def test_http_and_mcp_return_the_same_seed(service: AutomationService) -> None:
    _tracks(service)
    key = _key(service, "Harbour Lights")
    generic = service.invoke(OPERATION, {"album_key": key})
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        response = client.post(
            "/v1/library/albums/add-to-musicbrainz/prepare",
            json={"album_key": key},
            headers=HEADERS,
        )
        assert response.status_code == 200
        assert response.json()["fields"] == generic["fields"]
        refused = client.post(
            "/v1/library/albums/add-to-musicbrainz/prepare",
            json={"album_key": _key(service, "Known Album")},
            headers=HEADERS,
        )
        assert refused.status_code == 400

    async def call() -> Any:
        async with Client(create_mcp_server(service)) as client:
            return await client.call_tool(
                "library_albums_add_to_musicbrainz_prepare", {"album_key": key}
            )

    result = asyncio.run(call())
    assert result.structured_content["fields"] == generic["fields"]
