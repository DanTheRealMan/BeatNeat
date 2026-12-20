"""0.8.63: the lossless repairs' transaction edges (a write-path review's probes, adapted).

All paths and media are synthetic temporary fixtures.

* Undo, and the rollback of a failed promotion, prove the recovery copy and stage it beside the
  name before the repaired file moves: a missing or corrupt copy changes nothing.
* The move to recovery is bound to the confirmed bytes: a same-size, same-time replacement that
  arrives after the last outer check is refused, never backed up and removed.
* ``STAGED`` names the recovery copy before the original leaves its name, so an interruption
  after that is resumed by Undo.
* The repaired file takes the name never over a file (POSIX rename would replace one); the
  frame trim and its Undo swap only the exact bytes they checked.
* The MP4 container repair refuses more than one audio track, and its verification requires the
  size field to hold exactly the planned size.
"""

import hashlib
import os
import struct
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.test_v0711_truncated_frame_repair import _mp3
from tests.unit.automation.test_v0861_repair_on_apply import (
    _library_service,
    _seeded,
    _truncate_seeded,
)
from tests.unit.automation.test_v0863_audit_false_positives import (
    _aac_m4a,
    _stale_media_size,
    needs_ffmpeg,
)

from beatneat.application import duplicate_recycle, truncated_frame_repair
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.audio.mp4_container_repair import (
    Mp4ContainerRepairError,
    plan_media_size,
    verify_corrected,
    write_corrected,
)
from beatneat.automation import apply_repairs, media_repairs, recovery_transaction
from beatneat.automation import audio_repair_operations as repair_ops


def _box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def _audio_track(offset: int) -> bytes:
    tables = (
        _box(b"stsz", struct.pack(">3I", 0, 4, 1))
        + _box(b"stsc", struct.pack(">5I", 0, 1, 1, 1, 1))
        + _box(b"stco", struct.pack(">3I", 0, 1, offset))
    )
    return _box(
        b"trak",
        _box(
            b"mdia",
            _box(b"hdlr", b"\0" * 8 + b"soun") + _box(b"minf", _box(b"stbl", tables)),
        ),
    )


def _synthetic_mp4(*, second_track: bool = False) -> bytes:
    first = _box(b"ftyp", b"isom" + b"\0" * 4 + b"isom")

    def metadata(offset: int) -> bytes:
        tracks = _audio_track(offset)
        if second_track:
            tracks += _audio_track(offset + 4096)
        return _box(b"moov", tracks)

    mdat_payload = len(first) + len(metadata(0)) + 8
    return first + metadata(mdat_payload) + struct.pack(">I4s", 8192, b"mdat") + b"abcd"


# ---- the MP4 container repair's plan and verification -------------------------------------------


def test_mp4_plan_refuses_when_a_second_audio_track_is_truncated(tmp_path: Path) -> None:
    source = tmp_path / "two-tracks.m4a"
    source.write_bytes(_synthetic_mp4(second_track=True))

    with pytest.raises(Mp4ContainerRepairError) as refused:
        plan_media_size(source)
    assert refused.value.code in {"samples_missing", "samples_not_counted"}
    assert "more than one audio track" in str(refused.value)


def test_mp4_verification_binds_the_exact_confirmed_size_field(tmp_path: Path) -> None:
    source = tmp_path / "source.m4a"
    staged = tmp_path / "staged.m4a"
    source.write_bytes(_synthetic_mp4())
    plan = plan_media_size(source)
    assert plan is not None
    write_corrected(source, staged, plan)
    verify_corrected(source, staged, plan)
    with staged.open("r+b") as stream:
        stream.seek(plan.field_offset)
        stream.write(b"\0" * len(plan.field_bytes))

    with pytest.raises(Mp4ContainerRepairError, match="size"):
        verify_corrected(source, staged, plan)


# ---- the shared transaction, through the MP4 container repair ------------------------------------


def _preview_mp4(service: Any, song: Path) -> str:
    preview = service.invoke("audio.repair_mp4_container.preview", {"paths": [str(song)]})
    assert preview["ready_count"] == 1
    return str(preview["confirmation_id"])


def _execute_mp4(service: Any, song: Path, confirmation: str) -> dict[str, Any]:
    result = service.invoke(
        "audio.repair_mp4_container.execute",
        {"paths": [str(song)], "confirmation_id": confirmation},
    )
    (member,) = result["results"]
    return member


@needs_ffmpeg
@pytest.mark.parametrize("damage", ["corrupt", "missing"])
def test_corrupt_mp4_undo_backup_never_displaces_the_repaired_file(
    tmp_path: Path, damage: str
) -> None:
    source = _aac_m4a(tmp_path / "Music" / "Original.m4a")
    old_bytes = _stale_media_size(source)
    with closing(_library_service(tmp_path)) as service:
        repaired = _execute_mp4(service, source, _preview_mp4(service, source))
        assert repaired["state"] == "REPAIRED"
        repaired_bytes = source.read_bytes()
        assert repaired_bytes != old_bytes
        recovery = Path(repaired["recovery_path"])
        assert recovery.read_bytes() == old_bytes
        if damage == "corrupt":
            recovery.write_bytes(old_bytes[:-1] + bytes([old_bytes[-1] ^ 1]))
        else:
            recovery.unlink()

        undone = service.invoke(
            "audio.lossless_repairs.undo", {"repair_ids": [repaired["repair_id"]]}
        )

        assert undone["undone_count"] == 0
        assert source.read_bytes() == repaired_bytes
        # Nothing staged for the restore is left beside the file.
        assert sorted(path.name for path in source.parent.iterdir()) == [source.name]


def test_a_rollback_never_leaves_a_corrupt_recovery_copy_at_the_name(tmp_path: Path) -> None:
    original = b"synthetic original bytes" * 64
    recovery = tmp_path / "recovery" / "song.m4a"
    recovery.parent.mkdir()
    recovery.write_bytes(original[:-1] + b"!")
    name = tmp_path / "Music" / "song.m4a"
    name.parent.mkdir()

    digest = hashlib.sha256(original).hexdigest()
    swap = recovery_transaction.Swap(name, digest, "the new file's")
    with pytest.raises(OSError, match="does not hold the original's bytes"):
        recovery_transaction.give_back(swap, recovery)

    assert not name.exists()
    assert list(name.parent.iterdir()) == []


@needs_ffmpeg
@pytest.mark.parametrize("step", ["copy_to_backup", "take_off"])
def test_mp4_recovery_refuses_replacement_after_last_outer_sha_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    source = _aac_m4a(tmp_path / "Music" / "Original.m4a")
    original_bytes = _stale_media_size(source)
    replacement = original_bytes[:-1] + bytes([original_bytes[-1] ^ 1])
    original_stat = source.stat()
    real = getattr(media_repairs, step)
    inserted = False

    def replace_before(*args, **kwargs):
        nonlocal inserted
        inserted = True
        source.write_bytes(replacement)
        os.utime(source, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
        return real(*args, **kwargs)

    with closing(_library_service(tmp_path)) as service:
        confirmation = _preview_mp4(service, source)
        monkeypatch.setattr(media_repairs, step, replace_before)
        result = _execute_mp4(service, source, confirmation)

    assert inserted
    assert result["state"] == "FAILED"
    assert source.read_bytes() == replacement
    assert [path.name for path in source.parent.iterdir()] == [source.name]


def test_the_move_to_recovery_refuses_other_bytes_than_the_confirmed(tmp_path: Path) -> None:
    source = tmp_path / "Music" / "song.m4a"
    source.parent.mkdir()
    source.write_bytes(b"bytes that replaced the confirmed ones" * 32)
    found = source.stat()

    with pytest.raises(duplicate_recycle.DuplicateRecycleError, match="confirmed"):
        duplicate_recycle._move_to_managed_recovery(
            source=source,
            recovery_directory=tmp_path / "backups",
            expected_size=found.st_size,
            expected_mtime_ns=found.st_mtime_ns,
            recovery_namespace="audio-repair-recovery",
            expected_sha256=hashlib.sha256(b"the confirmed bytes").hexdigest(),
        )

    assert source.read_bytes() == b"bytes that replaced the confirmed ones" * 32
    assert not any(path.is_file() for path in (tmp_path / "backups").rglob("*"))


class _RenameReplaces:
    """``os`` as POSIX has it: ``rename`` replaces a file at the target name."""

    # Recovery now selects its own publication primitive. Never pair POSIX
    # replacement semantics with the host's Windows-only rename guarantee.
    name = "posix"

    def __getattr__(self, name: str) -> Any:
        return getattr(os, name)

    @staticmethod
    def rename(source: Any, target: Any) -> None:
        os.replace(source, target)


class _NoHardLinks:
    """``os`` on a POSIX file system without hard links (where ``rename`` still works)."""

    name = "posix"

    def __getattr__(self, name: str) -> Any:
        return getattr(os, name)

    @staticmethod
    def link(source: Any, target: Any, *, follow_symlinks: bool = True) -> None:
        raise PermissionError(1, "Operation not permitted", str(target))


@needs_ffmpeg
def test_a_folder_without_hard_links_is_refused_before_the_original_moves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A free name is taken with a hard link on POSIX; where there are none, the repair must stop
    while the original still has its name, never once it is free."""

    source = _aac_m4a(tmp_path / "Music" / "Original.m4a")
    original_bytes = _stale_media_size(source)

    with closing(_library_service(tmp_path)) as service:
        confirmation = _preview_mp4(service, source)
        monkeypatch.setattr(recovery_transaction, "os", _NoHardLinks())
        result = _execute_mp4(service, source, confirmation)

    assert (result["state"], result["code"]) == ("FAILED", "recovery_failed")
    assert "nothing was changed" in result["error"]
    assert source.read_bytes() == original_bytes
    assert sorted(path.name for path in source.parent.iterdir()) == [source.name]
    assert not any(path.is_file() for path in (tmp_path / "backups").rglob("*"))


def _deliver_late_arrival(monkeypatch: pytest.MonkeyPatch, source: Path, late: bytes) -> None:
    original_append = repair_ops.AudioRepairOperations._append

    def append_and_deliver(self, entry, event, run, path, message, details=None):
        original_append(self, entry, event, run, path, message, details)
        # 0.8.64: only after the move's ORIGINAL_RECOVERED (a promotion collision journals a
        # second one, with its reason, while the late file holds the name).
        if event == "ORIGINAL_RECOVERED" and not source.exists():
            source.write_bytes(late)

    monkeypatch.setattr(repair_ops.AudioRepairOperations, "_append", append_and_deliver)


@needs_ffmpeg
@pytest.mark.skipif(os.name == "nt", reason="POSIX rename replaces an occupied target")
def test_mp4_promotion_never_overwrites_a_late_arrival(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _aac_m4a(tmp_path / "Music" / "Original.m4a")
    _stale_media_size(source)
    late = b"synthetic file delivered while the library name was vacant"

    with closing(_library_service(tmp_path)) as service:
        confirmation = _preview_mp4(service, source)
        _deliver_late_arrival(monkeypatch, source, late)
        result = _execute_mp4(service, source, confirmation)

    assert result["state"] != "REPAIRED"
    assert source.read_bytes() == late


@needs_ffmpeg
def test_mp4_promotion_never_relies_on_rename_refusing_an_occupied_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The POSIX case on every platform: ``rename`` in this module replaces, as POSIX's does."""

    source = _aac_m4a(tmp_path / "Music" / "Original.m4a")
    _stale_media_size(source)
    late = b"synthetic file delivered while the library name was vacant"

    with closing(_library_service(tmp_path)) as service:
        confirmation = _preview_mp4(service, source)
        monkeypatch.setattr(recovery_transaction, "os", _RenameReplaces())
        _deliver_late_arrival(monkeypatch, source, late)
        result = _execute_mp4(service, source, confirmation)

    assert (result["state"], result["code"], result["restored"]) == (
        "ORIGINAL_RECOVERED",
        "name_taken",
        False,
    )
    assert source.read_bytes() == late
    assert Path(result["recovery_path"]).is_file()  # the original stays in recovery


@needs_ffmpeg
def test_mp4_same_path_recovery_is_durably_bound_before_vacating(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _aac_m4a(tmp_path / "Music" / "Original.m4a")
    original_bytes = _stale_media_size(source)
    take_off = media_repairs.take_off

    def stop_after_vacating(swap):
        take_off(swap)
        assert not source.exists()
        raise KeyboardInterrupt("synthetic interruption after verified recovery")

    with closing(_library_service(tmp_path)) as service:
        confirmation = _preview_mp4(service, source)
        monkeypatch.setattr(media_repairs, "take_off", stop_after_vacating)
        with pytest.raises(KeyboardInterrupt, match="synthetic interruption"):
            _execute_mp4(service, source, confirmation)
        (copy,) = (path for path in (tmp_path / "backups").rglob("*") if path.is_file())
        assert copy.read_bytes() == original_bytes
        entries = service._audio_repairs().journal()["entries"]
        (interrupted,) = [entry for entry in entries if entry["scope"] == str(source)]
        assert interrupted["state"] == "STAGED"
        undone = service.invoke("audio.lossless_repairs.undo", {"repair_ids": [interrupted["id"]]})

        assert undone["undone_count"] == 1
        assert source.read_bytes() == original_bytes
        # The hidden files the interruption left beside it are gone.
        assert sorted(path.name for path in source.parent.iterdir()) == [source.name]


@needs_ffmpeg
def test_a_move_that_fails_after_vacating_puts_the_original_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _aac_m4a(tmp_path / "Music" / "Original.m4a")
    original_bytes = _stale_media_size(source)
    take_off = media_repairs.take_off

    def fail_after_vacating(swap):
        take_off(swap)
        raise RuntimeError("synthetic failure after the original left its name")

    with closing(_library_service(tmp_path)) as service:
        confirmation = _preview_mp4(service, source)
        monkeypatch.setattr(media_repairs, "take_off", fail_after_vacating)
        result = _execute_mp4(service, source, confirmation)
        (entry,) = service._audio_repairs().journal()["entries"]

    assert (result["state"], result["code"]) == ("FAILED", "promotion_failed")
    assert source.read_bytes() == original_bytes
    assert entry["outcome"]["restored"] is True
    assert Path(entry["outcome"]["recovery_path"]).read_bytes() == original_bytes


@needs_ffmpeg
def test_a_repair_interrupted_before_the_original_moved_is_closed_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _aac_m4a(tmp_path / "Music" / "Original.m4a")
    original_bytes = _stale_media_size(source)

    def stop_before_moving(*args, **kwargs):
        raise KeyboardInterrupt("synthetic interruption before the move")

    with closing(_library_service(tmp_path)) as service:
        confirmation = _preview_mp4(service, source)
        monkeypatch.setattr(media_repairs, "copy_to_backup", stop_before_moving)
        with pytest.raises(KeyboardInterrupt, match="synthetic interruption"):
            _execute_mp4(service, source, confirmation)
        (interrupted,) = service._audio_repairs().journal()["entries"]
        assert interrupted["state"] == "STAGED"

        undone = service.invoke("audio.lossless_repairs.undo", {"repair_ids": [interrupted["id"]]})

        (result,) = undone["results"]
        assert (result["state"], result["resumed"]) == ("FAILED", True)
        assert "The original is at its place" in result["message"]
        assert source.read_bytes() == original_bytes
        assert sorted(path.name for path in source.parent.iterdir()) == [source.name]


# ---- the frame trim's promotion and Undo ---------------------------------------------------------


def test_apply_trim_preserves_a_source_replaced_at_promotion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "frame-promotion-race")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        expected = capture_source_identity(source)
        plan = apply_repairs.plan_paths(service, [source]).popitem()[1]
        replacement = bytearray(original)
        frame = truncated_frame_repair.locate_truncated_final_frame(original)
        assert frame is not None
        replacement[frame.start + 8] ^= 1
        arrival = bytes(replacement)
        # Adapted: the promotion is now the verified swap (the probe hooked the os.replace
        # wrapper the swap took over from).
        promote = truncated_frame_repair._promote_verified
        reached_promotion = False

        def replace_before_promotion(staged, target, *args, **kwargs):
            nonlocal reached_promotion
            if target == source and not reached_promotion:
                reached_promotion = True
                source.write_bytes(arrival)
            return promote(staged, target, *args, **kwargs)

        monkeypatch.setattr(truncated_frame_repair, "_promote_verified", replace_before_promotion)
        with pytest.raises(apply_repairs.RepairRefused):
            apply_repairs.run_repairs(service, plan, expected=expected)
        assert reached_promotion
        assert source.read_bytes() == arrival
        assert not list(source.parent.glob(".*frame-re*"))


def test_trim_undo_never_replaces_a_file_written_after_its_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "song.mp3"
    source.write_bytes(_mp3())
    result = truncated_frame_repair.repair_truncated_final_frame(
        source, backup_root=tmp_path / "backup", operation_id="undo-race"
    )
    assert result.outcome == "repaired"
    assert not list(tmp_path.glob(".*frame-re*"))
    arrival = _mp3(frames=401, partial=0)
    write = truncated_frame_repair._write_verified

    def deliver_after_staging(path: Path, data: bytes, expected_sha: str) -> None:
        write(path, data, expected_sha)
        if "frame-restore" in path.name:
            source.write_bytes(arrival)

    monkeypatch.setattr(truncated_frame_repair, "_write_verified", deliver_after_staging)
    with pytest.raises(truncated_frame_repair.TruncatedFrameRepairError, match="changed"):
        truncated_frame_repair.undo_truncated_frame_repair(
            source,
            backup_path=result.backup_path,
            before_sha256=result.before_sha256 or "",
            after_sha256=result.after_sha256 or "",
            removed_offset=result.removed_offset,
            removed_data=result.removed_data,
        )

    assert source.read_bytes() == arrival
    assert not list(tmp_path.glob(".*frame-re*"))


def test_a_trim_without_hard_links_is_refused_before_the_file_moves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "song.mp3"
    original = _mp3()
    source.write_bytes(original)
    monkeypatch.setattr(truncated_frame_repair, "os", _NoHardLinks())

    with pytest.raises(truncated_frame_repair.TruncatedFrameRepairError, match="nothing was"):
        truncated_frame_repair.repair_truncated_final_frame(
            source, backup_root=tmp_path / "backup", operation_id="no-links"
        )

    assert source.read_bytes() == original
    assert sorted(path.name for path in tmp_path.iterdir()) == ["backup", "song.mp3"]
