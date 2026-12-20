"""0.8.61: ``analytics.tracks`` opens several bars at once, on every interface.

The desktop's chart multi-selection lists the tracks of any of its marks; the interfaces take
the same ``facets`` (several rows' ``drill.facet``) and ``level`` (a row's ``drill.level``: an
album or artist figure adds how many albums or artists the tracks are). HTTP, MCP and the
terminal's generic call agree. The UAT sandbox only; read-only.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.unit.application.analytics_qc_support import qc_library

from beatneat import cli
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.config import AppPaths
from beatneat.db.engine import create_database

pytestmark = pytest.mark.allow_loopback

TOKEN = "analytics-0861-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def seeded(tmp_path: Path) -> UatSeedResult:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0861-analytics")
    # The QC library's tracks in the sandbox's database (several bars per chart).
    engine = create_database(seeded.app_paths.database_path)
    try:
        qc_library(engine, seeded.root / "qc")
    finally:
        engine.dispose()
    return seeded


@pytest.fixture
def service(seeded: UatSeedResult) -> Iterator[AutomationService]:
    opened = AutomationService.open(seeded.app_paths)
    try:
        yield opened
    finally:
        opened.close()


def _payload(result: Any) -> Any:
    return json.loads("".join(getattr(item, "text", "") for item in result.content))


def _rows(service: AutomationService, metric: str) -> list[dict[str, Any]]:
    figures = service.invoke("analytics.metrics", {"metrics": [metric]})
    return [row for row in figures["metrics"][0]["rows"] if (row["drill"] or {}).get("facet")]


def test_facets_list_the_tracks_of_any_of_the_bars(service: AutomationService) -> None:
    rows = _rows(service, "tracks_by_format")
    assert len(rows) >= 2
    first, second = rows[0], rows[1]
    assert first["drill"]["level"] == "tracks"
    facets = [first["drill"]["facet"], second["drill"]["facet"]]
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        both = client.post(
            "/v1/analytics/tracks", json={"facets": facets, "limit": 500}, headers=HEADERS
        )
        assert both.status_code == 200, both.text
        body = both.json()
        assert body["total"] == first["values"][0] + second["values"][0]
        assert body["slice"]["facets"] == facets and body["slice"]["facet"] == facets[0]
        assert body["slice"]["level"] == "tracks" and "albums" not in body
        # Different dimensions combine with AND.
        decade = next(row for row in _rows(service, "tracks_by_decade") if row["values"][0])
        mixed = client.post(
            "/v1/analytics/tracks",
            json={"facets": [facets[0], decade["drill"]["facet"]]},
            headers=HEADERS,
        ).json()
        assert mixed["total"] <= min(first["values"][0], decade["values"][0])
        for bad in (
            {"facets": [{"dimension": "colour", "value": "blue"}]},
            {"level": "genres"},
        ):
            response = client.post("/v1/analytics/tracks", json=bad, headers=HEADERS)
            assert response.status_code in {400, 422}, (bad, response.text)
        too_many = [{"dimension": "year", "value": str(1800 + n)} for n in range(257)]
        assert (
            client.post(
                "/v1/analytics/tracks", json={"facets": too_many}, headers=HEADERS
            ).status_code
            == 422
        )


def test_an_artist_figures_level_counts_its_artists(service: AutomationService) -> None:
    rows = _rows(service, "artists_by_debut_decade")
    assert rows and all(row["drill"]["level"] == "artists" for row in rows)
    for row in rows:
        listed = service.invoke(
            "analytics.tracks", {"facet": row["drill"]["facet"], "level": "artists", "limit": 1}
        )
        assert listed["artists"] == row["values"][0], row
    albums = _rows(service, "albums_by_genre")
    for row in albums:
        listed = service.invoke(
            "analytics.tracks", {"facet": row["drill"]["facet"], "level": row["drill"]["level"]}
        )
        assert listed["albums"] == row["values"][0], row


def test_mcp_and_the_terminal_take_the_facets(
    service: AutomationService,
    seeded: UatSeedResult,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = _rows(service, "tracks_by_format")
    facets = [rows[0]["drill"]["facet"], rows[1]["drill"]["facet"]]
    expected = service.invoke("analytics.tracks", {"facets": facets})["total"]

    async def call() -> Any:
        async with Client(create_mcp_server(service)) as client:
            return await client.call_tool("analytics_tracks", {"facets": facets})

    assert _payload(asyncio.run(call()))["total"] == expected
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: seeded.app_paths))
    argument = json.dumps({"facets": facets, "limit": 1})
    assert cli.main(["automation", "call", "analytics.tracks", "--input", argument]) == 0
    assert json.loads(capsys.readouterr().out)["total"] == expected
    capability = next(item for item in _CAPABILITIES if item.name == "analytics.tracks")
    assert "`facets`" in capability.summary and "`level`" in capability.summary
