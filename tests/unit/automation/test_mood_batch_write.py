"""Mood tags for many measured songs: one confirmation, one resumable write, one Undo."""

import asyncio
import json
import socket
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mutagen.id3 import ID3, TIT2, TMOO
from sqlalchemy import delete, text, update

from beatneat.application.file_projection import FileProjectionError, FileProjectionService
from beatneat.application.recovery_capacity import RecoveryCapacityError
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.musical_tags import read_musical_tags
from beatneat.automation import mood_batch, mood_operations
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.mood_batch_write import MeasuredMoodTags, MoodBatchWrite
from beatneat.automation.service import AutomationService
from beatneat.automation.tag_batch_writes import MOOD, TagBatchRuns
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.models import InventoryRecordModel, ProviderCacheEntryModel
from beatneat.db.operation_run_repository import OperationRunRepository
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.domain.mood_measurements import AxisReading, MoodReading

_PREVIEW = "library.mood.batch.preview"
_EXECUTE = "library.mood.batch.execute"
_UNDO = "library.mood.batch.undo"


@pytest.fixture
def songs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[AutomationService, UatSeedResult, list[Path]]]:
    """Three measured synthetic songs without a mood tag; every measurement suggests Upbeat."""

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-mood-batch")
    paths = []
    for name in ("01 Synthetic.mp3", "02 Synthetic.mp3", "03 Synthetic.mp3"):
        path = seeded.source_path.with_name(name)
        path.write_bytes(seeded.source_path.read_bytes())
        paths.append(path)
    reading = MoodReading(
        AxisReading(0.2, "High", 0.94), AxisReading(0.3, None, 0.62), "Upbeat", 0.87
    )
    monkeypatch.setattr(mood_operations, "mood_addon_available", lambda: True)
    monkeypatch.setattr(
        mood_operations,
        "load_mood",
        lambda _settings: (SimpleNamespace(estimate=lambda _pcm: reading), "fixture-ffmpeg"),
    )
    monkeypatch.setattr(mood_batch, "load_mood", mood_operations.load_mood)
    monkeypatch.setattr(mood_batch, "mood_processes", lambda *_args, **_kwargs: 1)
    monkeypatch.setattr(mood_operations, "decode_window", lambda *args, **kwargs: b"fixture pcm")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"mood_model_directory": str(tmp_path)})
        service.scan(roots=[seeded.source_path.parent])
        with service.session_factory.begin() as session:
            session.execute(update(InventoryRecordModel).values(duration_seconds=12.0))
        yield service, seeded, paths


def _measure(service: AutomationService, paths: list[Path]) -> str:
    run = service.invoke(
        "library.mood.batch.measure", {"scope": {"paths": [str(path) for path in paths]}}
    )
    finished = service.get_operation_run(run["run_id"], wait_seconds=15)
    assert finished["status"] == "completed", finished
    return str(run["run_id"])


def _preview(service: AutomationService, paths: list[Path]) -> dict[str, Any]:
    run_id = _measure(service, paths)
    return service.invoke(_PREVIEW, {"run_id": run_id, "paths": [str(path) for path in paths]})


def _undo(service: AutomationService, **named: Any) -> dict[str, Any]:
    """The result of one Undo run."""

    run = service.invoke(_UNDO, named)
    assert run["status"] == "completed", run
    return dict(run["result"])


def _left_behind(
    service: AutomationService, confirmation: str, *, resumed_from: str | None = None
) -> str:
    """A write whose program has ended while it ran."""

    run_id = uuid4().hex
    with service.session_factory.begin() as session:
        OperationRunRepository(session.connection()).insert(
            run_id=run_id,
            operation=_EXECUTE,
            lane=None,
            status="running",
            transport="test",
            arguments={"confirmation_id": confirmation},
            items=[],
            owner=f"{socket.gethostname()}:999999:fixture",
            owner_process_id=999_999,
            progress={"resumed_from": resumed_from},
        )
    return run_id


def _controls(run_id: str, *, resumed_from: str | None = None, stop_after: int = 99) -> Any:
    done = [0]

    def report(count: int, _total: int, _current: str = "") -> None:
        done[0] = count

    return SimpleNamespace(
        run_id=run_id,
        segment=1,
        resumed_from=resumed_from,
        should_stop=lambda: done[0] >= stop_after,
        position_progress=report,
    )


def _mood(path: Path) -> tuple[str, ...]:
    return read_musical_tags(path, include_mood=True).get("mood", ())


def test_one_confirmation_writes_each_measured_mood_once_and_undoes_the_batch(songs) -> None:
    service, _seeded, paths = songs
    originals = {path: path.read_bytes() for path in paths}
    preview = _preview(service, paths)
    assert preview["ready_count"] == preview["total"] == 3
    assert [item["proposed"] for item in preview["items"]] == [{"mood": "Upbeat"}] * 3
    assert all(path.read_bytes() == original for path, original in originals.items())
    # A file that changed after the preview is left out; the others are written.
    changed = bytearray(originals[paths[1]])
    changed[-1] ^= 1
    paths[1].write_bytes(changed)

    confirmation = {"confirmation_id": preview["confirmation_id"]}
    run = service.invoke(_EXECUTE, confirmation)
    assert run["status"] == "completed", run
    result = run["result"]
    assert (result["written_count"], result["left_out_count"]) == (2, 1)
    first, held, third = result["items"]
    assert held["status"] == "blocked" and "changed since the mood preview" in held["message"]
    assert Path(first["backup_path"]).read_bytes() == originals[paths[0]]
    assert _mood(paths[0]) == _mood(paths[2]) == ("Upbeat",)
    assert paths[1].read_bytes() == bytes(changed)
    with pytest.raises(ValueError, match="mood batch preview expired or was already used"):
        service.invoke(_EXECUTE, confirmation)

    # Activity has the write as one row with one Undo for all of its songs.
    (row,) = service.invoke("history.activity", {"query": "mood tags"})["entries"]
    assert (row["title"], row["count"], row["undo_count"]) == ("Wrote mood tags to 2 files", 2, 2)
    assert (row["undo_operation"], row["undo_operation_id"]) == (_UNDO, run["run_id"])

    undone = _undo(service, run_id=run["run_id"])
    assert undone["status"] == "completed"
    assert undone["restored"] == [str(paths[2]), str(paths[0])]  # newest first
    # 0.9.10: a complete Undo stays with the write it took back, in one row.
    (row,) = service.invoke("history.activity", {"query": "mood tags"})["entries"]
    assert (row["outcome"], row["undo_operation"]) == ("undone", None)
    assert paths[0].read_bytes() == originals[paths[0]]
    assert paths[2].read_bytes() == originals[paths[2]]
    again = _undo(service, run_id=run["run_id"])
    assert (again["restored_count"], again["already_undone_count"]) == (0, 2)
    (write,) = service.invoke("library.mood.batch.writes", {})["writes"]
    assert (write["standing_count"], write["first_track"]) == (0, None)
    assert first["operation_id"] != third["operation_id"]


def test_preview_leaves_out_songs_without_an_empty_mood_tag_or_a_suggestion(
    songs, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, seeded, paths = songs
    tags = ID3(paths[0])
    tags.add(TMOO(encoding=3, text=["My own mood"]))
    tags.save(paths[0])
    service.scan(selected_files=[paths[0]])
    unsure = MoodReading(AxisReading(0.01, None, 0.35), AxisReading(0.3, None, 0.62), None, 0.3)
    sure = MoodReading(AxisReading(0.2, "High", 0.94), AxisReading(0.3, None, 0.62), "Upbeat", 0.87)
    readings = iter([sure, unsure, sure])
    monkeypatch.setattr(
        mood_batch,
        "load_mood",
        lambda _settings: (
            SimpleNamespace(estimate=lambda _pcm: next(readings)),
            "fixture-ffmpeg",
        ),
    )
    with service.session_factory.begin() as session:
        session.execute(update(InventoryRecordModel).values(duration_seconds=12.0))
    run_id = _measure(service, paths)
    # The third song gets a mood tag of its own after it was measured.
    tags = ID3(paths[2])
    tags.add(TMOO(encoding=3, text=["Added later"]))
    tags.save(paths[2])
    service.scan(selected_files=[paths[2]])
    chosen = [str(path) for path in [*paths, seeded.source_path]]
    preview = service.invoke(_PREVIEW, {"run_id": run_id, "paths": chosen})
    assert preview["ready_count"] == 0 and preview["confirmation_id"] is None
    reasons = [item["message"] for item in preview["items"]]
    assert reasons[0] == "This song already has a mood tag."
    assert reasons[1] == "The measurement was not sure enough to suggest a mood."
    assert "changed since measurement" in reasons[2]
    assert reasons[3] == "This track has no result in the selected run."


def test_a_preview_needs_a_mood_run_of_the_current_model(songs, tmp_path: Path) -> None:
    service, _seeded, paths = songs
    run_id = _measure(service, paths[:1])
    request = {"run_id": run_id, "paths": [str(paths[0])]}
    with pytest.raises(ValueError, match="Choose a mood measurement run"):
        service.invoke(_PREVIEW, {**request, "run_id": "0" * 32})
    other = tmp_path / "other-model"
    other.mkdir()
    service.update_settings({"mood_model_directory": str(other)})
    with pytest.raises(ValueError, match="mood model changed after this measurement"):
        service.invoke(_PREVIEW, request)
    service.update_settings({"mood_model_directory": str(tmp_path)})
    assert service.invoke(_PREVIEW, request)["ready_count"] == 1


def test_a_confirmation_expires_and_a_changed_recovery_folder_refuses_it(
    songs, tmp_path: Path
) -> None:
    service, _seeded, paths = songs
    original = paths[0].read_bytes()
    preview = _preview(service, paths[:1])
    key = preview["confirmation_id"]
    with service.session_factory.begin() as session:
        cache = ProviderCacheRepository(session)
        plan = cache.get(provider="mood-tag-batch-preview", key=key)
        assert plan is not None and plan.expires_at is not None
        assert plan.expires_at - plan.retrieved_at == timedelta(minutes=20)
        long_ago = datetime.now(UTC) - timedelta(minutes=21)
        cache.upsert(
            provider="mood-tag-batch-preview",
            key=key,
            payload=plan.payload,
            retrieved_at=long_ago,
            expires_at=long_ago + timedelta(minutes=20),
        )
    with pytest.raises(ValueError, match="expired or was already used"):
        service.invoke(_EXECUTE, {"confirmation_id": preview["confirmation_id"]})
    preview = _preview(service, paths[:1])
    elsewhere = tmp_path / "other-recovery"
    elsewhere.mkdir()
    service.update_settings({"backup_directory": str(elsewhere)})
    run = service.invoke(_EXECUTE, {"confirmation_id": preview["confirmation_id"]})
    assert run["status"] == "refused"
    assert "recovery folder changed" in run["error"]["message"]
    assert paths[0].read_bytes() == original


def test_continue_writes_only_the_songs_left_and_undo_works_while_paused(
    songs, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _seeded, paths = songs
    originals = {path: path.read_bytes() for path in paths}
    preview = _preview(service, paths)
    apply_one = MeasuredMoodTags._execute_claimed_track
    started, release = Event(), Event()
    applied: list[Path] = []

    def apply(operations, path, payload):
        result = apply_one(operations, path, payload)
        applied.append(path)
        if len(applied) == 2:
            started.set()
            assert release.wait(15)
        return result

    monkeypatch.setattr(MeasuredMoodTags, "_execute_claimed_track", apply)
    service.operation_runs.background = True
    run_id = service.invoke(_EXECUTE, {"confirmation_id": preview["confirmation_id"]})["run_id"]
    try:
        assert started.wait(15)
        with pytest.raises(ValueError, match="still being written"):
            TagBatchRuns(service, MOOD).undo(run_id=run_id)
        service.pause_operation_run(run_id)
    finally:
        release.set()
    paused = service.get_operation_run(run_id, wait_seconds=20)
    assert paused["status"] == "paused", paused
    assert paused["result"]["written_count"] == 2
    # One of the two written songs is undone before Continue: it stays undone.
    first = paused["result"]["items"][0]["operation_id"]
    service.operation_runs.background = False
    assert _undo(service, operation_ids=[first])["restored"] == [str(paths[0])]
    with pytest.raises(ValueError, match="original mood confirmation"):
        service.resume_operation_run(run_id, arguments={"confirmation_id": "0" * 64})
    service.resume_operation_run(run_id)
    completed = service.get_operation_run(run_id, wait_seconds=20)
    assert completed["status"] == "completed", completed
    assert applied == paths  # no song was written twice
    assert completed["result"]["written_count"] == 2
    assert "was undone" in completed["result"]["items"][0]["message"]
    assert paths[0].read_bytes() == originals[paths[0]]
    assert _mood(paths[1]) == _mood(paths[2]) == ("Upbeat",)
    assert _undo(service, run_id=run_id)["already_undone_count"] == 1
    assert {path: path.read_bytes() for path in paths} == originals


def test_an_interrupted_write_is_continued_once_without_writing_a_song_twice(songs) -> None:
    """The server can end between two songs; Continue is then another run with the same plan."""

    service, _seeded, paths = songs
    originals = {path: path.read_bytes() for path in paths}
    preview = _preview(service, paths)
    confirmation = preview["confirmation_id"]
    batch = MoodBatchWrite(service)
    first, second = uuid4().hex, uuid4().hex
    stopped = batch.execute(confirmation, _controls(first, stop_after=1))
    assert (stopped["written_count"], stopped["stopped"]) == (1, True)
    with pytest.raises(ValueError, match="already used"):
        batch.execute(confirmation, _controls(uuid4().hex))
    finished = batch.execute(confirmation, _controls(second, resumed_from=first))
    assert finished["written_count"] == 3
    assert finished["items"][0] == stopped["items"][0]
    # The interrupted run handed its plan over: it cannot be continued a second time.
    with pytest.raises(ValueError, match="already used"):
        batch.execute(confirmation, _controls(uuid4().hex, resumed_from=first))
    receipts = [item["operation_id"] for item in finished["items"]]
    undone = _undo(service, operation_ids=receipts)
    assert undone["restored"] == [str(path) for path in reversed(paths)]
    assert {path: path.read_bytes() for path in paths} == originals


def test_undo_leaves_a_song_changed_since_and_restores_the_others(songs) -> None:
    service, _seeded, paths = songs
    originals = {path: path.read_bytes() for path in paths}
    preview = _preview(service, paths)
    run = service.invoke(_EXECUTE, {"confirmation_id": preview["confirmation_id"]})
    assert run["result"]["written_count"] == 3
    tags = ID3(paths[1])
    tags.setall("TIT2", [TIT2(encoding=3, text=["Edited since"])])
    tags.save(paths[1])
    edited = paths[1].read_bytes()
    undone = _undo(service, run_id=run["run_id"])
    assert undone["status"] == "partial"
    assert undone["restored"] == [str(paths[2]), str(paths[0])]
    (left,) = undone["left_out"]
    assert left["path"] == str(paths[1]) and left["reason"]
    assert paths[1].read_bytes() == edited
    assert paths[0].read_bytes() == originals[paths[0]]
    refused = _undo(service, run_id=run["run_id"])
    assert (refused["status"], refused["already_undone_count"]) == ("refused", 2)


@pytest.mark.parametrize("restarted", [False, True], ids=["at once", "after a new start"])
def test_undo_goes_on_after_a_song_that_fails(
    songs, monkeypatch: pytest.MonkeyPatch, restarted: bool
) -> None:
    service, _seeded, paths = songs
    originals = {path: path.read_bytes() for path in paths}
    preview = _preview(service, paths)
    run = service.invoke(_EXECUTE, {"confirmation_id": preview["confirmation_id"]})
    receipts = [item["operation_id"] for item in run["result"]["items"]]
    undo_one = service.undo_review_apply
    project = FileProjectionService.project
    projected: list[str] = []

    def undo(operation_id: str) -> dict[str, Any]:
        if operation_id == receipts[1]:
            raise RuntimeError("the worker is gone")
        return undo_one(operation_id)

    def fail_once(self: FileProjectionService, operation_id: str) -> Any:
        projected.append(operation_id)
        if len(projected) == 1:
            raise FileProjectionError("The Library could not follow the file.")
        return project(self, operation_id)

    with monkeypatch.context() as patched:
        patched.setattr(service, "undo_review_apply", undo)
        patched.setattr(FileProjectionService, "project", fail_once)
        undone = _undo(service, run_id=run["run_id"])
    # The newest song's file is back although the Library could not follow it.
    assert undone["restored"] == [str(paths[2]), str(paths[0])]
    assert [entry["path"] for entry in undone["library_behind"]] == [str(paths[2])]
    assert [entry["path"] for entry in undone["left_out"]] == [str(paths[1])]
    assert (undone["status"], undone["not_started_count"]) == ("partial", 0)
    assert _mood(paths[1]) == ("Upbeat",)
    assert paths[2].read_bytes() == originals[paths[2]]
    if restarted:
        recover_media_transactions(service.session_factory)  # as the next start does
        left = [str(paths[1])]
    else:
        left = [str(paths[2]), str(paths[1])]
    rest = _undo(service, run_id=run["run_id"])
    assert (rest["restored"], rest["already_undone_count"]) == (left, 3 - len(left))
    assert (rest["library_behind"], rest["left_out"]) == ([], [])
    assert _undo(service, run_id=run["run_id"])["already_undone_count"] == 3
    assert {path: path.read_bytes() for path in paths} == originals


def test_a_recovery_folder_that_cannot_be_checked_pauses_the_write(
    songs, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _seeded, paths = songs
    preview = _preview(service, paths)
    with paths[0].open("ab") as changed:  # this one is left out
        changed.write(b"\0")
    measure_room = service._recovery_capacity

    def gone(*args: Any, **known: Any) -> Any:
        if _mood(paths[1]):
            raise RecoveryCapacityError("The recovery disk is unavailable.")
        return measure_room(*args, **known)

    with monkeypatch.context() as patched:
        patched.setattr(service, "_recovery_capacity", gone)
        run = service.invoke(_EXECUTE, {"confirmation_id": preview["confirmation_id"]})
        assert (run["status"], run["stop_reason"]) == ("paused", "fill_storage"), run
        result = run["result"]
        assert (result["written_count"], result["stopped"]) == (1, True)
        assert result["message"].startswith("The recovery disk is unavailable. Check the recovery")
        assert result["message"].endswith("then choose Continue.")
        assert [item["status"] for item in result["items"]] == ["blocked", "written"]
        # Continue waits again while the folder is still away. What is written stays listed.
        service.resume_operation_run(run["run_id"])
        again = service.get_operation_run(run["run_id"], wait_seconds=15)
        assert (again["status"], again["result"]["written_count"]) == ("paused", 1)
        assert again["result"]["items"] == [result["items"][1]]
        assert [_mood(path) for path in paths] == [(), ("Upbeat",), ()]
    service.resume_operation_run(run["run_id"])
    finished = service.get_operation_run(run["run_id"], wait_seconds=15)
    assert (finished["status"], finished["result"]["written_count"]) == ("completed", 2)
    assert finished["result"]["items"][1] == result["items"][1]
    assert _undo(service, run_id=run["run_id"])["restored_count"] == 2


def test_a_continue_that_ended_before_its_first_step_can_be_continued(songs) -> None:
    service, _seeded, paths = songs
    originals = {path: path.read_bytes() for path in paths}
    confirmation = _preview(service, paths)["confirmation_id"]
    batch = MoodBatchWrite(service)
    first = _left_behind(service, confirmation)
    written = batch.execute(confirmation, _controls(first, stop_after=1))["items"]
    # The next program ended, too, before this run had read the plan.
    second = _left_behind(service, confirmation, resumed_from=first)

    # A run that did not continue them, or a write of another preview, cannot take the plan.
    other = _left_behind(service, "0" * 64, resumed_from=first)
    for stranger in (uuid4().hex, other):
        with pytest.raises(ValueError, match="already used"):
            batch.execute(confirmation, _controls(uuid4().hex, resumed_from=stranger))

    third = service.resume_operation_run(second)["run_id"]
    finished = service.get_operation_run(third, wait_seconds=15)
    assert (finished["status"], finished["result"]["written_count"]) == ("completed", 3), finished
    assert finished["result"]["items"][0] == written[0]  # not written a second time
    # The plan now belongs to the third run: the earlier ones cannot use it again.
    for run_id, before in ((second, first), (first, None)):
        with pytest.raises(ValueError, match="already used"):
            batch.execute(confirmation, _controls(run_id, resumed_from=before))
    assert _undo(service, run_id=third)["restored_count"] == 3
    assert {path: path.read_bytes() for path in paths} == originals


def test_a_direct_undo_runs_as_a_job(songs) -> None:
    service, _seeded, paths = songs
    preview = _preview(service, paths)
    written = service.invoke(_EXECUTE, {"confirmation_id": preview["confirmation_id"]})
    service.operation_runs.background = True
    started = service.invoke(_UNDO, {"run_id": written["run_id"]})
    assert started["operation"] == _UNDO and started["run_id"] != written["run_id"]
    finished = service.get_operation_run(started["run_id"], wait_seconds=20)
    assert finished["status"] == "completed", finished
    assert finished["result"]["restored_count"] == 3
    assert [_mood(path) for path in paths] == [(), (), ()]


def test_undo_accepts_only_written_mood_tags_and_stops_between_songs(songs) -> None:
    service, _seeded, paths = songs
    preview = _preview(service, paths)
    run = service.invoke(_EXECUTE, {"confirmation_id": preview["confirmation_id"]})
    receipts = [item["operation_id"] for item in run["result"]["items"]]
    for wrong, reason in (
        ({}, "Name the run"),
        ({"run_id": run["run_id"], "operation_ids": receipts}, "Name the run"),
        ({"run_id": "0" * 32}, "Choose the run that wrote"),
        ({"operation_ids": [receipts[0], receipts[0]]}, "only once"),
    ):
        with pytest.raises(ValueError, match=reason):
            service.invoke(_UNDO, wrong)
    wrong = service.invoke(_UNDO, {"operation_ids": [*receipts, "f" * 32]})
    assert wrong["status"] == "refused"
    assert "Choose only the Undo operation IDs" in wrong["error"]["message"]
    assert all(_mood(path) == ("Upbeat",) for path in paths)
    asked = iter([False, True])
    part = service.undo_tag_batch(_UNDO, run_id=run["run_id"], is_cancelled=lambda: next(asked))
    assert (part["status"], part["stopped"]) == ("stopped", True)
    assert (part["restored"], part["not_started_count"]) == ([str(paths[2])], 2)
    submitted = service.submit_operation_run(_UNDO, {"run_id": run["run_id"]})
    finished = service.get_operation_run(submitted["run_id"], wait_seconds=15)
    assert finished["status"] == "completed", finished
    assert finished["result"]["restored"] == [str(paths[1]), str(paths[0])]
    assert finished["progress"]["percent"] == 100.0


def test_undo_says_when_nothing_names_the_files_of_a_run_any_more(songs) -> None:
    service, _seeded, paths = songs
    preview = _preview(service, paths[:1])
    run = service.invoke(_EXECUTE, {"confirmation_id": preview["confirmation_id"]})
    with service.session_factory.begin() as session:
        stored = OperationRunRepository(session.connection()).get(run["run_id"])
        assert stored is not None
        session.execute(
            delete(ProviderCacheEntryModel).where(
                ProviderCacheEntryModel.cache_key == stored.arguments["confirmation_id"]
            )
        )
        # A run of a version that recorded no files (0.9.9 and before).
        session.execute(text("DELETE FROM bulk_write_runs"))
    refused = service.invoke(_UNDO, {"run_id": run["run_id"]})
    assert refused["status"] == "refused" and "no longer kept" in refused["error"]["message"]
    (item,) = run["result"]["items"]
    service.invoke("review.undo", {"operation_id": item["operation_id"]})
    assert _mood(paths[0]) == ()


@pytest.mark.allow_loopback
def test_batch_mood_writes_cross_http_mcp_and_cli(songs, monkeypatch, capsys) -> None:
    service, seeded, paths = songs
    originals = {path: path.read_bytes() for path in paths}
    selected = {"run_id": _measure(service, paths), "paths": [str(path) for path in paths]}
    auth = {"Authorization": "Bearer fixture-mood-batch-access"}
    with TestClient(create_api_app(service, api_token="fixture-mood-batch-access")) as client:
        url = "/v1/library/mood/batch/"
        reply = client.post(url + "preview", json=selected, headers=auth)
        assert reply.status_code == 200, reply.text
        confirmation = {"confirmation_id": reply.json()["confirmation_id"]}

        async def write() -> dict[str, Any]:
            async with Client(create_mcp_server(service)) as mcp:
                reply = await mcp.call_tool("library_mood_batch_execute", confirmation)
                assert reply.is_error is False
                return json.loads(getattr(reply.content[0], "text", ""))

        run = asyncio.run(write())
        assert run["result"]["written_count"] == 3, run
        used = client.post(url + "execute", json=confirmation, headers=auth)
        assert used.status_code == 400 and "already used" in used.text
        last = {"operation_ids": [run["result"]["items"][2]["operation_id"]]}
        reply = client.post(url + "undo", json=last, headers=auth)
        assert reply.status_code == 200, reply.text
        assert reply.json()["result"]["restored"] == [str(paths[2])]

        async def undo() -> dict[str, Any]:
            async with Client(create_mcp_server(service)) as mcp:
                reply = await mcp.call_tool("library_mood_batch_undo", {"run_id": run["run_id"]})
                assert reply.is_error is False
                return json.loads(getattr(reply.content[0], "text", ""))

        assert asyncio.run(undo())["result"]["restored_count"] == 2
    assert {path: path.read_bytes() for path in paths} == originals
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: seeded.app_paths))
    capsys.readouterr()
    assert main(["automation", "call", _PREVIEW, "--input", json.dumps(selected)]) == 0
    assert json.loads(capsys.readouterr().out)["ready_count"] == 3
