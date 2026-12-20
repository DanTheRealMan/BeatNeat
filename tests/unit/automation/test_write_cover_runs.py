"""Cover-batch controls never grant fresh write authority to remaining albums."""

from __future__ import annotations

import json
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from fastapi.testclient import TestClient
from tests.unit.automation.test_v0770_cover_only_writes import _add_track, _png, seeded

from beatneat import cli
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.automation.api import create_api_app
from beatneat.automation.runs_client import RunsClient
from beatneat.automation.service import AutomationService

__all__ = ["seeded"]


@pytest.mark.parametrize("control", ["stop", "pause"])
def test_stop_and_continue_keep_the_original_confirmed_albums(
    seeded: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, control: str
) -> None:
    first = seeded.values_track
    second = _add_track(
        seeded,
        "Another Track.mp3",
        album="Another Album",
        album_artist="Another Artist",
        title="Another Song",
    )
    original_second = second.read_bytes()
    image = tmp_path / "reviewed.png"
    image.write_bytes(_png("navy", size=400))
    service = AutomationService.open(seeded.app_paths)
    service.operation_runs.background = True
    entered = Event()
    release = Event()
    execute = service._execute_confirmed_artwork_plan
    touched = []

    def after_start(plan: Any, **options: Any) -> dict[str, Any]:
        touched.append(plan.source)
        if plan.source == first:
            entered.set()
            assert release.wait(10)
        return execute(plan, **options)

    monkeypatch.setattr(service, "_execute_confirmed_artwork_plan", after_start)
    try:
        plans = [
            {
                "path": str(path),
                "confirmation_id": service.preview_cover_only(path, image_path=image)[
                    "confirmation_id"
                ],
            }
            for path in (first, second)
        ]
        initial = service.execute_cover_only_batch(plans, synchronize_plex=False)
        run_id = initial["run_id"]
        assert entered.wait(10)
        with pytest.raises(ValueError, match="preview"):
            service.execute_cover_only_batch(plans, synchronize_plex=False)
        if control == "stop":
            service.stop_operation_run(run_id)
        else:
            service.pause_operation_run(run_id)
        release.set()
        stopped = _await_status(service, run_id, "paused")
        assert stopped["stop_reason"] == "paused"
        assert second.read_bytes() == original_second
        assert stopped["result"]["written"] == 1
        fresh = AutomationService.open(seeded.app_paths)
        try:
            with pytest.raises(ValueError, match="preview the remaining covers"):
                fresh.resume_operation_run(run_id)
            assert service.get_operation_run(run_id)["status"] == "paused"
        finally:
            fresh.close()
        with pytest.raises(ValueError, match="original cover"):
            service.resume_operation_run(run_id, arguments={"paths": [str(first)]})
        service.resume_operation_run(run_id)
        result = _await_status(service, run_id, "completed")["result"]
        assert touched == [first, second]
        assert result["written"] == 2 and len(result["undo"]["operation_ids"]) == 2
        for path in first, second:
            picture = read_media_embedded_front_cover(path)
            assert picture is not None and picture.data == image.read_bytes()
    finally:
        release.set()
        service.close()


def _await_status(service: AutomationService, run_id: str, status: str) -> dict[str, Any]:
    for _ in range(15):
        document = service.get_operation_run(run_id, wait_seconds=0.5)
        if document["status"] == status:
            return document
        assert document["status"] != "failed", document.get("error")
    pytest.fail(f"Run did not reach {status}: {document}")


@pytest.mark.allow_loopback
def test_cli_previews_and_writes_via_the_same_running_server(
    seeded: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    track = seeded.values_track
    image = tmp_path / "reviewed.png"
    image.write_bytes(_png("teal", size=400))
    service = AutomationService.open(seeded.app_paths)
    service.operation_runs.background = True
    fake_token = "synthetic-api-token"
    client = TestClient(create_api_app(service, api_token=fake_token))

    def request(_self: RunsClient, method: str, path: str, body: Any = None) -> Any:
        response = client.request(
            method, path, json=body, headers={"Authorization": f"Bearer {fake_token}"}
        )
        assert response.status_code == 200, response.text
        return response.json()

    monkeypatch.setattr(RunsClient, "_request", request)
    try:
        results = []
        preview = {"path": str(track), "image_path": str(image)}
        for operation, arguments in (
            ("artwork.cover_only.preview", lambda: preview),
            (
                "artwork.cover_only_batch.execute",
                lambda: {
                    "albums": [
                        {
                            "path": str(track),
                            "confirmation_id": results[0]["result"]["confirmation_id"],
                        }
                    ],
                    "synchronize_plex": False,
                },
            ),
        ):
            assert (
                cli.main(
                    [
                        "automation",
                        "runs",
                        "submit",
                        operation,
                        "--input",
                        json.dumps(arguments()),
                        "--wait",
                        "10",
                        "--url",
                        "http://127.0.0.1:9",
                        "--token",
                        fake_token,
                    ]
                )
                == 0
            )
            results.append(json.loads(capsys.readouterr().out))
        assert results[1]["result"]["written"] == 1
        cover = read_media_embedded_front_cover(track)
        assert cover is not None and cover.data == image.read_bytes()
    finally:
        client.close()
        service.close()
