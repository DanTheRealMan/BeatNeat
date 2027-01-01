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
from beatneat.automation.api import CoverOnlyBatchRequest, create_api_app
from beatneat.automation.cover_only_runs import _poster_state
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
        with pytest.raises(ValueError, match='There is no argument "paths"'):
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


def test_a_big_albums_cover_is_planned_as_a_run_and_written_from_it(
    seeded: Any, tmp_path: Path
) -> None:
    """0.9.9: each track is read in full, so a window plans a big album through the server as a
    run. Its plan is the same one: Apply writes exactly those tracks."""

    paths = [
        _add_track(
            seeded, f"0{index} Song.mp3", album="Paper Moons", album_artist="Mara Quill", title="A"
        )
        for index in (1, 2, 3)
    ]
    image = tmp_path / "reviewed.png"
    image.write_bytes(_png("navy", size=400))
    service = AutomationService.open(seeded.app_paths)
    service.operation_runs.background = True
    told: list[tuple[int, int, str]] = []
    try:
        arguments = {
            "path": str(paths[0]),
            "scope": "cohort",
            "paths": [str(path) for path in paths],
            "image_path": str(image),
        }
        run = service.submit_operation_run("artwork.cover_only.preview", arguments)
        planned = _await_status(service, run["run_id"], "completed")["result"]
        json.dumps(planned)
        assert planned["cohort_count"] == 3
        written = service.execute_cover_only_batch(
            [{"path": str(paths[0]), "confirmation_id": planned["confirmation_id"]}],
            synchronize_plex=False,
        )
        result = _await_status(service, written["run_id"], "completed")["result"]
        assert result["written"] == 3
        service.preview_cover_only(
            paths[0],
            scope="cohort",
            paths=paths,
            image_path=image,
            progress=lambda *at: told.append(at),
        )
        assert [at[:2] for at in told] == [(0, 3), (1, 3), (2, 3)]
    finally:
        service.close()


@pytest.mark.parametrize(
    ("asked", "mode", "expected"),
    [
        (None, "manual", None),
        (None, "automatic", False),
        (True, "manual", True),
        (False, "automatic", None),
    ],
)
def test_a_cover_run_updates_plex_as_asked_and_says_what_happened(
    seeded: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    asked: bool | None,
    mode: str,
    expected: bool | None,
) -> None:
    """0.9.9: a person can ask for the posters also when Settings update Plex by hand only."""

    second = _add_track(
        seeded, "Low Tide.mp3", album="Low Tide", album_artist="Mara Quill", title="Low Tide"
    )
    image = tmp_path / "reviewed.png"
    image.write_bytes(_png("navy", size=400))
    service = AutomationService.open(seeded.app_paths)
    settings = service._settings().model_copy(update={"plex_enabled": True, "plex_sync_mode": mode})
    monkeypatch.setattr(service, "_settings", lambda: settings)
    synced: list[Path] = []

    def compare(paths: list[Path], **_more: Any) -> dict[str, Any]:
        synced.extend(paths)
        return {"confirmation_id": "sync"}

    def sync(paths: list[Path], **_more: Any) -> dict[str, Any]:
        if paths == [second]:
            raise ValueError("Plex did not answer.")
        return {"verification": {"items": [{"status": "matched", "differences": {}}]}}

    monkeypatch.setattr(service, "preview_plex_sync", compare)
    monkeypatch.setattr(service, "execute_plex_sync", sync)
    paths = [seeded.values_track, second]
    try:
        albums = [
            {
                "path": str(path),
                "confirmation_id": service.preview_cover_only(path, image_path=image)[
                    "confirmation_id"
                ],
            }
            for path in paths
        ]
        more = {} if asked is None else {"synchronize_plex": asked}
        run = service.execute_cover_only_batch(albums, **more)
        result = _await_status(service, run["run_id"], "completed")["result"]
        assert result["written"] == 2  # the covers are written, whatever Plex answers
        told = result["plex_posters"]
        if expected is None:
            assert not synced and not any(told.values())
        else:
            assert synced == paths
            assert told == {
                "updated": 1,
                "not_in_plex": 0,
                "open": 1,
                "reason": "Plex did not answer.",
            }
    finally:
        service.close()


def test_a_poster_counts_as_updated_only_when_plex_shows_it() -> None:
    def state(*items: dict[str, Any], **more: Any) -> tuple[str, str]:
        return _poster_state({"verification": {"items": list(items)}, **more})

    missing = {"status": "not_in_plex"}
    same = {"status": "matched", "differences": {}}
    title = {"status": "different", "differences": {"title": {}}}
    poster = {"status": "different", "differences": {"artwork": {}}}
    assert state(missing, missing) == ("not_in_plex", "")
    assert state(same, missing) == state(title) == ("updated", "")
    told = [{"message": "Plex keeps another poster."}]
    assert state(same, poster, attention_items=told) == ("open", "Plex keeps another poster.")
    assert _poster_state({"status": "failed", "message": "Gone."}) == ("open", "Gone.")


def test_clients_that_do_not_name_plex_leave_it_to_settings() -> None:
    album = {"path": "M:/Music/Song.mp3", "confirmation_id": "a" * 32}
    assert CoverOnlyBatchRequest(albums=[album]).synchronize_plex is None
    assert CoverOnlyBatchRequest(albums=[album], synchronize_plex=True).synchronize_plex is True
