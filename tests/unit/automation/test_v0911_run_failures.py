"""The policy acts at a file boundary, even inside one confirmed batch."""

# ruff: noqa: F811 -- pytest reuses the synthetic library fixtures.
import errno
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from tests.unit.automation.test_v0761_duplicate_copies import (  # noqa: F401
    _network,
    _scan,
    library,
)
from tests.unit.automation.test_v0766_duplicate_whole_albums import _track
from tests.unit.automation.test_v0782_batched_operations import _FullAuto, _rush, full_auto  # noqa: F401
from tests.unit.automation.test_v0782_plex_check import _World, world  # noqa: F401
from tests.unit.automation.test_v0789_va_splits import _splitting

from beatneat.automation.runs import self_paused
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.writer_lease import WriterLeaseUnavailableError


def test_defaults_and_limit() -> None:
    assert UserSettings().batch_failure_policy == "stop"
    assert UserSettings().batch_failure_limit == 3
    for bad in (0, -1, 10001, True):
        with pytest.raises(ValidationError):
            UserSettings.model_validate({"batch_failure_limit": bad})


@pytest.mark.parametrize(
    ("policy", "attempts", "reason"),
    [
        ("stop_file", 1, "file_failed"),
        ("skip", 4, None),
        ("pause", 3, "failure_threshold"),
        ("stop", 4, "batch_failed"),
    ],
)
def test_restore_stops_within_one_batch(
    library: tuple[AutomationService, Path],
    monkeypatch: pytest.MonkeyPatch,
    policy: str,
    attempts: int,
    reason: str | None,
) -> None:
    service, music = library
    _network(monkeypatch)
    tracks = [_track(music / f"Song {i}.mp3", title=f"Song {i}", number=None) for i in range(4)]
    _scan(service, music)
    preview = service.preview_library_delete(tracks)
    deleted = service.execute_library_delete(tracks, confirmation_id=preview["confirmation_id"])
    service.update_settings({"batch_failure_policy": policy, "batch_failure_limit": 2})
    args = {"run_ids": [deleted["run_id"]]}
    plan = service.invoke("library.recovery.restore.preview", args)
    assert len(plan["batches"]) == 1
    restore = service.restore_duplicate
    calls = []

    def failing(operation_id: str, **kwargs: Any) -> dict[str, Any]:
        calls.append(operation_id)
        if len(calls) in (1, 3):
            raise RuntimeError("file in use")
        return restore(operation_id, **kwargs)

    monkeypatch.setattr(service, "restore_duplicate", failing)
    if policy == "pause":
        monkeypatch.setattr(
            type(service._restored_songs()),
            "finish",
            lambda *args, **kwargs: pytest.fail("Plex work after pause"),
        )
    result = service.invoke(
        "library.recovery.restore.execute", dict(args, confirmation_id=plan["confirmation_id"])
    )
    assert len(calls) == attempts
    assert result["stop_reason"] == reason
    assert result["file_counts"] == {
        "failed": 1 + int(attempts >= 3),
        "skipped": 0,
        "not_started": 4 - attempts,
    }
    assert (self_paused(result) == "failure_threshold") == (policy == "pause")
    assert result["status"] != "completed"


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (OSError(errno.ENOSPC, "device"), "disk_full"),
        (WriterLeaseUnavailableError("unavailable"), "writer_unavailable"),
        (ValueError("backup verification failed"), "unsafe_backup"),
    ],
)
def test_even_continue_stops_on_unsafe_write(
    world: _World,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    reason: str,
) -> None:
    service = world.service
    service.update_settings({"batch_failure_policy": "continue"})
    calls = []

    def fail(batch: list[Path], **kwargs: Any) -> None:
        calls.append(batch)
        raise error

    monkeypatch.setattr(service, "preview_plex_sync", fail)
    result = service._plex_check().resync_paths(
        [str(world.music / str(i) / "a.mp3") for i in range(3)],
        fields=None,
        batch_size=1,
        pause_seconds=0,
        verify=False,
    )
    assert len(calls) == 1
    assert result["stop_reason"] == reason
    assert result["file_counts"] == {"failed": 1, "skipped": 0, "not_started": 2}


def test_returned_plex_failures_pause_across_field_scopes(
    world: _World,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = world.service
    service.update_settings({"batch_failure_policy": "pause", "batch_failure_limit": 2})
    paths = [str(world.music / f"{i}.mp3") for i in range(4)]
    calls = []
    monkeypatch.setattr(service, "preview_plex_sync", lambda *a, **kw: {"confirmation_id": "c"})

    def fail(batch: list[Path], **kwargs: Any) -> dict[str, Any]:
        calls.extend(batch)
        return {"status": "partial", "failed_count": 1}

    monkeypatch.setattr(service, "execute_plex_sync", fail)
    result = service._plex_check().resync_paths(
        paths,
        fields=None,
        field_scopes={paths[0]: ["title"]},
        batch_size=12,
        pause_seconds=0,
        verify=False,
    )
    assert list(map(str, calls)) == paths[:2]
    assert self_paused(result) == "failure_threshold"
    assert result["file_counts"] == {"failed": 2, "skipped": 0, "not_started": 2}
    assert result["synchronized_paths_count"] == 0


def test_returned_full_auto_failure_and_changed_limit(
    full_auto: tuple[AutomationService, Path, _FullAuto],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music, recorder = full_auto
    tracks = [
        _track(
            music / f"Single {i}.mp3",
            title=f"Single {i}",
            number=None,
            album=f"Single {i}",
            marker=f"F{i}".encode(),
        )
        for i in range(3)
    ]
    _scan(service, music)
    service.update_settings(
        {"batch_failure_policy": "pause", "batch_failure_limit": 1, "full_auto_batch_size": 1}
    )
    plan = service.invoke("library.full_auto.batches.preview", {"paths": list(map(str, tracks))})

    def failing(paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        recorder.executes.append(list(map(str, paths)))
        return {"items": [{"path": str(paths[0]), "error": "in use"}], "failed_count": 1}

    monkeypatch.setattr(service, "execute_full_auto", failing)
    service.update_settings({"batch_failure_limit": 2})
    with pytest.raises(ValueError, match="changed"):
        service.execute_full_auto_batches(plan["batches"], confirmation_id=plan["confirmation_id"])
    service.update_settings({"batch_failure_limit": 1})
    result = service.execute_full_auto_batches(
        plan["batches"], confirmation_id=plan["confirmation_id"]
    )
    assert len(recorder.executes) == 1
    assert self_paused(result) == "failure_threshold"
    assert result["file_counts"] == {"failed": 1, "skipped": 0, "not_started": 2}


def test_removal_stops_inside_delete_chunk(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music = library
    filed, copies = _rush(music)
    _scan(service, music)
    _network(monkeypatch)
    service.update_settings({"batch_failure_policy": "stop_file"})
    op = "library.duplicates.remove.batches."
    plan = service.invoke(op + "preview", {"paths": list(map(str, filed + copies))})
    calls = []

    def fail(source: Path, **kwargs: Any) -> bool:
        calls.append(source)
        kwargs["failed"].append({"path": str(source), "message": "in use"})
        return True

    monkeypatch.setattr(service, "_delete_library_file", fail)
    result = service.invoke(
        op + "execute", {"batches": plan["batches"], "confirmation_id": plan["confirmation_id"]}
    )
    assert len(calls) == 1
    assert result["stop_reason"] == "file_failed"
    assert result["file_counts"]["failed"] == 1
    assert result["file_counts"]["not_started"] == len(copies) - 1
    assert all(p.exists() for p in filed + copies)


@pytest.mark.parametrize(
    ("policy", "error", "reason"),
    [
        ("stop_file", RuntimeError("offline"), "file_failed"),
        ("continue", WriterLeaseUnavailableError("lost"), "writer_unavailable"),
    ],
)
def test_va_repair_stops_before_the_next_track(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, policy: str, error: Exception, reason: str
) -> None:
    service, _, _, _ = _splitting(
        tmp_path, batch_failure_policy=policy, plex_check_resync_batch_size=1
    )
    try:
        op = "plex.various_artists_splits.repair."
        plan = service.invoke(op + "preview", {})
        calls = []

        def fail(paths: list[Path], **kwargs: Any) -> None:
            calls.extend(paths)
            raise error

        monkeypatch.setattr(service, "execute_plex_sync", fail)
        result = service.invoke(
            op + "execute", {"paths": plan["paths"], "confirmation_id": plan["confirmation_id"]}
        )
        assert result["stop_reason"] == reason
        assert result["batch_count"] == plan["batch_count"]
        if policy == "continue":
            return
        assert len(calls) == 1
        assert result["file_counts"] == {"failed": 1, "skipped": 0, "not_started": 1}
    finally:
        service.close()


def test_continue_after_threshold_does_not_replay_a_failed_sync(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = world.service
    service.update_settings(
        {
            "batch_failure_policy": "pause",
            "batch_failure_limit": 1,
            "plex_check_resync_verify": False,
        }
    )
    paths = [str(world.music / f"{i}.mp3") for i in range(3)]
    calls = []
    monkeypatch.setattr(service, "preview_plex_sync", lambda *a, **kw: {"confirmation_id": "c"})

    def execute(batch: list[Path], **kwargs: Any) -> dict[str, Any]:
        calls.extend(map(str, batch))
        return {"failed_count": int(len(calls) == 1)}

    monkeypatch.setattr(service, "execute_plex_sync", execute)
    from beatneat.application.batch_planning import plan_digest

    confirmation = plan_digest(service._plex_check()._resync_authority(paths, None))
    run = service.submit_operation_run(
        "plex.check.resync.execute", {"paths": paths, "confirmation_id": confirmation}
    )
    key = run["run_id"]
    paused = service.get_operation_run(key, wait_seconds=15)
    assert paused["status"] == "paused"
    assert calls == paths[:1]
    with pytest.raises(ValueError, match="confirmed"):
        service.resume_operation_run(key, arguments={"paths": paths[1:]})
    service.resume_operation_run(key)
    final = service.get_operation_run(key, wait_seconds=15)
    assert final["status"] == "completed"
    assert calls == paths
    assert final["result"]["status"] == "partial"
    assert final["result"]["file_counts"] == {"failed": 1, "skipped": 0, "not_started": 0}
    assert final["result"]["remaining_batches"] == [{"index": 0, "paths": paths[:1]}]


def test_plex_continue_keeps_failures_across_two_pauses(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.batch_planning import plan_digest

    service = world.service
    service.update_settings(
        {
            "batch_failure_policy": "pause",
            "batch_failure_limit": 1,
            "plex_check_resync_verify": False,
        }
    )
    paths = [str(world.music / f"{i}.mp3") for i in range(5)]
    sent = []

    def sync(batch: list[Path], **kwargs: Any) -> dict[str, Any]:
        (song,) = map(str, batch)
        sent.append(song)
        if song == paths[0]:
            raise ValueError("No answer")
        if song == paths[2]:
            return {"status": "attention", "failed_count": 1, "failed_items": [{"path": song}]}
        return {
            "status": "accepted",
            "verification": {"items": [{"source_path": song, "status": "synchronized"}]},
        }

    monkeypatch.setattr(service, "preview_plex_sync", lambda *a, **kw: {"confirmation_id": "c"})
    monkeypatch.setattr(service, "execute_plex_sync", sync)
    confirmation = plan_digest(service._plex_check()._resync_authority(paths, None))
    key = service.submit_operation_run(
        "plex.check.resync.execute", {"paths": paths, "confirmation_id": confirmation}
    )["run_id"]
    for position, failures in ((1, 1), (3, 2), (5, 2)):
        assert service.operation_runs.wait_live(key, 20)
        run = service.get_operation_run(key)
        result = run["result"]
        assert sent == paths[:position]
        assert result["file_counts"]["failed"] == failures
        assert result["synchronized_paths_count"] == position - failures
        assert result["remaining_batches"] == [
            {"index": i, "paths": [path]}
            for i, path in enumerate(paths)
            if i in (0, 2) or i >= position
        ]
        if position < len(paths):
            assert run["status"] == "paused"
            service.resume_operation_run(key)
    assert result["status"] == "partial"
    assert result["batches_failed"] == 2
    assert result["batches_run"] == result["batch_count"] == 5


def test_count_words_are_distinct() -> None:
    from beatneat.ui.restored_songs_words import file_counts_words

    assert (
        file_counts_words({"file_counts": {"failed": 1, "skipped": 2, "not_started": 5}})
        == "Failed 1 · Skipped 2 · Not started 5"
    )


def test_continue_removal_reaches_the_rest_of_the_unchanged_batch(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music = library
    filed, copies = _rush(music)
    _scan(service, music)
    _network(monkeypatch)
    service.update_settings({"batch_failure_policy": "pause", "batch_failure_limit": 1})
    op = "library.duplicates.remove.batches."
    plan = service.invoke(
        op + "preview", {"paths": list(map(str, filed + copies)), "synchronize_plex": False}
    )
    original = service._delete_library_file
    calls = []

    def fail(source: Path, **kwargs: Any) -> bool:
        calls.append(source)
        if len(calls) == 1:
            kwargs["failed"].append({"path": str(source), "message": "in use"})
            return True
        return original(source, **kwargs)

    monkeypatch.setattr(service, "_delete_library_file", fail)
    key = service.submit_operation_run(
        op + "execute",
        {
            "batches": plan["batches"],
            "confirmation_id": plan["confirmation_id"],
            "synchronize_plex": False,
        },
    )["run_id"]
    paused = service.get_operation_run(key, wait_seconds=15)
    assert paused["status"] == "paused"
    assert len(calls) == 1
    service.resume_operation_run(key)
    final = service.get_operation_run(key, wait_seconds=15)
    assert final["status"] == "completed"
    assert len(calls) == len(copies) and len(set(calls)) == len(copies)
    assert final["result"]["files_removed"] == len(copies) - 1
    assert final["result"]["files_failed"] == 1


def test_a_full_disk_cannot_retry_a_metadata_carry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from beatneat.automation.batch_failures import BatchFailures
    from beatneat.automation.isolated_writes import IsolatedMetadataWriter, RoundFailed

    settings = UserSettings(batch_failure_policy="skip")
    report = BatchFailures(settings, 2, "duplicates")
    writer = IsolatedMetadataWriter(
        None, candidate_prefix="test", record_decision=lambda *args: None
    )
    monkeypatch.setattr(writer, "_field_policy_refusals", lambda *args: [])
    calls = []

    def fail(plans: list[Any], *args: Any, **kwargs: Any) -> None:
        calls.append(len(plans))
        raise RoundFailed(
            cause=OSError(errno.ENOSPC, "device"),
            plan=plans[0],
            recovery_required=False,
            restored=0,
            files_in_round=len(plans),
            bulk_operation_id=None,
            playlist_carry=None,
            identities={},
            changed=[],
        )

    monkeypatch.setattr(writer, "write", fail)
    with report.listen():
        writer._write_isolating_batch(
            [SimpleNamespace(path=tmp_path / name) for name in ("one", "two")],
            tmp_path,
            settings,
            None,
            reviewed_sources=None,
        )
    assert calls == [2]
    assert report.reason == "disk_full"


def test_limit_travels_in_v118_and_an_older_profile_keeps_it() -> None:
    from beatneat.application.settings_profile import (
        V0911_PROFILE_FIELDS,
        V0913_PROFILE_FIELDS,
        SettingsProfileService,
    )

    profiles = SettingsProfileService()
    chosen = UserSettings(batch_failure_policy="pause", batch_failure_limit=7)
    document = profiles.portable_document(chosen)
    assert document["schema"] == "mp3-cleaner-settings-profile-v119"
    assert profiles.preview_document(document, UserSettings()).settings == chosen
    previous = profiles.portable_document(UserSettings(batch_failure_policy="continue"))
    previous["schema"] = "mp3-cleaner-settings-profile-v117"
    for key in V0911_PROFILE_FIELDS | V0913_PROFILE_FIELDS:
        del previous["settings"][key]
    imported = profiles.preview_document(previous, chosen).settings
    assert imported.batch_failure_limit == 7
    assert imported.batch_failure_policy == "continue"
