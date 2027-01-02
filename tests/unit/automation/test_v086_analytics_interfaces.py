"""0.8.6: ``analytics.*`` on every interface (HTTP, MCP, the generic call and the terminal).

The figures each interface returns are the desktop's (``application/library_analytics``), and
``analytics.tracks`` lists exactly the tracks a bar's drill-down opens. Read-only throughout:
the database is unchanged. The UAT sandbox only.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.unit.application.genre_history_support import Track, build_library

from beatneat import cli
from beatneat.application.library_analytics import METRICS, TAB_IDS, compute_tab
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.automation.analytics_operations import AnalyticsOperations
from beatneat.automation.api import create_api_app
from beatneat.automation.genre_history_http import REQUESTS
from beatneat.automation.genre_history_operations import GenreHistoryOperations
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.config import AppPaths
from beatneat.db.models import IdentificationCandidateModel

pytestmark = pytest.mark.allow_loopback

TOKEN = "analytics-0810-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
OPERATIONS = ("analytics.metrics", "analytics.catalog", "analytics.tracks")


@pytest.fixture
def seeded(tmp_path: Path) -> UatSeedResult:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0810-analytics")


@pytest.fixture
def service(seeded: UatSeedResult) -> Iterator[AutomationService]:
    opened = AutomationService.open(seeded.app_paths)
    try:
        yield opened
    finally:
        opened.close()


def _mcp(server: Any, name: str, arguments: dict[str, Any]) -> Any:
    async def call() -> Any:
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(call())


def _payload(result: Any) -> Any:
    return json.loads("".join(getattr(item, "text", "") for item in result.content))


def _without_times(document: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in document.items()
        if key not in {"read_at", "elapsed_milliseconds"}
    }


def test_the_year_alias_keeps_legacy_answers_and_both_ranges(tmp_path: Path) -> None:
    """Check the counts and genre cells recorded with these four tracks in 0.8.65."""
    tracks = (
        Track("Band", None, "After", "Remaster", 2011, ("Rock",), added=2022),
        Track("Band", None, "Before", "Early pressing", 1973, ("Rock",), added=2020),
        Track("Band", None, "Else", "Later song", 2012, ("Jazz",), added=2022),
        Track("Band", None, "Demo", "Demo", None, ("Jazz",), added=2021),
    )
    factory, ids = build_library(tmp_path, tracks)
    try:
        with factory.begin() as session:
            session.add(
                IdentificationCandidateModel(
                    id="synthetic-remaster",
                    inventory_record_id=ids[0],
                    provider="fixture",
                    title="Remaster",
                    artist="Band",
                    status="applied",
                    rank=1,
                    original_release_date="1973-03-05",
                    confidence_score=1.0,
                    query_summary="synthetic",
                    retrieved_at=datetime(2024, 1, 1, tzinfo=UTC),
                )
            )
        analytics = AnalyticsOperations(factory, document=lambda row: row)
        genres = GenreHistoryOperations(factory)
        first = {"year_from": 1973, "year_to": 1973}
        reissues = {"year_from": 2011, "year_to": 2012}
        added = {"basis": "added", "year_from": 2022, "year_to": 2022}
        counts = [
            analytics.metrics(metrics=["tracks_by_format"], filters=item)["metrics"][0]["rows"][0][
                "values"
            ][0]
            for item in ({}, first, reissues, {"year_to": 2011})
        ]
        answers = []
        for data in (
            {},
            {"filters": first},
            first,
            {"filters": reissues, **first},
            {"filters": first, **added},
            {"filters": reissues, **added},
        ):
            result = genres.invoke("analytics.genres.series", {"grain": "year", **data})
            answers.append(
                (
                    result["basis"],
                    result["tracks"],
                    result["unknown_tracks"],
                    [(cell["period"], cell["key"], cell["tracks"]) for cell in result["cells"]],
                )
            )
        assert counts == [4, 1, 2, 2]
        assert answers == [
            ("original", 4, 1, [("1973", "rock", 2), ("2012", "jazz", 1)]),
            ("original", 1, 0, [("1973", "rock", 1)]),
            ("original", 3, 1, [("1973", "rock", 2)]),
            ("original", 1, 0, [("1973", "rock", 1)]),
            ("added", 0, 0, []),
            ("added", 2, 0, [("2022", "jazz", 1), ("2022", "rock", 1)]),
        ]
        operation = "analytics.genres.series"
        by_alias = genres.invoke(operation, {**added, "year_by": "added"})
        assert by_alias["tracks"] == 2 and by_alias["basis"] == "added"
        with pytest.raises(ValueError, match=r"year_by.*basis"):
            genres.invoke(operation, {**added, "year_by": "release"})
    finally:
        factory.kw["bind"].dispose()


def test_the_chosen_year_reaches_the_same_metrics_and_tracks_on_every_interface(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: service.paths))
    request = {"year_from": 1800, "year_to": 2100, "year_by": "added"}
    for operation, model in REQUESTS.items():
        if "year_from" in model.model_fields:
            assert "year_by" in model.model_fields
            with pytest.raises(ValueError, match=r"year_by.*basis"):
                service.invoke(operation, {"year_by": "added", "basis": "release"})
    server = create_mcp_server(service)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        for operation, arguments in (
            ("analytics.metrics", {"metrics": ["tracks_by_format"], "filters": request}),
            ("analytics.tracks", {"limit": 1, "filters": request}),
            ("analytics.genres.series", request),
        ):
            value = service.invoke(operation, arguments)
            path = "/v1/" + operation.replace(".", "/")
            response = client.post(path, json=arguments, headers=HEADERS)
            assert response.status_code == 200, response.text
            tool = _payload(_mcp(server, operation.replace(".", "_"), arguments))
            assert (
                cli.main(["automation", "call", operation, "--input", json.dumps(arguments)]) == 0
            )
            terminal = json.loads(capsys.readouterr().out)
            for answer in (value, response.json(), tool, terminal):
                if operation == "analytics.metrics":
                    assert answer["filters"]["year_by"] == "added"
                    assert answer["metrics"] == value["metrics"]
                elif operation == "analytics.tracks":
                    assert answer["slice"]["filters"]["year_by"] == "added"
                    assert answer["total"] == value["total"]
                else:
                    assert answer["basis"] == "added"
                    assert answer["cells"] == value["cells"]
        for name in ("tracks", "metrics"):
            bad = client.post(
                f"/v1/analytics/{name}", json={"filters": {"year_by": "played"}}, headers=HEADERS
            )
            assert bad.status_code == 400 and "analytics.genres.series" in bad.text


def test_the_operations_are_read_only_in_the_catalog() -> None:
    catalog = {item.name: item for item in _CAPABILITIES}
    for name in OPERATIONS:
        item = catalog[name]
        assert not item.mutates_media and not item.mutates_database and not item.uses_network
        assert item.confirmation == "none"


def test_http_returns_the_desktops_figures_and_refuses_bad_requests(
    service: AutomationService,
) -> None:
    desktop = compute_tab(service.session_factory, "formats").document()
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        assert client.post("/v1/analytics/metrics", json={}).status_code == 401
        overview = client.post("/v1/analytics/metrics", json={}, headers=HEADERS)
        assert overview.status_code == 200, overview.text
        body = overview.json()
        assert body["tab"] == "overview"
        assert body["metrics"][0]["metric"] == "library_kpis"
        formats = client.post(
            "/v1/analytics/metrics", json={"tab": "formats"}, headers=HEADERS
        ).json()
        assert _without_times(formats)["metrics"] == desktop["metrics"]
        named = client.post(
            "/v1/analytics/metrics",
            json={
                "metrics": ["tracks_by_format", "changes_by_month"],
                "filters": {"genres": ["", "Rock"], "year_from": 1950, "year_to": 2030},
            },
            headers=HEADERS,
        ).json()
        assert [item["metric"] for item in named["metrics"]] == [
            "tracks_by_format",
            "changes_by_month",
        ]
        assert named["filters"]["genres"] == ["", "Rock"]
        assert named["metrics"][0]["filtered"] and not named["metrics"][1]["filtered"]
        everything = client.post(
            "/v1/analytics/metrics", json={"metrics": ["all"]}, headers=HEADERS
        ).json()
        assert len(everything["metrics"]) == len(METRICS)
        for bad in (
            {"tab": "nope"},
            {"metrics": ["nope"]},
            {"metrics": []},
            {"filters": {"year_from": 1990, "year_to": 1980}},
            {"filters": {"colour": "blue"}},
            {"unknown": True},
        ):
            response = client.post("/v1/analytics/metrics", json=bad, headers=HEADERS)
            assert response.status_code in {400, 422}, (bad, response.text)

        catalog = client.post(
            "/v1/analytics/catalog", json={"filter_options": True}, headers=HEADERS
        ).json()
        assert [item["tab"] for item in catalog["tabs"]] == list(TAB_IDS)
        assert [item["group"] for item in catalog["tabs"]] == [
            "overview",
            *(["collection"] * 6),
            "quality",
            *(["changes_and_services"] * 3),
        ]
        assert catalog["left_out"] and catalog["filter_options"]["folders"]
        assert (
            client.post("/v1/analytics/catalog", json={}, headers=HEADERS).json()["filter_options"]
            is None
        )


def test_tracks_lists_exactly_what_a_bar_counts(service: AutomationService) -> None:
    figures = service.invoke("analytics.metrics", {"metrics": ["tracks_by_format"]})
    rows = figures["metrics"][0]["rows"]
    assert rows
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        for row in rows:
            listed = client.post(
                "/v1/analytics/tracks",
                json={"facet": row["drill"]["facet"], "limit": 500},
                headers=HEADERS,
            ).json()
            assert listed["total"] == row["values"][0], row
            assert listed["slice"]["facet"] == row["drill"]["facet"]
            suffix = "." + row["key"]
            assert all(item["path"].casefold().endswith(suffix) for item in listed["items"])
        every = client.post("/v1/analytics/tracks", json={}, headers=HEADERS).json()
        kpis = service.invoke("analytics.metrics", {"metrics": ["library_kpis"]})
        assert every["total"] == kpis["metrics"][0]["rows"][0]["values"][0]
        bad = client.post(
            "/v1/analytics/tracks",
            json={"facet": {"dimension": "colour", "value": "blue"}},
            headers=HEADERS,
        )
        assert bad.status_code == 400
        assert (
            client.post("/v1/analytics/tracks", json={"limit": 501}, headers=HEADERS).status_code
            == 422
        )


def test_mcp_and_the_generic_call_return_the_same_figures(service: AutomationService) -> None:
    server = create_mcp_server(service)
    by_mcp = _payload(_mcp(server, "analytics_metrics", {"tab": "health"}))
    by_call = service.invoke("analytics.metrics", {"tab": "health"})
    assert _without_times(by_mcp) == _without_times(by_call)
    catalog = _payload(_mcp(server, "analytics_catalog", {}))
    assert catalog["tabs"][1]["group"] == "collection"
    assert catalog["tabs"][1]["title"] == "Growth and storage"
    assert {item["metric"] for item in catalog["metrics"]} == set(METRICS)
    tracks = _payload(
        _mcp(server, "analytics_tracks", {"facet": {"dimension": "format", "value": "mp3"}})
    )
    assert tracks["slice"]["facet"] == {"dimension": "format", "value": "mp3"}
    generic = _payload(
        _mcp(
            server,
            "operation_call",
            {"operation": "analytics.metrics", "arguments": {"metrics": ["tracks_by_length"]}},
        )
    )
    assert generic["metrics"][0]["metric"] == "tracks_by_length"


def test_reading_the_figures_changes_nothing(service: AutomationService) -> None:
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
    for tab_id in TAB_IDS:
        service.invoke("analytics.metrics", {"tab": tab_id})
    service.invoke("analytics.catalog", {"filter_options": True})
    service.invoke("analytics.tracks", {"facet": {"dimension": "decade", "value": "unknown"}})
    assert state() == before


def test_the_terminal_calls_each_operation(
    seeded: UatSeedResult, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: seeded.app_paths))
    request = seeded.app_paths.data_dir / "analytics.json"
    request.write_text(json.dumps({"tab": "lengths"}), encoding="utf-8")
    assert cli.main(["automation", "call", "analytics.metrics", "--input-file", str(request)]) == 0
    figures = json.loads(capsys.readouterr().out)
    assert [item["metric"] for item in figures["metrics"]] == [
        "length_kpis",
        "tracks_by_length",
        "longest_tracks",
    ]
    assert cli.main(["automation", "call", "analytics.catalog"]) == 0
    tabs = json.loads(capsys.readouterr().out)["tabs"]
    assert tabs[0]["tab"] == tabs[0]["group"] == "overview"
    assert tabs[-1]["group"] == "changes_and_services"
    assert cli.main(["automation", "call", "analytics.tracks", "--input", '{"limit": 2}']) == 0
    assert json.loads(capsys.readouterr().out)["limit"] == 2
    assert cli.main(["automation", "call", "analytics.metrics", "--input", '{"tab": "x"}']) == 2
    assert "tab must be one of" in capsys.readouterr().err
