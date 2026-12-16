"""Synthetic follow-up probes for the 0.8.63 delta review (T1006).

Finding 2's probe (the convert-first recovery ceiling) belongs to the recovery-count work and is
not here. Adapted: the reinstate probe calls the shared ``recovery_transaction.reinstate`` (the
helper ``audio_repair_operations._reinstate`` became).
"""

from __future__ import annotations

import hashlib
import struct
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0861_repair_on_apply import _candidate, _library_service
from tests.unit.automation.test_v0863_audit_false_positives import _aac_m4a
from tests.unit.automation.test_v0863_layer2_convert_first import (
    CONVERT_FIRST,
    _execute,
    _layer,
    _song,
    needs_lame,
)
from tests.unit.automation.test_v0863_repair_transactions import (
    _box,
    _execute_mp4,
    _preview_mp4,
    _stale_media_size,
    needs_ffmpeg,
)

from beatneat.application import duplicate_recycle
from beatneat.audio.mp4_container_repair import Mp4ContainerRepairError, plan_media_size
from beatneat.automation import audio_repair_operations as repair_ops
from beatneat.automation import recovery_transaction


@needs_lame
def test_undo_together_keeps_playable_mp3_if_the_mp2_recovery_copy_is_wrong(
    tmp_path: Path,
) -> None:
    source = _song(tmp_path)
    with closing(_library_service(tmp_path, **CONVERT_FIRST)) as service:
        candidate = _candidate(service, source, "Synthetic Ballad (approved)")
        applied = _execute(service, source, candidate)
        journal = service.invoke("library.mp2_in_mp3.journal", {})
        (conversion,) = journal["entries"]
        recovery = Path(conversion["outcome"]["recovery_path"])
        recovery.write_bytes(b"synthetic invalid recovery copy")
        result = service.invoke(
            "review.undo", {"operation_id": applied["operation_id"], "with_repairs": True}
        )
        assert result["repairs_undo_problems"]
        assert _layer(source) == (3, 320)


def test_reinstate_names_verified_rollback_if_the_recovery_move_reports_late_arrival(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "song.m4a"
    recovery = tmp_path / "original.m4a"
    source.write_bytes(b"repaired bytes")
    recovery.write_bytes(b"original bytes")
    backup = tmp_path / "backups"
    displaced = repair_ops.capture_source_identity(source)
    retire = duplicate_recycle._remove_verified_source

    def retire_then_arrival(*args: Any, **kwargs: Any) -> None:
        retire(*args, **kwargs)
        assert not source.exists()
        source.write_bytes(b"late arrival")

    monkeypatch.setattr(duplicate_recycle, "_remove_verified_source", retire_then_arrival)
    with pytest.raises((OSError, duplicate_recycle.DuplicateRecycleError)) as problem:
        recovery_transaction.reinstate(
            source,
            recovery,
            hashlib.sha256(recovery.read_bytes()).hexdigest(),
            backup=backup,
            namespace=repair_ops.RECOVERY_NAMESPACE,
            displaced=displaced,
        )
    assert source.read_bytes() == b"late arrival"
    (parked,) = backup.rglob(source.name)
    assert parked.read_bytes() == b"repaired bytes"
    assert str(parked) in str(problem.value)


@needs_ffmpeg
def test_late_arrival_does_not_end_the_original_recovery_before_undo_can_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _aac_m4a(tmp_path / "Music" / "Song.m4a")
    _stale_media_size(source)
    original = source.read_bytes()
    retire = duplicate_recycle._remove_verified_source

    def retire_then_arrival(*args: Any, **kwargs: Any) -> None:
        retire(*args, **kwargs)
        assert not source.exists()
        source.write_bytes(b"late arrival")

    with closing(_library_service(tmp_path)) as service:
        confirmation = _preview_mp4(service, source)
        with monkeypatch.context() as patch:
            patch.setattr(duplicate_recycle, "_remove_verified_source", retire_then_arrival)
            refused = _execute_mp4(service, source, confirmation)
        assert refused["state"] != "REPAIRED"
        assert source.read_bytes() == b"late arrival"
        source.rename(source.with_name("arrival.m4a"))
        undone = service.undo_lossless_repairs(repair_ids=[refused["repair_id"]])
        assert undone["undone_count"] == 1
        assert source.read_bytes() == original


def test_mp4_plan_refuses_conflicting_chunk_offset_tables(tmp_path: Path) -> None:
    def movie(offset: int) -> bytes:
        tables = (
            _box(b"stsz", struct.pack(">3I", 0, 4, 1))
            + _box(b"stsc", struct.pack(">5I", 0, 1, 1, 1, 1))
            + _box(b"stco", struct.pack(">3I", 0, 1, offset + 4096))
            + _box(b"stco", struct.pack(">3I", 0, 1, offset))
        )
        media = _box(b"hdlr", b"\0" * 8 + b"soun") + _box(b"minf", _box(b"stbl", tables))
        return _box(b"moov", _box(b"trak", _box(b"mdia", media)))

    first = _box(b"ftyp", b"isom" + b"\0" * 4 + b"isom")
    offsets = movie(len(first) + len(movie(0)) + 8)
    source = tmp_path / "ambiguous.m4a"
    source.write_bytes(first + offsets + struct.pack(">I4s", 8192, b"mdat") + b"abcd")
    with pytest.raises(Mp4ContainerRepairError):
        plan_media_size(source)


# ---- added: the promotion-collision path of finding 3 ------------------------------------------


@needs_ffmpeg
def test_promotion_collision_leaves_the_original_recovery_open_for_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.automation.test_v0863_repair_transactions import (
        _deliver_late_arrival,
        _RenameReplaces,
    )

    source = _aac_m4a(tmp_path / "Music" / "Song.m4a")
    original = _stale_media_size(source)
    late = b"synthetic file delivered while the library name was vacant"
    with closing(_library_service(tmp_path)) as service:
        confirmation = _preview_mp4(service, source)
        with monkeypatch.context() as patch:
            patch.setattr(repair_ops, "os", _RenameReplaces())
            _deliver_late_arrival(patch, source, late)
            refused = _execute_mp4(service, source, confirmation)
        assert refused["state"] != "REPAIRED"
        assert source.read_bytes() == late
        source.rename(source.with_name("arrival.m4a"))
        undone = service.undo_lossless_repairs(repair_ids=[refused["repair_id"]])
        assert undone["undone_count"] == 1
        assert source.read_bytes() == original


@needs_lame
def test_mp2_promotion_collision_leaves_the_original_recovery_open_for_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.automation.test_v0797b_mp2_in_mp3 import _generated_mp2
    from tests.unit.automation.test_v0797b_mp2_in_mp3 import _service as _mp2_service
    from tests.unit.automation.test_v0863_sibling_repair_transactions import (
        _after_event,
        _convert,
        _mp2_undo,
    )

    from beatneat.automation import mp2_in_mp3_operations as mp2_ops

    song = _generated_mp2(tmp_path / "Music" / "Synthetic Layer II.mp3")
    original = song.read_bytes()
    late = b"synthetic file delivered while the library name was vacant"
    service = _mp2_service(tmp_path, [song])
    try:
        with monkeypatch.context() as patch:
            _after_event(
                patch,
                mp2_ops.Mp2InMp3Operations,
                "ORIGINAL_RECOVERED",
                lambda: song.write_bytes(late),
            )
            outcome = _convert(service, song)
        assert outcome["state"] != "CONVERTED"
        assert song.read_bytes() == late
        song.rename(song.with_name("arrival.mp3"))
        result = _mp2_undo(service, outcome["conversion_id"])
    finally:
        service.close()

    assert result["state"] == "UNDONE", result
    assert song.read_bytes() == original
