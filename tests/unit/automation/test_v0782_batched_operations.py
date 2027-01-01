"""0.7.82 part B (roadmap 28): tool-planned batches.

Separate scripts packed the batches of every large write: an album-aware removal script
(folder-connected components under 256 groups / 1,000 paths and a split-expansion loop: six of
twelve batches needed a second preview because a batch named only part of an album) and
a restore script (one ``duplicates.restore`` call per copy, 2,264 calls). The tool now plans
batches that never split an album or one recording's copies, skips standing refusals, takes any
number of paths, and restores a whole removal run by its id. Synthetic MP3 files, temporary
databases and fakes only (Full Auto's own preview and execute are replaced by recorders).
"""

from __future__ import annotations

import shutil
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from tests.unit.automation.test_v0761_duplicate_copies import (  # noqa: F401
    _network,
    _scan,
    library,
)
from tests.unit.automation.test_v0766_duplicate_whole_albums import _album, _track

from beatneat.application.batch_planning import RefusalMemory
from beatneat.automation.batched_operations import _refusal_status
from beatneat.automation.duplicate_copy_operations import DuplicateCopyOperations
from beatneat.automation.service import AutomationService
from beatneat.db.repositories import normalize_path
from beatneat.domain.not_in_library import not_in_library


def _rush(music: Path) -> tuple[list[Path], list[Path]]:
    filed = _album(music / "Main Library" / "My Music" / "Rush" / "A Farewell To Kings")
    archive = music / "Shared Archive" / "Rush" / "A Farewell To Kings"
    archive.mkdir(parents=True)
    copies = [Path(shutil.copy2(path, archive / path.name)) for path in filed]
    return filed, copies


def _loose_pair(music: Path) -> tuple[Path, Path]:
    # Another song than the album's: its copies are a group of their own.
    first = _track(music / "Assorted" / "Rush - Tom Sawyer.mp3", title="Tom Sawyer", number=None)
    second = music / "Assorted" / "Rush - Tom Sawyer-Copy(1).mp3"
    shutil.copy2(first, second)
    return first, second


# -- the duplicates removal --------------------------------------------------------------------


@pytest.mark.parametrize("over_limit", [True, False])
def test_only_the_removal_group_limit_can_retry_a_refused_preview_in_smaller_batches(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    over_limit: bool,
) -> None:
    from beatneat.automation import duplicate_copy_operations

    service, music = library
    filed, copies = _rush(music)
    paths = [*filed, *copies, *_loose_pair(music)]
    _scan(service, music)
    _network(monkeypatch)
    # The combined preview exceeds the test limit. Each whole component fits on its own.
    monkeypatch.setattr(duplicate_copy_operations, "MAX_REMOVE_GROUPS", len(filed))
    preview = DuplicateCopyOperations.preview
    attempts = []

    def checked_preview(operations: DuplicateCopyOperations, **kwargs: Any) -> dict[str, Any]:
        attempts.append(len(kwargs["paths"]))
        if not over_limit and len(attempts) == 1:
            raise ValueError("These groups require another review.")
        try:
            return preview(operations, **kwargs)
        except ValueError as exc:
            # A translated explanation must not change whether the batch can split.
            exc.args = ("Too many copies.",)
            raise

    monkeypatch.setattr(DuplicateCopyOperations, "preview", checked_preview)
    plan = service.preview_duplicate_copies_batches(paths, synchronize_plex=False)
    if over_limit:
        assert attempts[0] == len(paths)
        assert sorted(attempts[1:]) == [2, len(filed) + len(copies)]
        assert plan["batch_count"] == 2 and plan["oversized"] == []
    else:
        assert attempts == [len(paths)]
        assert plan["batch_count"] == 0 and plan["files_removed"] == 0
        assert plan["oversized"][0]["code"] == "batch_preview_refused"
        assert plan["oversized"][0]["item_count"] == len(paths)
    assert all(path.is_file() for path in paths)


def test_a_planned_removal_never_splits_an_album_and_restores_by_its_run_id(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    filed, copies = _rush(music)
    loose = _loose_pair(music)
    _scan(service, music)
    _network(monkeypatch)
    # Small batches: the album pair (12 files) is still one batch, never split.
    service.update_settings({"duplicates_batch_max_files": 4, "duplicates_batch_max_groups": 2})
    named = [*filed[:3], *copies[:3], *loose]
    sidecar = copies[0].with_suffix(".lrc")
    sidecar.write_bytes(b"synthetic lyrics")
    album_image = copies[0].with_name("Folder.jpg")
    album_image.write_bytes(b"synthetic folder art")

    plan = service.invoke(
        "library.duplicates.remove.batches.preview", {"paths": [str(path) for path in named]}
    )

    assert plan["read_only"] is True and plan["added_album_files"] == 6
    assert plan["batch_count"] == 2
    album_batch = next(batch for batch in plan["batches"] if batch["path_count"] == 12)
    assert set(album_batch["paths"]) == {str(path) for path in (*filed, *copies)}
    assert album_batch["files_removed"] == 6
    assert {item["path"] for item in album_batch["companions"]} == {
        str(sidecar),
        str(album_image),
    }
    assert plan["files_removed"] == 7
    assert plan["refused_by_reason"] == {}
    # The plan binds its batches: another order of the same batches is the same plan.
    batches = [dict(batch, paths=list(reversed(batch["paths"]))) for batch in plan["batches"]]
    with pytest.raises(ValueError, match="changed since the plan"):
        service.invoke(
            "library.duplicates.remove.batches.execute",
            {"batches": batches[:1], "confirmation_id": plan["confirmation_id"]},
        )

    result = service.invoke(
        "library.duplicates.remove.batches.execute",
        {"batches": batches, "confirmation_id": plan["confirmation_id"]},
    )

    assert result["status"] == "completed", result
    assert result["files_removed"] == 7 and result["batches_completed"] == 2
    assert all(path.is_file() for path in filed) and not any(p.exists() for p in copies)
    assert not sidecar.exists() and not album_image.exists()
    completed = next(item for item in result["batches"] if item.get("companion_completed"))
    assert {item["path"] for item in completed["companion_completed"]} == {
        str(sidecar),
        str(album_image),
    }
    receipt = next(
        item
        for group in completed["groups"]
        for item in group["removed"]
        if item["path"] == str(copies[0])
    )
    assert set(receipt["companion_paths"]) == {str(sidecar), str(album_image)}
    assert len(result["run_ids"]) == 2
    # One bulk restore by the planned run's id (no restore call per copy).
    restore = service.invoke(
        "library.recovery.restore.preview", {"run_ids": [result["batch_run_id"]]}
    )
    assert restore["restorable_count"] == 9 and restore["refused_count"] == 0
    restored = service.invoke(
        "library.recovery.restore.execute",
        {"run_ids": [result["batch_run_id"]], "confirmation_id": restore["confirmation_id"]},
    )
    assert restored["restored_count"] == 9 and restored["failed_count"] == 0
    assert all(path.is_file() for path in copies)
    assert sidecar.read_bytes() == b"synthetic lyrics"
    assert album_image.read_bytes() == b"synthetic folder art"
    again = service.invoke(
        "library.recovery.restore.preview", {"run_ids": [result["batch_run_id"]]}
    )
    assert again["restorable_count"] == 0 and again["already_restored_count"] == 9


@pytest.mark.parametrize("change_waiting_batch", [False, True])
def test_stopped_duplicate_run_continues_with_the_same_undo_and_unstarted_batches(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    change_waiting_batch: bool,
) -> None:
    service, music = library
    originals, copies = _rush(music)
    loose = _loose_pair(music)
    paths = [*originals, *copies, *loose]
    bytes_before = {path: path.read_bytes() for path in paths}
    _scan(service, music)
    service.update_settings({"duplicates_batch_max_files": 4})
    plan = service.preview_duplicate_copies_batches(paths, synchronize_plex=False)
    assert plan["batch_count"] == 2
    service.operation_runs.background = True
    batch_finished = Event()
    allow_boundary = Event()
    executed: list[tuple[Path, ...]] = []
    execute = DuplicateCopyOperations.execute

    def record(operations: DuplicateCopyOperations, **arguments: Any) -> dict[str, Any]:
        executed.append(tuple(arguments["paths"]))
        result = execute(operations, **arguments)
        if len(executed) == 1:
            batch_finished.set()
            if not allow_boundary.wait(15):
                raise RuntimeError("The test's stop request did not arrive.")
        return result

    with monkeypatch.context() as scoped:
        scoped.setattr(DuplicateCopyOperations, "execute", record)
        run = service.submit_operation_run(
            "library.duplicates.remove.batches.execute",
            {
                "batches": plan["batches"],
                "confirmation_id": plan["confirmation_id"],
                "synchronize_plex": False,
            },
        )
        run_id = run["run_id"]
        try:
            assert batch_finished.wait(15)
            # 0.8.61: Pause keeps the run for Continue (the Stop of before 0.8.61).
            service.pause_operation_run(run_id)
        finally:
            allow_boundary.set()
        stopped = service.get_operation_run(run_id, wait_seconds=15)
        assert stopped["status"] == "paused" and stopped["stop_reason"] == "paused"
        assert stopped["result"]["batches_completed"] == 1
        assert stopped["controls"]["resume"]
        with pytest.raises(ValueError, match="original duplicate removal plan"):
            service.resume_operation_run(run_id, arguments={"synchronize_plex": True})
        assert set(stopped["result"]["run_ids"])
        if change_waiting_batch:
            changed = Path(plan["batches"][1]["paths"][0])
            bytes_before[changed] += b"changed while stopped"
            changed.write_bytes(bytes_before[changed])

        service.resume_operation_run(run_id)
        completed = service.get_operation_run(run_id, wait_seconds=15)
        assert completed["status"] == "completed"
        assert len(executed) == 2 and executed[0] != executed[1]
        assert completed["result"]["batches_completed"] == (1 if change_waiting_batch else 2)
        assert completed["result"]["batches_changed"] == int(change_waiting_batch)
        assert completed["result"]["batch_run_id"] == stopped["result"]["batch_run_id"]

    service.restore_duplicate_copies(completed["result"]["batch_run_id"])
    assert {path: path.read_bytes() for path in paths} == bytes_before


def test_a_batch_that_changed_since_the_preview_is_skipped_and_the_others_run(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    filed, copies = _rush(music)
    loose = _loose_pair(music)
    _scan(service, music)
    _network(monkeypatch)
    service.update_settings({"duplicates_batch_max_files": 4})
    plan = service.invoke(
        "library.duplicates.remove.batches.preview",
        {"paths": [str(path) for path in (*filed, *copies, *loose)]},
    )
    # The loose copy changes after the preview (its batch must not run as planned).
    with loose[1].open("ab") as stream:
        stream.write(b"\0" * 10)

    result = service.invoke(
        "library.duplicates.remove.batches.execute",
        {"batches": plan["batches"], "confirmation_id": plan["confirmation_id"]},
    )

    statuses = {batch["path_count"]: batch["status"] for batch in result["batches"]}
    assert statuses == {12: "completed", 2: "batch_changed"}
    assert result["status"] == "partial" and result["files_removed"] == 6
    assert loose[0].is_file() and loose[1].is_file()


def test_the_words_for_a_song_outside_the_library_mean_a_changed_batch() -> None:
    assert _refusal_status(ValueError(not_in_library("C:/Music/A.mp3"))) == "batch_changed"
    assert _refusal_status(ValueError("The recovery folder is full.")) == "batch_refused"


def test_a_refused_group_is_a_standing_refusal_next_time(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    loose = _loose_pair(music)
    _scan(service, music)
    _network(monkeypatch)
    service.update_settings({"backup_directory": None})  # a network removal is refused

    first = service.invoke(
        "library.duplicates.remove.batches.preview", {"paths": [str(path) for path in loose]}
    )
    assert first["batch_count"] == 0
    assert first["refused_by_reason"] == {"backup_directory_required": 1}
    memory = RefusalMemory(service.session_factory).summary()
    assert memory == {"library.duplicates.remove": {"backup_directory_required": 2}}

    second = service.invoke(
        "library.duplicates.remove.batches.preview", {"paths": [str(path) for path in loose]}
    )
    assert second["standing_refusal_count"] == 1
    assert second["standing_refusals"][0]["code"] == "backup_directory_required"
    assert second["batch_count"] == 0 and second["refused_by_reason"] == {}

    retried = service.invoke(
        "library.duplicates.remove.batches.preview",
        {"paths": [str(path) for path in loose], "retry_refused": True},
    )
    assert retried["standing_refusal_count"] == 0
    assert retried["refused_by_reason"] == {"backup_directory_required": 1}
    service.update_settings({"batch_skip_standing_refusals": False})
    unskipped = service.invoke(
        "library.duplicates.remove.batches.preview", {"paths": [str(path) for path in loose]}
    )
    assert unskipped["standing_refusal_count"] == 0


# -- Full Auto ----------------------------------------------------------------------------------


class _FullAuto:
    """Records the batches Full Auto would preview and run."""

    def __init__(self) -> None:
        self.previews: list[list[str]] = []
        self.executes: list[list[str]] = []
        self.refuse: set[str] = set()
        self.changed: set[int] = set()

    def preview(self, paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        self.previews.append([str(path) for path in paths])
        return {
            "confirmation_id": f"p{len(self.previews) - 1}",
            "preview_id": f"p{len(self.previews) - 1}",
            "write_refusals": [
                {"path": str(path), "message": "write refused"}
                for path in paths
                if str(path) in self.refuse
            ],
            "write_refused_count": sum(str(path) in self.refuse for path in paths),
            "choices": kwargs.get("artwork_choices"),
        }

    def execute(self, paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        index = len(self.executes)
        self.executes.append([str(path) for path in paths])
        if index in self.changed:
            raise ValueError("Full Auto confirmation does not match the current exact batch.")
        callback = kwargs.get("event_callback")
        progress = kwargs.get("progress")
        items = []
        for position, path in enumerate(paths, start=1):
            refused = str(path) in self.refuse
            if callback is not None:
                callback({"event": "track_completed", "path": str(path), "outcome": "applied"})
            if progress is not None:
                progress(position, len(paths), path)
            items.append(
                {
                    "path": str(path),
                    "outcome": "write_refused" if refused else "applied",
                    "applied": not refused,
                    "processed": True,
                    "requires_attention": refused,
                    "target_path": None if refused else str(path),
                }
            )
        return {
            "items": items,
            "applied_count": sum(bool(item["applied"]) for item in items),
            "attention_count": sum(bool(item["requires_attention"]) for item in items),
            "artwork_retry_paths": [str(paths[0])],
            "operation_id": f"op{index}",
        }


@pytest.fixture
def full_auto(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[AutomationService, Path, _FullAuto]:
    service, music = library
    recorder = _FullAuto()
    monkeypatch.setattr(service, "preview_full_auto", recorder.preview)
    monkeypatch.setattr(service, "execute_full_auto", recorder.execute)
    return service, music, recorder


def test_full_auto_batches_keep_albums_whole_and_take_any_number_of_paths(
    full_auto: tuple[AutomationService, Path, _FullAuto],
) -> None:
    service, music, recorder = full_auto
    albums = [
        [
            _track(
                music / "Main Library" / "Rush" / f"Album {index}" / f"{number:02d} Song.mp3",
                title=f"Song {index}.{number}",
                number=number,
                total=3,
                album=f"Album {index}",
                marker=f"A{index}{number}".encode(),
            )
            for number in range(1, 4)
        ]
        for index in range(4)
    ]
    singles = [
        _track(
            music / "Unfiled" / f"Single {index}.mp3",
            title=f"Single {index}",
            number=None,
            album=f"Single {index}",
            marker=f"S{index}".encode(),
        )
        for index in range(3)
    ]
    _scan(service, music)
    service.update_settings({"full_auto_batch_size": 4})
    paths = [path for album in albums for path in album] + singles

    plan = service.invoke(
        "library.full_auto.batches.preview", {"paths": [str(path) for path in paths]}
    )

    assert plan["track_count"] == 15
    for batch in plan["batches"]:
        assert batch["path_count"] <= 4
        folders = {str(Path(path).parent) for path in batch["paths"]}
        for album in albums:
            members = {str(path) for path in album}
            # An album is in one batch or none of it is.
            assert members <= set(batch["paths"]) or not members & set(batch["paths"])
        assert folders
    assert recorder.previews == [batch["paths"] for batch in plan["batches"]]

    events: list[dict[str, Any]] = []
    positions: list[tuple[int, int]] = []
    result = service.execute_full_auto_batches(
        plan["batches"],
        confirmation_id=plan["confirmation_id"],
        event_callback=events.append,
        progress=lambda done, total, _path: positions.append((done, total)),
    )

    assert result["status"] == "completed"
    assert result["applied_count"] == 15 and result["count"] == 15
    assert len(result["written_paths"]) == 15
    assert result["plex_check"]["operation"] == "plex.check"
    assert len(result["artwork_retry_paths"]) == len(plan["batches"])
    assert len(events) == 15
    assert positions[-1] == (15, 15)


def test_a_full_auto_write_refusal_is_skipped_next_time_and_a_changed_batch_skipped(
    full_auto: tuple[AutomationService, Path, _FullAuto],
) -> None:
    service, music, recorder = full_auto
    album = _album(music / "Main Library" / "Rush" / "Album", numbers=range(1, 4), total=3)
    single = _track(music / "Unfiled" / "Single.mp3", title="Single", number=None, album="Single")
    _scan(service, music)
    service.update_settings({"full_auto_batch_size": 3})
    recorder.refuse = {str(single)}
    paths = [str(path) for path in (*album, single)]

    first = service.invoke("library.full_auto.batches.preview", {"paths": paths})
    assert first["write_refused_count"] == 1 and first["standing_refusal_count"] == 0

    second = service.invoke("library.full_auto.batches.preview", {"paths": paths})
    assert second["standing_refusal_count"] == 1
    assert second["standing_refusals"][0]["item"] == normalize_path(single)
    assert second["track_count"] == 3

    retried = service.invoke(
        "library.full_auto.batches.preview", {"paths": paths, "retry_refused": True}
    )
    assert retried["track_count"] == 4
    recorder.changed = {0}
    result = service.invoke(
        "library.full_auto.batches.execute",
        {"batches": retried["batches"], "confirmation_id": retried["confirmation_id"]},
    )
    assert [batch["status"] for batch in result["batches"]] == ["batch_changed", "completed"]
    assert result["status"] == "partial"


def test_a_failed_full_auto_batch_stops_the_run_unless_the_policy_continues(
    full_auto: tuple[AutomationService, Path, _FullAuto],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music, recorder = full_auto
    tracks = [
        _track(
            music / "Unfiled" / f"Single {index}.mp3",
            title=f"Single {index}",
            number=None,
            album=f"Single {index}",
            marker=f"F{index}".encode(),
        )
        for index in range(3)
    ]
    _scan(service, music)
    service.update_settings({"full_auto_batch_size": 1})
    plan = service.invoke(
        "library.full_auto.batches.preview", {"paths": [str(path) for path in tracks]}
    )
    original = recorder.execute

    def failing(paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        if len(recorder.executes) == 0:
            recorder.executes.append([str(path) for path in paths])
            raise RuntimeError("share went away")
        return original(paths, **kwargs)

    monkeypatch.setattr(service, "execute_full_auto", failing)
    stopped = service.execute_full_auto_batches(
        plan["batches"], confirmation_id=plan["confirmation_id"]
    )
    assert [batch["status"] for batch in stopped["batches"]] == ["failed", "not_run", "not_run"]
    assert stopped["stop_reason"] == "batch_failed"

    recorder.executes.clear()
    service.update_settings({"batch_failure_policy": "continue"})
    plan = service.invoke(
        "library.full_auto.batches.preview", {"paths": [str(path) for path in tracks]}
    )
    went_on = service.execute_full_auto_batches(
        plan["batches"], confirmation_id=plan["confirmation_id"]
    )
    assert [batch["status"] for batch in went_on["batches"]] == [
        "failed",
        "completed",
        "completed",
    ]


# -- the managed-recovery restore ---------------------------------------------------------------


def test_a_library_delete_run_is_restored_in_bulk_and_an_occupied_path_refused(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    tracks = [
        _track(music / "Unfiled" / f"Gone {index}.mp3", title=f"Gone {index}", number=None)
        for index in range(4)
    ]
    _scan(service, music)
    _network(monkeypatch)
    preview = service.preview_library_delete(tracks)
    deleted = service.execute_library_delete(tracks, confirmation_id=preview["confirmation_id"])
    assert deleted["completed_count"] == 4 and len(deleted["run_id"]) == 32
    tracks[0].write_bytes(b"someone else")

    plan = service.invoke("library.recovery.restore.preview", {"run_ids": [deleted["run_id"]]})

    assert plan["restorable_count"] == 3
    assert [item["code"] for item in plan["refused"]] == ["target_occupied"]
    result = service.invoke(
        "library.recovery.restore.execute",
        {"run_ids": [deleted["run_id"]], "confirmation_id": plan["confirmation_id"]},
    )
    assert result["restored_count"] == 3 and result["status"] == "completed"
    assert all(path.is_file() for path in tracks[1:])
    assert tracks[0].read_bytes() == b"someone else"


def test_restoring_one_copy_of_an_album_restores_the_whole_album(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    filed, copies = _rush(music)
    _scan(service, music)
    _network(monkeypatch)
    paths = [*filed, *copies]
    removal = service.preview_duplicate_copies_removal(paths=paths)
    result = service.execute_duplicate_copies_removal(
        paths=paths, confirmation_id=str(removal["confirmation_id"])
    )
    one = result["groups"][0]["removed"][0]["operation_id"]

    whole = service.invoke("library.recovery.restore.preview", {"operation_ids": [one]})
    assert whole["restorable_count"] == 6 and whole["album_companion_count"] == 5
    units = {item["whole_album_unit_id"] for item in whole["restorable"]}
    assert len(units) == 1 and None not in units

    service.update_settings({"recovery_restore_whole_albums": False})
    exact = service.invoke("library.recovery.restore.preview", {"operation_ids": [one]})
    assert exact["restorable_count"] == 1
    assert exact["restorable"][0]["whole_album_unit_id"] is None

    with pytest.raises(ValueError, match="changed since the"):
        service.invoke(
            "library.recovery.restore.execute",
            {"operation_ids": [one], "confirmation_id": whole["confirmation_id"]},
        )


def test_a_bulk_restore_synchronizes_the_restored_files_in_paced_batches(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    tracks = [
        _track(music / "Unfiled" / f"Back {index}.mp3", title=f"Back {index}", number=None)
        for index in range(2)
    ]
    _scan(service, music)
    _network(monkeypatch)
    preview = service.preview_library_delete(tracks)
    deleted = service.execute_library_delete(tracks, confirmation_id=preview["confirmation_id"])
    service.update_settings({"plex_enabled": True})
    calls: list[dict[str, Any]] = []

    class _Check:
        def resync_paths(self, paths: list[str], **kwargs: Any) -> dict[str, Any]:
            calls.append({"paths": list(paths), **kwargs})
            return {"status": "completed"}

    monkeypatch.setattr(service, "_plex_check", lambda: _Check())
    plan = service.invoke("library.recovery.restore.preview", {"run_ids": [deleted["run_id"]]})
    assert plan["synchronize_plex"] is True
    result = service.invoke(
        "library.recovery.restore.execute",
        {"run_ids": [deleted["run_id"]], "confirmation_id": plan["confirmation_id"]},
    )

    assert result["plex_sync"] == {"status": "completed"}
    (call,) = calls
    assert sorted(call["paths"]) == sorted(str(path) for path in tracks)
    assert call["verify"] is False
