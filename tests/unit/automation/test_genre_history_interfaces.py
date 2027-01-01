"""Genres over time: ``analytics.genres.*`` on every interface (HTTP, MCP, the generic call and
the terminal), read-only, and every mark's count equal to what Library lists for it.

The UAT sandbox only.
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
from tests.unit.application.genre_history_support import add_tracks

from beatneat import cli
from beatneat.application.genre_history.cube import CUBES
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.genre_history_catalog import GENRE_HISTORY_OPERATIONS
from beatneat.automation.genre_history_http import route_path
from beatneat.automation.genre_history_operations import GenreHistoryOperations
from beatneat.automation.interface_map import http_routes_by_operation
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback

TOKEN = "genres-over-time-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
ARGUMENTS: dict[str, dict[str, Any]] = {
    "analytics.genres.series": {"grain": "year", "measure": "albums"},
    "analytics.genres.overview": {},
    "analytics.genres.flows": {"unit": "album_artists"},
    "analytics.genres.graph": {"min_tracks": 1, "min_together": 1},
    "analytics.genres.taxonomy": {},
    "analytics.genres.artists": {"text": ""},
    "analytics.genres.owned_played": {"basis": "played", "account": ""},
    "analytics.genres.grid": {"rows_by": "key"},
    "analytics.genres.fingerprints": {"artists": 3},
    "analytics.genres.lifecycles": {"level": "family"},
}


@pytest.fixture
def seeded(tmp_path: Path) -> UatSeedResult:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-genres-over-time")


@pytest.fixture
def service(seeded: UatSeedResult) -> Iterator[AutomationService]:
    CUBES.clear()
    opened = AutomationService.open(seeded.app_paths)
    try:
        yield opened
    finally:
        opened.close()
        CUBES.clear()


def _mcp(server: Any, name: str, arguments: dict[str, Any]) -> Any:
    async def call() -> Any:
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(call())


def _payload(result: Any) -> Any:
    return json.loads("".join(getattr(item, "text", "") for item in result.content))


def _stable(document: Any) -> Any:
    """A document without the read's own time and duration."""

    if isinstance(document, dict):
        return {
            key: _stable(value)
            for key, value in document.items()
            if key not in {"read_at", "seconds", "from_memory", "version"}
        }
    if isinstance(document, list):
        return [_stable(item) for item in document]
    return document


def _artist(service: AutomationService) -> str:
    found = service.invoke("analytics.genres.artists", {"text": ""})
    assert found["artists"], found
    name: str = found["artists"][0]["name"]
    return name


def test_every_operation_is_read_only_in_the_catalog() -> None:
    catalog = {item.name: item for item in _CAPABILITIES}
    for name in GENRE_HISTORY_OPERATIONS:
        item = catalog[name]
        assert not item.mutates_media and not item.mutates_database and not item.uses_network
        assert item.confirmation == "none"
        assert "read-only" in item.summary.casefold()


def test_http_mcp_and_the_generic_call_agree(service: AutomationService) -> None:
    artist = _artist(service)
    arguments = {
        **ARGUMENTS,
        "analytics.genres.evolution": {"artists": [artist], "grouping": "family"},
    }
    server = create_mcp_server(service)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        cases = [
            *arguments.items(),
            ("analytics.genres.grid", {"mood_axis": "intensity", "mood_box": [70, 140, 0, 1]}),
            (
                "analytics.genres.grid",
                {
                    "mood_axis": "brightness",
                    "mood_across": "energy",
                    "mood_box": [0.1, 0.3, 0, 1],
                    "style": "Disco",
                },
            ),
        ]
        for name, body in cases:
            by_call = service.invoke(name, body)
            assert by_call["operation"] == name
            response = client.post(route_path(name), json=body, headers=HEADERS)
            assert response.status_code == 200, (name, response.text)
            assert _stable(response.json()) == _stable(by_call), name
            by_mcp = _payload(_mcp(server, name.replace(".", "_"), body))
            assert _stable(by_mcp) == _stable(by_call), name
            if body.get("mood_axis") == "intensity":
                assert by_call["axis"] == "intensity" and by_call["across"] == "tempo"
                assert by_call["selection"]["box"]["bpm_max"] == 140
                assert "energy_min" not in by_call["selection"]["box"]
            elif "mood_axis" in body:
                assert by_call["across"] == "energy" and by_call["style"] is None
                assert by_call["selection"]["box"]["energy_min"] == 0.1
        legacy = route_path("analytics.genres.played_by_year")
        assert client.post(legacy, json={}).status_code == 401
        assert legacy not in client.get("/openapi.json").json()["paths"]
        assert http_routes_by_operation()["analytics.genres.owned_played"] == [
            "POST /v1/analytics/genres/owned-played"
        ]
        moved = client.post(legacy, json={"account": ""}, headers=HEADERS)
        assert moved.status_code == 410
        assert "analytics.genres.owned_played" in moved.json()["detail"]
        assert "basis to played" in moved.json()["detail"]
        assert "analytics.genres.played_by_year" not in GENRE_HISTORY_OPERATIONS
        assert all(item.name != "analytics.genres.played_by_year" for item in _CAPABILITIES)
        assert client.post(route_path("analytics.genres.series"), json={}).status_code == 401
        for name, bad in (
            ("analytics.genres.series", {"grain": "century"}),
            ("analytics.genres.series", {"colour": "blue"}),
            ("analytics.genres.graph", {"max_nodes": 0}),
            ("analytics.genres.evolution", {"artists": []}),
            ("analytics.genres.select", {"marks": []}),
            ("analytics.genres.grid", {"mood_across": "energy"}),
            ("analytics.genres.grid", {"mood_axis": "intensity", "mood_across": "energy"}),
        ):
            response = client.post(route_path(name), json=bad, headers=HEADERS)
            assert response.status_code in {400, 422}, (name, bad, response.text)
    operations = GenreHistoryOperations(service.session_factory)
    with pytest.raises(ValueError, match="Unknown argument"):
        operations.invoke("analytics.genres.overview", {"colour": "blue"})


def test_typed_fingerprint_comparison_and_owned_period_reach_the_shared_read(
    service: AutomationService,
) -> None:
    name = "analytics.genres.fingerprints"
    anchor = service.invoke(name, {"artists": 3})["artists"][0]["artist"]["key"]
    server = create_mcp_server(service)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        for operation, body, key, expected in (
            (
                name,
                {"artists": 3, "sort": "similarity", "similar_to": anchor},
                "selected_artist",
                anchor,
            ),
            ("analytics.genres.owned_played", {"period": "all_time"}, "period", "all_time"),
        ):
            shared = service.invoke(operation, body)
            assert shared[key] == expected
            response = client.post(route_path(operation), json=body, headers=HEADERS)
            assert response.status_code == 200, response.text
            assert _stable(response.json()) == _stable(shared)
            assert _stable(_payload(_mcp(server, operation.replace(".", "_"), body))) == _stable(
                shared
            )


def test_the_search_and_pinned_fingerprints_reach_every_interface(
    service: AutomationService, seeded: UatSeedResult
) -> None:
    add_tracks(service.session_factory, seeded.media_directory / "genres")
    find = "analytics.genres.artists"
    plain = service.invoke(find, {"text": "rumours"})
    assert plain["artists"] == [] and "albums" not in plain
    body = {"text": "rumours", "albums_and_songs": True}
    found = service.invoke(find, body)
    (album,) = found["albums"]
    assert (album["title"], album["artist"], album["tracks"]) == ("Rumours", "Fleetwood Mac", 2)
    (song,) = service.invoke(find, {"text": "big love", "albums_and_songs": True})["songs"]
    prints = "analytics.genres.fingerprints"
    pins = {
        "artists": 1,
        "pins": [
            {"album": album["key"]},
            {"song": song["track_id"]},
            {"artist": "Miles Davis"},
        ],
        "similar_to": album["key"],
    }
    figure = service.invoke(prints, pins)
    assert [row["artist"]["name"] for row in figure["pinned"]] == [
        "Rumours",
        "Fleetwood Mac",
        "Miles Davis",
    ]
    assert figure["pinned"][0]["kind"] == "album" and figure["pinned"][0]["by"] == "Fleetwood Mac"
    assert figure["pinned"][1]["song"]["title"] == "Big Love"
    assert figure["pinned"][2]["likeness_pct"] == 0.0
    chosen = service.invoke(
        "analytics.genres.select", {"marks": [figure["pinned"][0]["artist"]["mark"]]}
    )
    assert chosen["total"] == album["tracks"]
    server = create_mcp_server(service)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        for operation, arguments in ((find, body), (prints, pins)):
            shared = service.invoke(operation, arguments)
            response = client.post(route_path(operation), json=arguments, headers=HEADERS)
            assert response.status_code == 200, response.text
            assert _stable(response.json()) == _stable(shared)
            assert _stable(
                _payload(_mcp(server, operation.replace(".", "_"), arguments))
            ) == _stable(shared)
        for bad in ([{}], [{"artist": "A", "song": 1}], [{"song": "x"}], [{"artist": " "}]):
            response = client.post(route_path(prints), json={"pins": bad}, headers=HEADERS)
            assert response.status_code in {400, 422}, bad
            with pytest.raises(ValueError, match="pins"):
                GenreHistoryOperations(service.session_factory).invoke(prints, {"pins": bad})


def test_every_mark_opens_exactly_its_tracks(
    service: AutomationService, seeded: UatSeedResult
) -> None:
    add_tracks(service.session_factory, seeded.media_directory / "genres")
    series = service.invoke("analytics.genres.series", {"grain": "decade"})
    overview = service.invoke("analytics.genres.overview", {})
    flows = service.invoke("analytics.genres.flows", {})
    graph = service.invoke("analytics.genres.graph", {"min_tracks": 1, "min_together": 1})
    albums = service.invoke("analytics.genres.series", {"measure": "albums"})
    marks = [(cell["mark"], cell["tracks"]) for cell in series["cells"] + series["unknown"]]
    marks += [(row["mark"], row["tracks"]) for row in overview["rows"]]
    marks += [(row["mark"], row["tracks"]) for row in overview["names"]]
    marks += [(row["mark"], row["tracks"]) for row in overview["families"]]
    marks += [(link["mark"], link["tracks"]) for link in flows["links"]]
    marks += [(edge["mark"], edge["tracks"]) for edge in graph["edges"] if edge["mark"]]
    marks += [(cell["mark"], cell["tracks"]) for cell in albums["cells"]]
    assert len(marks) > 5
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        for mark, tracks in marks:
            listed = client.post(
                route_path("analytics.genres.select"),
                json={"marks": [mark], "limit": 500},
                headers=HEADERS,
            ).json()
            assert listed["total"] == tracks, mark
            assert listed["count"] == min(tracks, 500), mark
            # The facet opens the same tracks through analytics.tracks (the desktop's drill).
            same = client.post(
                "/v1/analytics/tracks", json={"facets": [mark["facet"]]}, headers=HEADERS
            ).json()
            assert same["total"] == tracks, mark
    by_cli = service.invoke("analytics.genres.select", {"marks": [marks[0][0]], "limit": 0})
    assert by_cli["total"] == marks[0][1] and by_cli["items"] == []


def test_reading_every_figure_changes_nothing(service: AutomationService) -> None:
    def state() -> list[Any]:
        with service.session_factory() as session:
            connection = session.connection()
            names = [
                str(row[0])
                for row in connection.exec_driver_sql(
                    "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
                )
            ]
            return [
                (name, connection.exec_driver_sql(f'SELECT COUNT(*) FROM "{name}"').scalar_one())
                for name in names
            ]

    before = state()
    for name, body in ARGUMENTS.items():
        service.invoke(name, body)
    assert state() == before


def test_the_terminal_calls_each_operation(
    seeded: UatSeedResult, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    CUBES.clear()
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: seeded.app_paths))
    request = seeded.app_paths.data_dir / "genres.json"
    request.write_text(json.dumps({"level": "genre", "grain": "year"}), encoding="utf-8")
    code = cli.main(["automation", "call", "analytics.genres.series", "--input-file", str(request)])
    assert code == 0
    figure = json.loads(capsys.readouterr().out)
    assert figure["level"] == "genre" and figure["grain"] == "year"
    assert cli.main(["automation", "call", "analytics.genres.overview"]) == 0
    assert json.loads(capsys.readouterr().out)["coverage"]["tracks"] > 0
    assert (
        cli.main(
            ["automation", "call", "analytics.genres.owned_played", "--input", '{"basis":"played"}']
        )
        == 0
    )
    assert "by_year" in json.loads(capsys.readouterr().out)
    assert cli.main(["automation", "call", "analytics.genres.series", "--input", '{"top": 0}']) == 2
    assert "top must be" in capsys.readouterr().err


@pytest.mark.parametrize("bad_year", ["1980", 1980.0, True])
def test_routes_and_tools_refuse_a_year_that_is_not_a_whole_number(
    service: AutomationService, bad_year: object
) -> None:
    """0.8.64: the typed route and tool take a year as the generic call does: a JSON integer,
    never a string or a number with a fraction part (even a zero one), never coerced."""

    name = "analytics.genres.overview"
    data = {"basis": "release", "year_from": bad_year, "year_to": 1990}
    with pytest.raises(ValueError, match=r"whole (year|number)"):
        service.invoke(name, data)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        response = client.post(route_path(name), json=data, headers=HEADERS)
        assert response.status_code in {400, 422}, response.text
        good = client.post(route_path(name), json={**data, "year_from": 1980}, headers=HEADERS)
        assert good.status_code == 200, good.text
    server = create_mcp_server(service)
    assert _mcp(server, name.replace(".", "_"), data).is_error
    assert not _mcp(server, name.replace(".", "_"), {**data, "year_from": 1980}).is_error
