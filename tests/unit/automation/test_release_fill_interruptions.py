"""The confirmed scope survives temporary storage failures without reusing an approval."""

from __future__ import annotations

import errno
import os
from contextlib import contextmanager
from pathlib import Path

import pytest
from tests.unit.automation.test_release_fill_batches import apply, preview
from tests.unit.automation.test_release_fill_batches import finished as finished

from beatneat.application.metadata_mutation import MetadataMutationError, MetadataMutationExecutor
from beatneat.automation import release_fill as fill
from beatneat.automation import tag_editor_batches as batches
from beatneat.automation.service import AutomationService


def test_busy_song_during_apply_does_not_stop_the_remaining_songs(finished, monkeypatch):
    service, tracks, _, _ = finished
    plan = preview(service, whole_library=True)
    target = Path(tracks[1]["path"])
    before = target.read_bytes()
    original = MetadataMutationExecutor.apply

    def held(self, **kw):
        if kw["manifest"].source.path == target:
            error = PermissionError(errno.EACCES, "internal busy details", str(target))
            error.winerror = 32
            raise MetadataMutationError("raw details from the writer") from error
        return original(self, **kw)

    monkeypatch.setattr(MetadataMutationExecutor, "apply", held)
    result = apply(service, plan)
    assert result["written"] == 3 and target.read_bytes() == before
    (row,) = result["left_out"]
    assert row["path"] == str(target)
    assert "is open in another program" in row["reason"] and "raw" not in row["reason"]


@pytest.mark.parametrize("folder", ["source", "backup"])
def test_missing_drive_pauses_before_the_next_binding_and_resumes(finished, monkeypatch, folder):
    service, tracks, _, _ = finished
    plan = preview(service, whole_library=True)
    src = Path(tracks[0]["path"]).parent
    directory = src if folder == "source" else src.parent / "recovery"
    away = directory.with_name("away")
    original = fill.write_song
    calls = []

    def interrupt(*args, **kw):
        result = original(*args, **kw)
        calls.append(args[3])
        if len(calls) == 1:
            directory.rename(away)
        return result

    monkeypatch.setattr(fill, "write_song", interrupt)
    try:
        paused = service.invoke(
            batches.TAG_BATCH_APPLY, {"confirmation_id": plan["confirmation_id"]}
        )
        assert paused["status"] == "paused", paused.get("error")
        report = paused["result"]
        assert report["written"] == 1 and report["remaining_count"] == 3
        assert "Continue" in report["message"]
        assert not directory.exists()
    finally:
        if not directory.exists() and away.exists():
            away.rename(directory)
    resumed = service.resume_operation_run(paused["run_id"])
    assert resumed["status"] == "completed" and resumed["result"]["written"] == 4
    assert calls == [0, 1, 2, 3]


def test_full_at_confirmation_leaves_preview_spendable_once(finished, monkeypatch):
    service, _, _, _ = finished
    plan = preview(service, whole_library=True)

    def full(*args, **kwargs):
        raise ValueError("The recovery drive is full.")

    with monkeypatch.context() as patch:
        patch.setattr(AutomationService, "_recovery_capacity", full)
        denied = service.invoke(
            batches.TAG_BATCH_APPLY, {"confirmation_id": plan["confirmation_id"]}
        )
        assert denied["status"] == "refused"
    assert apply(service, plan)["written"] == 4
    with pytest.raises(ValueError):
        batches.TagEditorBatches(service).arguments_for_apply(plan["confirmation_id"])


def test_full_after_authorization_requires_fresh_preview_for_just_the_bound_song(
    finished, monkeypatch
):
    service, tracks, _, _ = finished
    plan = preview(service, whole_library=True)
    blocked = Path(tracks[1]["path"])
    original = MetadataMutationExecutor.apply

    def full(self, **kw):
        if kw["manifest"].source.path == blocked:
            raise OSError(errno.ENOSPC, "space", str(kw["manifest"].backup_path))
        return original(self, **kw)

    with monkeypatch.context() as patch:
        patch.setattr(MetadataMutationExecutor, "apply", full)
        paused = service.invoke(
            batches.TAG_BATCH_APPLY, {"confirmation_id": plan["confirmation_id"]}
        )
        assert paused["status"] == "paused", paused.get("error")
        report = paused["result"]
        assert report["written"] == 1 and report["remaining_count"] == 2
        assert "recovery folder" in report["message"]
    resumed = service.resume_operation_run(paused["run_id"])
    assert resumed["status"] == "completed"
    result = resumed["result"]
    assert result["written"] == 3 and result["left_out_count"] == 1
    (row,) = result["left_out"]
    assert row["path"] == str(blocked)
    assert (
        row["reason"]
        == "Wasn't written because the recovery folder stopped working. Make a new preview for it."
    )
    assert result["report_id"]


@contextmanager
def held_song(target, mode):
    import ctypes
    import stat
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    create.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    if mode == "read_only":
        target.chmod(stat.S_IREAD)
    else:
        share = {"exclusive": 0, "share_read": 1, "share_read_write": 3}[mode]
        handle = create(str(target), 0x80000000, share, None, 3, 0, None)
        assert handle not in (None, ctypes.c_void_p(-1).value), ctypes.get_last_error()
    try:
        yield
    finally:
        if mode == "read_only":
            target.chmod(stat.S_IREAD | stat.S_IWRITE)
        else:
            assert kernel.CloseHandle(handle)


@pytest.mark.skipif(os.name != "nt", reason="Windows file sharing and attributes")
@pytest.mark.parametrize("backup", ["full_file", "database_history"])
@pytest.mark.parametrize("mode", ["exclusive", "share_read", "share_read_write", "read_only"])
def test_windows_refuses_only_the_held_or_read_only_song(finished, mode, backup):
    service, tracks, _, _ = finished
    service.update_settings({"backup_strategy": backup})
    target = Path(tracks[1]["path"])
    before = target.read_bytes()
    plan = preview(service, whole_library=True)
    with held_song(target, mode):
        result = apply(service, plan)
    assert result["written"] == 3 and target.read_bytes() == before
    (row,) = result["left_out"]
    assert row["path"] == str(target)
    reason = {
        "read_only": "is read-only.",
        "exclusive": "is open in another program.",
    }.get(mode, "is open in another program or may not be changed.")
    assert row["reason"] == f"{target.name} {reason}"


def test_new_save_after_binding_does_not_stop_the_next_song(finished, monkeypatch):
    service, tracks, _, _ = finished
    target = Path(tracks[1]["path"])
    before = target.read_bytes()
    plan = preview(service, whole_library=True)
    original = MetadataMutationExecutor.apply

    def saved(self, **kw):
        if kw["manifest"].source.path == target:
            target.write_bytes(before + b"newer edit")
        return original(self, **kw)

    monkeypatch.setattr(MetadataMutationExecutor, "apply", saved)
    result = apply(service, plan)
    assert result["written"] == 3 and target.read_bytes() == before + b"newer edit"
    (row,) = result["left_out"]
    assert row["path"] == str(target)
    assert row["reason"] == f"{target.name} changed before it could be written. Preview it again."


@pytest.mark.parametrize("problem", ["missing", "occupied", "full", "short_write"])
def test_continue_checks_recovery_before_using_another_approval(finished, monkeypatch, problem):
    import shutil
    from dataclasses import replace

    service, tracks, flags, _ = finished
    flags["backup_strategy"] = "database_history"
    plan = preview(service, whole_library=True)
    backup = Path(tracks[0]["path"]).parent.parent / "recovery"
    original = fill.write_song
    attempts = []

    def interrupt(*args, **kwargs):
        if len(attempts) == 1:
            raise fill._Pause(fill._BACKUP_PAUSE)
        attempts.append(args[3])
        return original(*args, **kwargs)

    def no_space(source, destination, length):
        destination.write(source.read(64))
        raise OSError(errno.ENOSPC, "No space")

    capacity = AutomationService._recovery_capacity

    def tiny(self, *args, **kwargs):
        return replace(capacity(self, *args, **kwargs), disk_free_bytes=1)

    with monkeypatch.context() as patch:
        patch.setattr(fill, "write_song", interrupt)
        paused = service.invoke(
            batches.TAG_BATCH_APPLY, {"confirmation_id": plan["confirmation_id"]}
        )
    assert paused["status"] == "paused" and paused["result"]["written"] == 1
    assert attempts == [0]
    if problem in ("missing", "occupied"):
        away = backup.rename(backup.with_name("away"))
        if problem == "occupied":
            backup.write_text("another file")
    with monkeypatch.context() as patch:
        if problem == "short_write":
            patch.setattr(shutil, "copyfileobj", no_space)
        if problem == "full":
            patch.setattr(AutomationService, "_recovery_capacity", tiny)
        for _ in range(2):
            paused = service.resume_operation_run(paused["run_id"])
            assert paused["status"] == "paused", paused.get("error")
            assert "recovery folder" in paused["result"]["message"]
            assert paused["result"]["left_out_count"] == 0
            assert paused["result"]["remaining_count"] == 3
    if problem == "occupied":
        assert backup.read_text() == "another file"
        backup.rename(backup.with_name("occupied"))
    if problem in ("missing", "occupied"):
        away.rename(backup)
    done = service.resume_operation_run(paused["run_id"])
    assert done["status"] == "completed" and done["result"]["written"] == 4
    assert done["result"]["left_out_count"] == 0


def test_spent_approval_without_a_journal_entry_points_to_a_fresh_preview(finished, monkeypatch):
    service, tracks, _, _ = finished
    plan = preview(service, tracks=tracks[:1])
    monkeypatch.setattr(fill, "_already_confirmed", lambda *args: True)
    result = apply(service, plan)
    (row,) = result["left_out"]
    assert "new preview" in row["reason"] and "Activity" not in row["reason"]


@pytest.mark.parametrize("problem", ["missing", "occupied"])
def test_missing_recovery_after_the_first_bound_failure_does_not_spend_the_second(
    finished, monkeypatch, problem
):
    service, tracks, _, _ = finished
    plan = preview(service, whole_library=True)
    backup = Path(tracks[0]["path"]).parent.parent / "recovery"
    backup.mkdir(exist_ok=True)

    def disconnected(self, **kwargs):
        backup.rename(backup.with_name("away"))
        if problem == "occupied":
            backup.write_text("another file")
        raise OSError(errno.ENOSPC, "not available")

    with monkeypatch.context() as patch:
        patch.setattr(MetadataMutationExecutor, "apply", disconnected)
        paused = service.invoke(
            batches.TAG_BATCH_APPLY, {"confirmation_id": plan["confirmation_id"]}
        )
    assert paused["status"] == "paused" and paused["result"]["remaining_count"] == 3
    again = service.resume_operation_run(paused["run_id"])
    assert again["status"] == "paused" and again["result"]["remaining_count"] == 3
    assert again["result"]["left_out"] == paused["result"]["left_out"]
    if problem == "occupied":
        assert backup.read_text() == "another file"
        backup.rename(backup.with_name("occupied"))
    backup.with_name("away").rename(backup)
    done = service.resume_operation_run(again["run_id"])
    assert done["status"] == "completed" and done["result"]["written"] == 3


@pytest.mark.skipif(os.name != "nt", reason="Windows blocking replacement of a shared file")
def test_database_history_counts_original_left_by_failed_exchange(finished):
    service, tracks, flags, _ = finished
    flags.update(backup_strategy="database_history", recovery_max_file_count=1)
    plan = preview(service, whole_library=True)
    path = Path(tracks[0]["path"])
    with path.open("rb"):
        paused = service.invoke(
            batches.TAG_BATCH_APPLY, {"confirmation_id": plan["confirmation_id"]}
        )
    assert Path(plan["items"][0]["backup_path"]).read_bytes() == path.read_bytes()
    assert paused["status"] == "paused" and paused["result"]["remaining_count"] == 3
    assert paused["result"]["written"] == 0
    flags["recovery_max_file_count"] = 10
    done = service.resume_operation_run(paused["run_id"])
    assert done["status"] == "completed" and done["result"]["written"] == 3


def test_a_failed_continue_returns_unused_room_to_the_next_check(finished, monkeypatch):
    from beatneat.application import recovery_reservation

    service, tracks, _, _ = finished
    plan = preview(service, whole_library=True)
    capacity = AutomationService._recovery_capacity
    returned = []

    def reserve(self, root, *, on_reserved=None, **kw):
        result = capacity(self, root, **{**kw, "reserve": False})
        if on_reserved:
            on_reserved(41)
        return result

    def disconnected(*args, **kwargs):
        raise fill._Pause(fill._BACKUP_PAUSE)

    with monkeypatch.context() as patch:
        patch.setattr(fill, "write_song", disconnected)
        paused = service.invoke(
            batches.TAG_BATCH_APPLY, {"confirmation_id": plan["confirmation_id"]}
        )
    assert paused["status"] == "paused"
    monkeypatch.setattr(AutomationService, "_recovery_capacity", reserve)
    monkeypatch.setattr(
        recovery_reservation,
        "release_recovery_reservation",
        lambda folder, order: returned.append((folder, order)),
    )
    again = service.resume_operation_run(paused["run_id"])
    assert again["status"] == "paused" and again["result"]["remaining_count"] == 4
    assert returned == [(Path(tracks[0]["path"]).parent.parent / "recovery", 41)]
