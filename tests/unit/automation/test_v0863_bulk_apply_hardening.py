"""0.8.63: a Bulk Apply's repairs and the write after them (the review of the 0.8.62 preview
rehearsal), through the automation service, on synthetic fixtures.

* Each repair checks the bytes it opens against the confirmed identity (the first step) or the
  previous repair's verified result, before any backup or staged copy.
* After the repairs the confirmed members are built again without the preview's filtering; a
  change names the member; each repaired member's write is rehearsed once; the message keeps
  the member, the writer's reason and what happened to the repairs.
"""

from __future__ import annotations

import os
from collections import Counter
from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.audio import duration_header_fixtures as fx
from tests.unit.automation.test_v0861_repair_on_apply import (
    HEADER,
    _candidate,
    _library_service,
    _mixed_batch,
    _rewrite,
    _seeded,
    _store_audit,
    _truncate_seeded,
)

from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.truncated_frame_repair import locate_truncated_final_frame
from beatneat.application.write_readiness import WriteRefusal
from beatneat.automation import apply_repairs
from beatneat.automation import service as service_module


def _different_frame_bytes(data: bytes) -> bytes:
    # Synthetic fixture only. Keep the frame headers, file size and partial frame intact.
    changed = bytearray(data)
    offset = changed.index(bytes.fromhex("fffb90")) + 32
    changed[offset] ^= 1
    return bytes(changed)


def test_frame_trim_rejects_bytes_replaced_after_the_initial_identity_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "trim-exact-commit")
    path = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        replacement = _different_frame_bytes(original)
        assert locate_truncated_final_frame(replacement) == locate_truncated_final_frame(original)
        observed = path.stat()
        (plan,) = apply_repairs.plan_paths(service, [path]).values()
        assert [step.kind for step in plan.steps] == ["final_frames"]
        expected = capture_source_identity(path)
        original_trim = service_module.repair_truncated_final_frame
        reached: list[Path] = []
        completed: list[str] = []

        def replace_at_trim(source: Path, **kwargs):
            assert source == path
            reached.append(source)
            source.write_bytes(replacement)
            os.utime(source, ns=(observed.st_atime_ns, observed.st_mtime_ns))
            result = original_trim(source, **kwargs)
            completed.append(result.outcome)
            return result

        monkeypatch.setattr(service_module, "repair_truncated_final_frame", replace_at_trim)
        with pytest.raises(apply_repairs.RepairRefused, match=r"(?i)changed"):
            apply_repairs.run_repairs(service, plan, expected=expected)

        assert reached == [path]
        assert completed == []
        assert path.read_bytes() == replacement
        assert not any(item.is_file() for item in seeded.backup_directory.rglob("*"))


@pytest.mark.skipif(not fx.has_ffmpeg(), reason="ffmpeg is not installed")
def test_a_lossless_repair_rejects_bytes_replaced_after_the_initial_identity_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation import audio_repair_operations

    song = fx.zero_frames_mp3(tmp_path / "Music" / "Synthetic Artist - Header.mp3")
    service = _library_service(tmp_path)
    with closing(service):
        _candidate(service, song, "Header Title")
        _store_audit(service, song, HEADER)
        (plan,) = apply_repairs.plan_paths(service, [song]).values()
        assert [step.kind for step in plan.steps] == ["duration_header"]
        expected = capture_source_identity(song)
        observed = song.stat()
        original = song.read_bytes()
        replacement = _different_frame_bytes(original)
        build_item = audio_repair_operations.AudioRepairOperations._duration_item

        def replace_before_reading(self, path, **kwargs):  # type: ignore[no-untyped-def]
            path.write_bytes(replacement)
            os.utime(path, ns=(observed.st_atime_ns, observed.st_mtime_ns))
            return build_item(self, path, **kwargs)

        monkeypatch.setattr(
            audio_repair_operations.AudioRepairOperations, "_duration_item", replace_before_reading
        )
        with pytest.raises(apply_repairs.RepairRefused, match=r"(?i)changed"):
            apply_repairs.run_repairs(service, plan, expected=expected)

        # The replacement is left exactly as it is: no header rewrite on its own new hash.
        assert song.read_bytes() == replacement


def test_repair_rebuild_names_the_healthy_member_whose_exact_plan_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service, selections, originals = _mixed_batch(tmp_path, "rebuild-member")
    healthy = Path(selections[1]["path"])
    replacement = _different_frame_bytes(originals[str(healthy)])
    with closing(service):
        preview = service.preview_bulk_review_apply(selections)
        assert preview["repair_count"] == 1
        original_batch = service_module.run_repair_batch

        def replace_after_repair(*args, **kwargs):
            batch = original_batch(*args, **kwargs)
            assert len(batch.all_done()) == 1
            _rewrite(service, healthy, replacement)
            return batch

        monkeypatch.setattr(service_module, "run_repair_batch", replace_after_repair)
        with pytest.raises(ValueError) as stopped:
            service.execute_bulk_review_apply(
                selections, confirmation_id=str(preview["confirmation_id"])
            )

        assert seeded.source_path.read_bytes() == originals[str(seeded.source_path)]
        assert healthy.read_bytes() == replacement
        assert healthy.name in str(stopped.value)
        assert str(healthy) not in str(stopped.value)


def test_rebuild_checks_each_repaired_file_once_and_reuses_unchanged_rehearsal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service, selections, _originals = _mixed_batch(tmp_path, "rehearsal-count")
    healthy = Path(selections[1]["path"])
    calls: Counter[Path] = Counter()
    original_check = service_module.apply_write_refusal

    def count(path, values, **kwargs):
        calls[path] += 1
        return original_check(path, values, **kwargs)

    monkeypatch.setattr(service_module, "apply_write_refusal", count)
    with closing(service):
        preview = service.preview_bulk_review_apply(selections)
        result = service.execute_bulk_review_apply(
            selections, confirmation_id=str(preview["confirmation_id"])
        )

    assert len(result["repairs"]) == 1
    # Preview and execute's exact plan rebuild each check the healthy path once. After repair,
    # check repaired bytes once and keep the unchanged path's identical intent and identity.
    assert calls == {healthy: 2, seeded.source_path: 1}


def test_post_repair_tag_refusal_reports_if_a_repair_could_not_be_put_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service, selections, originals = _mixed_batch(tmp_path, "repair-undo-refused")
    path = seeded.source_path
    healthy = Path(selections[1]["path"])
    original_check = service_module.apply_write_refusal
    reason = "Synthetic repair Undo could not finish."

    def refuse_only_repaired(source, values, **kwargs):
        if source == path and locate_truncated_final_frame(source.read_bytes()) is None:
            return WriteRefusal(reason="not_writable_staging", message="Synthetic tag refusal.")
        return original_check(source, values, **kwargs)

    def refuse_undo(_service, done, **_kwargs):
        assert [repair.path for repair in done] == [path]
        return (f"{path.name}: {reason}",)

    monkeypatch.setattr(service_module, "apply_write_refusal", refuse_only_repaired)
    monkeypatch.setattr(service_module, "undo_repairs", refuse_undo)
    with closing(service):
        preview = service.preview_bulk_review_apply(selections)
        with pytest.raises((ValueError, apply_repairs.WriteRefusedError)) as stopped:
            service.execute_bulk_review_apply(
                selections, confirmation_id=str(preview["confirmation_id"])
            )

        assert path.read_bytes() == originals[str(path)][:-150]
        assert healthy.read_bytes() == originals[str(healthy)]
        message = str(stopped.value)
        assert path.name in message
        assert "Synthetic tag refusal." in message
        assert reason in message
        assert "Every repair was put back" not in message
