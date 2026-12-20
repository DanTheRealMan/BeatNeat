"""0.8.64: a ranged series names its range in its version (T1012b).

A series still reports the tracks of an unknown year apart, but its ``version.key`` names the
range and its ``version.tracks`` counts the range's tracks, on the first read and from memory
alike, through the generic call, the typed route and the MCP tool. The whole library's figure
keeps the whole library's version.

Synthetic tracks only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from tests.unit.application.genre_history_support import Track, add_tracks, build_library
from tests.unit.automation.test_genre_history_interfaces import (  # noqa: F401
    HEADERS,
    TOKEN,
    _mcp,
    _payload,
    seeded,
    service,
)

from beatneat.application.genre_history.cube import CUBES
from beatneat.automation.api import create_api_app
from beatneat.automation.genre_history_http import route_path
from beatneat.automation.genre_history_operations import GenreHistoryOperations
from beatneat.automation.mcp_server import create_mcp_server


def _track(title: str, year: int | None, genre: str = "Rock") -> Track:
    return Track("Example", None, f"Album {year}", title, year, (genre,))


def test_a_ranged_series_names_its_range_in_its_version(tmp_path: Path) -> None:
    CUBES.clear()
    factory, _ids = build_library(
        tmp_path, (_track("Early", 1980), _track("Late", 1990, "Jazz"), _track("Undated", None))
    )
    operations = GenreHistoryOperations(factory)
    name = "analytics.genres.series"
    base = {"grain": "year", "basis": "release"}
    try:
        whole = operations.invoke(name, base)["version"]
        ranged = [
            operations.invoke(name, {**base, "year_from": low, "year_to": high})
            for low, high in ((1980, 1980), (1990, 1990), (1980, 1990))
        ]
        added = operations.invoke(
            name, {**base, "basis": "added", "year_from": 1980, "year_to": 1990}
        )["version"]
        again = operations.invoke(name, {**base, "year_from": 1980, "year_to": 1980})["version"]
        whole_again = operations.invoke(name, base)["version"]
    finally:
        CUBES.clear()
    versions = [whole, *(found["version"] for found in ranged), added]
    assert [version["tracks"] for version in versions] == [3, 1, 1, 2, 0]
    assert len({version["key"] for version in versions}) == 5
    # The unknown year is still reported apart.
    assert all(found["unknown_tracks"] == 1 for found in ranged)
    # From memory: the same range's version; the whole figure keeps the whole library's.
    assert (again["key"], again["tracks"]) == (versions[1]["key"], 1)
    assert (whole_again["key"], whole_again["tracks"]) == (whole["key"], whole["tracks"])


@pytest.mark.allow_loopback
@pytest.mark.parametrize("transport", ["http", "mcp"])
def test_typed_routes_and_tools_give_each_range_its_version(
    service: Any,  # noqa: F811 (the fixture)
    seeded: Any,  # noqa: F811 (the fixture)
    transport: str,
) -> None:
    add_tracks(
        service.session_factory,
        seeded.media_directory / "Range inventory",
        (_track("Early", 1801), _track("Late", 1802, "Jazz")),
    )
    name = "analytics.genres.series"
    windows = [{"basis": "release", "year_from": year, "year_to": year} for year in (1801, 1802)]
    if transport == "http":
        with TestClient(create_api_app(service, api_token=TOKEN)) as client:
            results = [
                client.post(route_path(name), json=window, headers=HEADERS) for window in windows
            ]
            assert all(result.status_code == 200 for result in results)
            rows = [result.json() for result in results]
    else:
        server = create_mcp_server(service)
        found = [_mcp(server, name.replace(".", "_"), window) for window in windows]
        assert all(not result.is_error for result in found)
        rows = [_payload(result) for result in found]
    assert [row["tracks"] - row["unknown_tracks"] for row in rows] == [1, 1]
    versions = [row["version"] for row in rows]
    assert [version["tracks"] for version in versions] == [1, 1]
    assert len({version["key"] for version in versions}) == 2
