"""0.8.4 (part C): ``library.statistics.*`` on every interface (HTTP, MCP, the generic call and
the terminal), the snapshots' changes after a real Apply, Undo and removal, and the writer-lease
refusals of ``library.statistics.snapshots.take``. The UAT sandbox only."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat import cli
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import create_database
from beatneat.db.writer_lease import WriterLease

pytestmark = pytest.mark.allow_loopback

TOKEN = "library-statistics-0804c-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def seeded(tmp_path: Path) -> UatSeedResult:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0804c-statistics")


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


def _text(result: Any) -> str:
    return "".join(getattr(item, "text", "") for item in result.content)


def test_http_takes_lists_gets_and_compares_snapshots(service: AutomationService) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        first = client.post("/v1/library/statistics/trend", json={}, headers=HEADERS)
        assert first.status_code == 200, first.text
        assert first.json()["latest"] is None and "No library statistics" in first.json()["message"]

        taken = client.post(
            "/v1/library/statistics/snapshots/take", json={"metrics": ["formats"]}, headers=HEADERS
        )
        assert taken.status_code == 200, taken.text
        snapshot = taken.json()["snapshot"]
        assert snapshot["trigger"] == "manual" and snapshot["track_count"] == 1
        assert snapshot["changes"] is None and snapshot["previous_id"] is None
        assert set(snapshot["metrics"]) == {"formats"}
        assert snapshot["metrics"]["formats"]["counts"] == {"mp3": 1}
        assert snapshot["taken_at"].endswith("+00:00")
        assert taken.json()["collection"]["retention"]["value"] == "standard"

        second = client.post("/v1/library/statistics/snapshots/take", json={}, headers=HEADERS)
        assert second.status_code == 200
        listed = client.post(
            "/v1/library/statistics/snapshots/list",
            json={"metrics": ["formats.counts", "covers"], "newest_first": True},
            headers=HEADERS,
        )
        assert listed.status_code == 200, listed.text
        body = listed.json()
        assert body["total"] == body["count"] == 2
        assert [item["id"] for item in body["items"]] == [
            second.json()["snapshot"]["id"],
            snapshot["id"],
        ]
        assert set(body["items"][0]["metrics"]) == {"formats", "covers"}
        assert body["items"][0]["metrics"]["formats"] == {"counts": {"mp3": 1}}
        assert body["items"][0]["changes"]["tags"] == 0
        assert body["band_order"]["lengths"][0] == "under_1_min"

        scalars_only = client.post(
            "/v1/library/statistics/snapshots/list",
            json={"triggers": ["manual"], "limit": 1},
            headers=HEADERS,
        ).json()
        assert scalars_only["total"] == 2 and scalars_only["count"] == 1
        assert "metrics" not in scalars_only["items"][0]

        got = client.post(
            "/v1/library/statistics/snapshots/get",
            json={"snapshot_id": snapshot["id"]},
            headers=HEADERS,
        )
        assert got.status_code == 200
        assert {"formats", "genres", "decades", "duplicates"} <= set(
            got.json()["snapshot"]["metrics"]
        )
        latest = client.post("/v1/library/statistics/snapshots/get", json={}, headers=HEADERS)
        assert latest.json()["snapshot"]["id"] == second.json()["snapshot"]["id"]

        trend = client.post("/v1/library/statistics/trend", json={"days": 1}, headers=HEADERS)
        assert trend.status_code == 200
        deltas = trend.json()["deltas"]
        assert deltas["track_count"] == {"latest": 1, "baseline": 1, "change": 0, "percent": 0.0}
        assert "identification.fingerprinted" in deltas
        assert trend.json()["baseline_complete"] is False
        assert trend.json()["applied"]["tags"] == 0

        for request, status in (
            (("list", {"metrics": ["Not A Path"]}), 400),
            (("list", {"since": "yesterday"}), 400),
            (("list", {"since": "2026-11-09", "until": "2026-11-08"}), 400),
            (("list", {"triggers": ["hourly"]}), 422),
            (("list", {"limit": 0}), 422),
            (("get", {"snapshot_id": 99_999}), 400),
            (("get", {"snapshot_id": 1, "latest": True}), 400),
            (("take", {"trigger": "daily"}), 422),
        ):
            (name, arguments) = request
            refused = client.post(
                f"/v1/library/statistics/snapshots/{name}", json=arguments, headers=HEADERS
            )
            assert refused.status_code == status, (name, arguments, refused.text)
        assert (
            client.post("/v1/library/statistics/trend", json={"days": 0}, headers=HEADERS)
        ).status_code == 422


def test_mcp_and_the_generic_call_run_the_same_operations(service: AutomationService) -> None:
    server = create_mcp_server(service)
    taken = _mcp(server, "library_statistics_snapshots_take", {})
    assert not taken.is_error, taken
    assert json.loads(_text(taken))["snapshot"]["trigger"] == "manual"
    listed = _mcp(server, "library_statistics_snapshots_list", {"metrics": ["all"]})
    assert not listed.is_error
    items = json.loads(_text(listed))["items"]
    assert len(items) == 1 and "lengths" in items[0]["metrics"]
    got = _mcp(server, "library_statistics_snapshots_get", {"snapshot_id": items[0]["id"]})
    assert json.loads(_text(got))["snapshot"]["id"] == items[0]["id"]
    trend = _mcp(server, "library_statistics_trend", {"days": 30, "metrics": ["formats"]})
    assert json.loads(_text(trend))["deltas"]["formats.counts.mp3"]["latest"] == 1
    refused = _mcp(server, "library_statistics_snapshots_list", {"metrics": ["../x"]})
    assert refused.is_error

    generic = service.invoke("library.statistics.snapshots.list", {"since": "2000-01-01"})
    assert generic["total"] == 1
    assert service.invoke("library.statistics.trend", {})["latest"]["id"] == items[0]["id"]
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    assert capabilities["library.statistics.snapshots.take"]["mutates_database"] is True
    assert capabilities["library.statistics.snapshots.list"]["mutates_database"] is False
    assert "library_statistics_retention" in capabilities["settings.get"]["summary"]


def test_the_changes_after_a_real_apply_undo_and_removal(
    seeded: UatSeedResult, service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = service.invoke("library.statistics.snapshots.take", {})["snapshot"]
    service.approve(seeded.source_path, seeded.candidate_id)
    preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    receipt = service.execute_review_apply(
        seeded.source_path, seeded.candidate_id, confirmation_id=str(preview["confirmation_id"])
    )
    after_apply = service.invoke("library.statistics.snapshots.take", {})["snapshot"]
    assert after_apply["changes"]["since_snapshot_id"] == first["id"]
    assert after_apply["changes"]["tags"] == 1
    service.undo_review_apply(str(receipt["operation_id"]))
    after_undo = service.invoke("library.statistics.snapshots.take", {})["snapshot"]
    assert after_undo["changes"]["undos"] == 1 and after_undo["changes"]["tags"] == 0

    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.send2trash", lambda raw: Path(raw).unlink()
    )
    removal = service.preview_library_delete([seeded.source_path])
    service.execute_library_delete(
        [seeded.source_path], confirmation_id=str(removal["confirmation_id"])
    )
    after_removal = service.invoke("library.statistics.snapshots.take", {})["snapshot"]
    assert after_removal["changes"]["removals"] == 1
    assert after_removal["track_count"] == 0
    assert after_removal["totals"] == {
        "tags": 1,
        "moves_renames": after_removal["totals"]["moves_renames"],
        "covers": after_removal["totals"]["covers"],
        "removals": 1,
        "restores": 0,
        "undos": 1,
    }
    trend = service.invoke("library.statistics.trend", {"days": 1})
    assert trend["applied"]["tags"] == 1 and trend["applied"]["removals"] == 1
    assert trend["deltas"]["track_count"]["change"] == -1


def test_a_read_only_server_refuses_the_snapshot_but_reads(tmp_path: Path) -> None:
    paths = AppPaths.from_base(tmp_path / "app")
    holder_service = AutomationService.open(paths)
    holder = WriterLease(holder_service.engine, kind="old API server", heartbeat_seconds=3_600)
    assert holder.start()
    service = AutomationService.open(paths)
    lease = cli._start_writer_lease(service, "automation API server", "automation api")
    try:
        assert not lease.held
        with TestClient(create_api_app(service, api_token=TOKEN)) as client:
            refused = client.post("/v1/library/statistics/snapshots/take", json={}, headers=HEADERS)
            listed = client.post("/v1/library/statistics/snapshots/list", json={}, headers=HEADERS)
        assert refused.status_code == 503
        assert refused.json()["detail"]["error"] == "writer_lease_unavailable"
        assert listed.status_code == 200 and listed.json()["total"] == 0
        mcp_refused = _mcp(create_mcp_server(service), "library_statistics_snapshots_take", {})
        assert mcp_refused.is_error and "writer_lease_unavailable" in _text(mcp_refused)
        # The server's own monitor takes nothing while it cannot write.
        monitor = service.start_library_statistics_monitor(start_delay_seconds=3_600)
        assert monitor.step() is None
        assert service.invoke("library.statistics.snapshots.list", {})["total"] == 0
        assert (
            service.invoke("library.statistics.snapshots.list", {})["collection"]["monitor"][
                "accepts_writes"
            ]
            is False
        )
    finally:
        service.close()
        lease.stop()
        holder.stop()
        holder_service.close()


def test_the_terminal_takes_and_reads_and_respects_a_live_writer(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))

    assert cli.main(["automation", "call", "library.statistics.snapshots.take"]) == 0
    taken = json.loads(capsys.readouterr().out)
    assert taken["snapshot"]["trigger"] == "manual"
    request = tmp_path / "list.json"
    request.write_text(json.dumps({"metrics": ["identification"]}), encoding="utf-8")
    assert (
        cli.main(
            [
                "automation",
                "call",
                "library.statistics.snapshots.list",
                "--input-file",
                str(request),
            ]
        )
        == 0
    )
    listed = json.loads(capsys.readouterr().out)
    assert listed["total"] == 1 and set(listed["items"][0]["metrics"]) == {"identification"}
    assert cli.main(["automation", "call", "library.statistics.trend"]) == 0
    assert json.loads(capsys.readouterr().out)["latest"]["id"] == taken["snapshot"]["id"]

    # Another live process holds the writer lease: a one-shot call takes no snapshot.
    engine = create_database(paths.database_path)
    holder = WriterLease(engine, kind="automation API server", heartbeat_seconds=3_600)
    assert holder.start()
    try:
        assert cli.main(["automation", "call", "library.statistics.snapshots.take"]) == 2
        error = capsys.readouterr().err
        assert "holds the database writer lease" in error and "automation API server" in error
        assert cli.main(["automation", "call", "library.statistics.snapshots.list"]) == 0
        assert json.loads(capsys.readouterr().out)["total"] == 1
    finally:
        holder.stop()
        engine.dispose()


def test_the_retention_setting_on_every_interface(
    service: AutomationService,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert UserSettings().library_statistics_retention == "standard"
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        assert (
            client.get("/v1/settings", headers=HEADERS).json()["library_statistics_retention"]
            == "standard"
        )
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"library_statistics_retention": "compact"}},
            headers=HEADERS,
        )
        assert (
            patched.status_code == 200
            and patched.json()["library_statistics_retention"] == "compact"
        )
        invalid = client.patch(
            "/v1/settings",
            json={"changes": {"library_statistics_retention": "forever"}},
            headers=HEADERS,
        )
        assert invalid.status_code == 400
        trend = client.post("/v1/library/statistics/trend", json={}, headers=HEADERS).json()
        assert trend["collection"]["retention"] == {
            "setting": "library_statistics_retention",
            "value": "compact",
            "keep_all_days": 30,
            "daily_until_days": 365,
        }
    server = create_mcp_server(service)
    updated = _mcp(
        server, "settings_update", {"changes": {"library_statistics_retention": "keep_all"}}
    )
    assert not updated.is_error
    assert '"library_statistics_retention": "keep_all"' in _text(_mcp(server, "settings_get", {}))

    paths = AppPaths.from_base(tmp_path / "terminal")
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    change = tmp_path / "change.json"
    change.write_text(
        json.dumps({"changes": {"library_statistics_retention": "keep_all"}}), encoding="utf-8"
    )
    assert cli.main(["automation", "call", "settings.update", "--input-file", str(change)]) == 0
    assert json.loads(capsys.readouterr().out)["library_statistics_retention"] == "keep_all"
