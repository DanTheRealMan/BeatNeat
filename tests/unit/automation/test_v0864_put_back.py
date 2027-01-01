"""0.8.64: a refused repair-on-apply puts back every repair it made and says what is on disk.

Found during 0.8.64's work on outdated audit findings, and present in 0.8.62 and 0.8.63: when
the integrity audit raised straight after the final-frame trim, Apply said "Every repair of the
file was put back" while the trimmed bytes stayed. The trim had committed and recorded its
receipt, but it was not yet in the list the refusal puts back. Now:

* a repair that a step recorded before it stopped is put back too: the trim's receipt, or the
  journal entry of a lossless repair or a conversion. This holds in single and bulk plans;
* the words are read from the file after the put-back, never assumed. "Every repair of the file
  was put back" only when the original bytes are at the name; otherwise they say what is there;
* a recorded conversion that is put back keeps the room of the copy it parked in recovery;
* a write that stopped, and whose repair could not go back, never says "Nothing was written";
* Undo works from the true state. A trim whose file already has the original bytes is marked
  undone. A trim's receipt is marked as soon as the bytes are back, and a lossless repair or
  conversion that is back is Undone even when its registration fails after that.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.unit.audio import duration_header_fixtures as fx
from tests.unit.automation.repair_bench import Stopped
from tests.unit.automation.test_review_album_mode import album
from tests.unit.automation.test_v0861_repair_on_apply import (
    _FRAME,
    _PARTIAL,
    FLAC_STRUCTURE,
    HEADER,
    TRUNCATED,
    _candidate,
    _library_service,
    _mixed_batch,
    _rewrite,
    _second_track,
    _seeded,
    _store_audit,
    _truncate_seeded,
    _truncated,
)
from tests.unit.automation.test_v0863_audit_false_positives import (
    _aac_m4a,
    _audited,
    _layer_ii_under_mp3,
    _stale_media_size,
)
from tests.unit.automation.test_v0863_audit_false_positives import (
    _store_audit as _store_versioned_audit,
)
from tests.unit.automation.test_v0863_layer2_convert_first import CONVERT_FIRST, _layer
from tests.unit.automation.test_v0863_t1006_convert_first_capacity import (
    _kept,
    _reserved_since,
    _settings,
)

import beatneat.application.recovery_capacity as capacity
from beatneat.application import audio_integrity
from beatneat.application.audio_integrity import AUDIT_VERSION
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    capture_source_identity,
)
from beatneat.application.recovery_reservation import ApplyReservation
from beatneat.application.write_readiness import WriteRefusedError
from beatneat.audio.media import inspect_media
from beatneat.automation import apply_repairs
from beatneat.automation.audio_repair_operations import AudioRepairOperations
from beatneat.automation.mp2_in_mp3_operations import Mp2InMp3Operations
from beatneat.automation.service import AutomationService
from beatneat.db.audio_repair_repository import AudioRepairRepository
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.review_repository import IdentificationReviewRepository

__all__ = ["album"]  # the Album mode fixture, used below

needs_lame = pytest.mark.skipif(not fx.has_lame(), reason="ffmpeg with libmp3lame is not installed")
needs_ffmpeg = pytest.mark.skipif(not fx.has_ffmpeg(), reason="ffmpeg is not installed")

PUT_BACK = "Every repair of the file was put back."
NOT_CHANGED = "The file was not changed."
_OPEN_STATES = frozenset({"STAGED", "ORIGINAL_RECOVERED", "REPAIRED", "CONVERTED", "UNDO_FAILED"})
_NEEDS = {
    "duration_header": needs_lame,
    "mp2_conversion": needs_lame,
    "flac_rebuild": needs_ffmpeg,
    "mp4_container": needs_ffmpeg,
}


def _kinds(*kinds: str) -> list[Any]:
    return [pytest.param(kind, marks=[_NEEDS[kind]] if kind in _NEEDS else []) for kind in kinds]


# ---- fixtures ------------------------------------------------------------------------------------


def _damaged(tmp_path: Path, kind: str, count: int = 1) -> tuple[AutomationService, list[Path]]:
    """``count`` files that need the ``kind`` repair, scanned, with today's audit stored."""

    music = tmp_path / "Music"
    paths: list[Path] = []
    for number in range(1, count + 1):
        stem = f"Synthetic Artist - Damaged {number}"
        if kind == "final_frames":
            path = fx.write(
                music / f"{stem}.mp3", fx.tag_bytes() + _FRAME * 400 + _FRAME[:_PARTIAL]
            )
        elif kind == "duration_header":
            path = fx.zero_frames_mp3(music / f"{stem}.mp3")
        elif kind == "flac_rebuild":
            path = fx.stray_padding_flac(music / f"{stem}.flac")
        elif kind == "mp4_container":
            path = _aac_m4a(music / f"{stem}.m4a")
            _stale_media_size(path)
        else:
            path = _layer_ii_under_mp3(music / f"{stem}.mp3")
        paths.append(path)
    service = _library_service(tmp_path, **(CONVERT_FIRST if kind == "mp2_conversion" else {}))
    findings = {
        "final_frames": TRUNCATED,
        "duration_header": HEADER,
        "flac_rebuild": FLAC_STRUCTURE,
    }
    for path in paths:
        if kind == "mp4_container":
            state, found = _audited(service, path)
            _store_versioned_audit(service, path, found, version=AUDIT_VERSION, state=state)
        elif kind in findings:
            _store_audit(service, path, findings[kind])
    return service, paths


def _open(service: AutomationService, path: Path) -> list[str]:
    """The repairs of ``path`` Activity still offers to undo: trims not undone, journal entries
    of lossless repairs and conversions still open."""

    with service.session_factory() as session:
        found = [
            receipt.operation_id
            for receipt in AudioRepairRepository(session).list_for_path(path)
            if receipt.undone_at is None
        ]
    for operations in (service._audio_repairs(), service._mp2_in_mp3()):
        found += [
            entry.entry_id
            for entry in operations._journal().list_recent(limit=500)
            if normalize_path(Path(entry.scope)) == normalize_path(path)
            and entry.state in _OPEN_STATES
        ]
    return found


def _audit_raises_for(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    """Every integrity audit of ``path`` raises from here on (the others run)."""

    real = audio_integrity.inspect_audio_integrity
    key = normalize_path(path)

    def inspect(record: Any, *args: Any, **kwargs: Any) -> Any:
        if normalize_path(Path(record.path)) == key:
            raise RuntimeError("synthetic audit failure")
        return real(record, *args, **kwargs)

    monkeypatch.setattr(audio_integrity, "inspect_audio_integrity", inspect)


def _journal_fails(
    monkeypatch: pytest.MonkeyPatch, kind: str, event: str, path: Path, *, once: bool = False
) -> None:
    """The ``event`` journal write of ``path``'s repair (or conversion) raises; ``once``: only
    the first time."""

    owner: Any = Mp2InMp3Operations if kind == "mp2_conversion" else AudioRepairOperations
    real = owner._append
    failed: list[str] = []

    def append(self: Any, entry: str, name: str, run: str, scope: str, *rest: Any) -> None:
        if name == event and scope == str(path) and not (once and failed):
            failed.append(entry)
            raise RuntimeError("synthetic journal failure")
        real(self, entry, name, run, scope, *rest)

    monkeypatch.setattr(owner, "_append", append)


def _refused(
    service: AutomationService, paths: list[Path], *, bulk: bool, fail: Callable[[], None]
) -> str:
    """Plan the repairs of ``paths``, make the first file's fail (``fail``), run them as one
    file's plan or as a batch, and return the first file's refusal."""

    plans = apply_repairs.plan_paths(service, paths)
    assert len(plans) == len(paths) and all(plan.steps for plan in plans.values())
    expected = {key: capture_source_identity(plan.path) for key, plan in plans.items()}
    key = normalize_path(paths[0])
    fail()
    if bulk:
        batch = apply_repairs.run_batch(service, list(plans.values()), expected=expected)
        assert set(batch.skipped) == {key}
        (other,) = set(plans) - {key}
        assert batch.done[other]  # the other file is repaired, with its Undo
        return batch.skipped[key]
    with pytest.raises(apply_repairs.RepairRefused) as refused:
        apply_repairs.run_repairs(service, plans[key], expected=expected[key])
    return refused.value.message


# ---- whatever raises after a step's commit, the step's repair goes back --------------------------


@pytest.mark.parametrize("bulk", [False, True], ids=["single", "bulk"])
@pytest.mark.parametrize(
    "kind",
    _kinds("final_frames", "duration_header", "flac_rebuild", "mp4_container", "mp2_conversion"),
)
def test_an_audit_that_raises_straight_after_the_repair_puts_it_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, bulk: bool
) -> None:
    service, paths = _damaged(tmp_path, kind, 2 if bulk else 1)
    with closing(service):
        originals = [path.read_bytes() for path in paths]
        message = _refused(
            service, paths, bulk=bulk, fail=lambda: _audit_raises_for(monkeypatch, paths[0])
        )
        # The audit's error, or the verdict it left (a lossless repair's own audit gives up
        # quietly): either way the file is refused and put back.
        assert message.endswith(PUT_BACK)
        assert paths[0].read_bytes() == originals[0]
        assert _open(service, paths[0]) == []  # Activity offers no Undo of a repair put back
        if bulk:
            assert paths[1].read_bytes() != originals[1]
            assert len(_open(service, paths[1])) == 1


@pytest.mark.parametrize("bulk", [False, True], ids=["single", "bulk"])
@pytest.mark.parametrize(
    ("kind", "event"),
    [
        pytest.param("duration_header", "REPAIRED", marks=needs_lame, id="header-done"),
        pytest.param("duration_header", "ORIGINAL_RECOVERED", marks=needs_lame, id="header-moved"),
        pytest.param("flac_rebuild", "REPAIRED", marks=needs_ffmpeg, id="flac-done"),
        pytest.param("mp4_container", "REPAIRED", marks=needs_ffmpeg, id="mp4-done"),
        pytest.param("mp2_conversion", "CONVERTED", marks=needs_lame, id="mp2-done"),
    ],
)
def test_a_repair_recorded_before_its_step_stopped_is_put_back(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    event: str,
    bulk: bool,
) -> None:
    service, paths = _damaged(tmp_path, kind, 2 if bulk else 1)
    with closing(service):
        originals = [path.read_bytes() for path in paths]
        message = _refused(
            service,
            paths,
            bulk=bulk,
            fail=lambda: _journal_fails(monkeypatch, kind, event, paths[0], once=True),
        )
        if event == "ORIGINAL_RECOVERED":
            # 0.9.1: the step puts the original back itself when its move cannot be recorded.
            assert "The original is back at its place." in message
            assert message.endswith(NOT_CHANGED)
        else:
            assert "is done, but that could not be recorded" in message
            assert message.endswith(PUT_BACK)
        assert paths[0].read_bytes() == originals[0]
        assert _open(service, paths[0]) == []
        if bulk:
            assert paths[1].read_bytes() != originals[1]


def test_a_trim_whose_receipt_cannot_be_recorded_is_put_back_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, (path,) = _damaged(tmp_path, "final_frames")
    with closing(service):
        original = path.read_bytes()

        def fail() -> None:
            def add(_self: Any, **_kwargs: Any) -> None:
                raise RuntimeError("synthetic database failure")

            monkeypatch.setattr(AudioRepairRepository, "add", add)

        message = _refused(service, [path], bulk=False, fail=fail)
        # Without its receipt the trim would have no Undo: it went back at once.
        assert path.read_bytes() == original
        assert message.endswith("The file was not changed.")
        assert _open(service, path) == []
        backups = Path(service._settings().backup_directory or "")
        assert [item for item in backups.rglob("*") if item.is_file()] == []


# ---- the words say what is at the file's name ---------------------------------------------------


def test_a_put_back_that_fails_says_the_repaired_file_is_still_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, (path,) = _damaged(tmp_path, "final_frames")
    with closing(service):
        original = path.read_bytes()

        def fail() -> None:
            monkeypatch.setattr(
                apply_repairs, "recheck", lambda _service, _path: "Unexpected bytes follow."
            )

            def undo(_operation_id: str) -> dict[str, Any]:
                raise ValueError("the backup folder is offline")

            monkeypatch.setattr(service, "undo_truncated_frame_repair", undo)

        message = _refused(service, [path], bulk=False, fail=fail)
        assert path.read_bytes() != original
        assert PUT_BACK not in message and "not changed" not in message
        assert "The file at its name is still the repaired one." in message
        assert "the backup folder is offline" in message
        assert message.endswith("Undo it from Activity.")
        assert len(_open(service, path)) == 1  # Activity still offers the trim's Undo


@needs_lame
def test_a_refusal_that_left_another_file_at_the_name_never_says_nothing_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation import recovery_transaction

    service, (path,) = _damaged(tmp_path, "duration_header")
    with closing(service):

        def fail() -> None:
            # Another program takes the name while the original is in recovery: the repair
            # keeps the original there, its entry open for Undo.
            def publish(_staged: Path, target: Path, *_more: Any) -> None:
                target.write_bytes(b"another program's file")
                raise FileExistsError("the name was taken")

            monkeypatch.setattr(recovery_transaction, "_publish_without_replace", publish)

        message = _refused(service, [path], bulk=False, fail=fail)
        assert "The original is in the backup folder" in message
        assert "The file was not changed" not in message
        assert "neither the original nor a repaired copy" in message
        assert message.endswith("Undo it from Activity.")
        assert len(_open(service, path)) == 1


# ---- single and Bulk Apply through the service ---------------------------------------------------


def test_single_apply_puts_the_trim_back_when_the_audit_after_it_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "audit-raises")
    with closing(service):
        original = _truncate_seeded(service, seeded)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        _audit_raises_for(monkeypatch, seeded.source_path)
        with pytest.raises(WriteRefusedError) as refused:
            service.execute_review_apply(
                seeded.source_path,
                seeded.candidate_id,
                confirmation_id=str(preview["confirmation_id"]),
            )
        assert refused.value.refusal.message.endswith(PUT_BACK)
        assert seeded.source_path.read_bytes() == original
        assert _open(service, seeded.source_path) == []


def test_bulk_apply_leaves_out_a_file_whose_trim_went_back_after_the_audit_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service, selections, originals = _mixed_batch(tmp_path, "bulk-audit-raises")
    with closing(service):
        third, third_candidate = _second_track(service, seeded, "Third.mp3", "Third Title")
        selections.append({"path": str(third), "candidate_id": third_candidate})
        preview = service.preview_bulk_review_apply(selections)
        _audit_raises_for(monkeypatch, seeded.source_path)
        result = service.execute_bulk_review_apply(
            selections, confirmation_id=str(preview["confirmation_id"])
        )
        refused = {Path(item["path"]).name: item for item in result["refused"]}
        assert refused["Synthetic Source.mp3"]["message"].endswith(PUT_BACK)
        assert seeded.source_path.read_bytes() == originals[str(seeded.source_path)]
        assert _open(service, seeded.source_path) == []
        assert inspect_media(third).metadata.title == "Third Title"


@needs_lame
def test_a_recorded_conversion_put_back_keeps_the_room_of_the_copy_it_parked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _layer_ii_under_mp3(tmp_path / "Music" / "Synthetic Duo - Synthetic Ballad.mp3")
    original = song.read_bytes()
    capacity.clear_recovery_usage_cache()
    try:
        with closing(_library_service(tmp_path, **_settings(10**12))) as service:
            candidate = _candidate(service, song, "Synthetic Ballad (approved)")
            preview = service.preview_review_apply(song, candidate)
            with capacity._USAGE_CACHE_LOCK:
                before = capacity._RESERVATION_ORDER[0]
            _journal_fails(monkeypatch, "mp2_conversion", "CONVERTED", song, once=True)
            with pytest.raises(WriteRefusedError) as refused:
                service.execute_review_apply(
                    song,
                    candidate,
                    confirmation_id=str(preview["confirmation_id"]),
                    source_removal_confirmation_id=preview["source_removal_confirmation_id"],
                )
            assert refused.value.refusal.message.endswith(PUT_BACK)
            assert song.read_bytes() == original and _layer(song) == (2, 160)
            assert _open(service, song) == []
            files, reserved = _reserved_since(service, before)
            # The original's room and the room of the converted copy the put-back parked in
            # recovery both stay counted: the folder holds no more than is counted.
            assert files == 2
            assert reserved >= _kept(service) > 0
    finally:
        capacity.clear_recovery_usage_cache()


def test_a_write_that_stopped_and_whose_repair_stayed_never_says_nothing_was_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import beatneat.automation.service as automation_module

    seeded, service = _seeded(tmp_path, "write-and-undo-fail")
    with closing(service):
        original = _truncate_seeded(service, seeded)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)

        class Failing:
            def __init__(self, **_kwargs: Any) -> None:
                pass

            def apply(self, **_kwargs: Any) -> Any:
                raise MetadataMutationError("the staged copy failed its check")

        def undo(_operation_id: str) -> dict[str, Any]:
            raise ValueError("the backup folder is offline")

        monkeypatch.setattr(automation_module, "MetadataMutationExecutor", Failing)
        monkeypatch.setattr(service, "undo_truncated_frame_repair", undo)
        with pytest.raises(MetadataMutationError) as stopped:
            service.execute_review_apply(
                seeded.source_path,
                seeded.candidate_id,
                confirmation_id=str(preview["confirmation_id"]),
            )
        message = str(stopped.value)
        assert not message.startswith("Nothing was written")
        assert "staged copy failed its check" in message
        assert "Putting a repair back failed" in message and "backup folder is offline" in message
        assert message.endswith("Undo it from Activity.")
        # The trim stayed, and Activity offers its Undo.
        assert seeded.source_path.read_bytes() != original
        assert len(_open(service, seeded.source_path)) == 1


def test_album_apply_never_claims_every_repair_went_back_when_one_did_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import beatneat.automation.service as automation_module

    seeded, service = _seeded(tmp_path, "album-claim")
    with closing(service):
        other = seeded.source_path.with_name("Other.mp3")
        kept = apply_repairs.DoneRepair(
            path=seeded.source_path,
            kind="final_frames",
            operation_id="0" * 32,
            text="Repair: trim 1 truncated final frame",
            before_sha256="a" * 64,
            after_sha256="b" * 64,
        )
        batch = apply_repairs.RepairBatch(
            done={normalize_path(seeded.source_path): (kept,)},
            skipped={normalize_path(other): "its repair was refused."},
        )
        monkeypatch.setattr(automation_module, "run_repair_batch", lambda *_a, **_k: batch)
        monkeypatch.setattr(
            automation_module,
            "undo_repairs",
            lambda *_args, **_kwargs: ("Repair final frames of a song: the folder is offline",),
        )
        reservation = ApplyReservation()
        with pytest.raises(ValueError) as stopped:
            service._repair_before_bulk_apply(
                SimpleNamespace(members=()),  # type: ignore[arg-type]
                [SimpleNamespace(path=other)],  # type: ignore[list-item]
                [],
                album=True,
                is_cancelled=None,
                progress=None,
                reservation=reservation,
            )
        message = str(stopped.value)
        assert "Every repair was put back" not in message
        assert "Putting a repair back failed" in message and "the folder is offline" in message
        assert reservation.ended  # the Apply's room is settled


# ---- Undo from the true state --------------------------------------------------------------------


def test_a_trim_undo_of_a_file_already_back_as_it_was_is_recorded(tmp_path: Path) -> None:
    service, (path,) = _damaged(tmp_path, "final_frames")
    with closing(service):
        original = path.read_bytes()
        item, _result = service._repair_truncated_frame_with_result(path)
        assert item["outcome"] == "repaired"
        # The bytes went back, but nothing recorded it: the receipt is still open.
        path.write_bytes(original)
        undone = service.undo_truncated_frame_repair(str(item["operation_id"]))
        assert undone["outcome"] == "undone" and undone["already_original"] is True
        assert path.read_bytes() == original
        assert _open(service, path) == []


def test_a_trim_undo_whose_audit_raises_is_recorded_as_undone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, (path,) = _damaged(tmp_path, "final_frames")
    with closing(service):
        original = path.read_bytes()
        item, _result = service._repair_truncated_frame_with_result(path)
        assert item["outcome"] == "repaired"
        _audit_raises_for(monkeypatch, path)
        undone = service.undo_truncated_frame_repair(str(item["operation_id"]))
        assert undone["outcome"] == "undone"
        assert path.read_bytes() == original
        assert _open(service, path) == []


@pytest.mark.parametrize("kind", _kinds("duration_header", "mp2_conversion"))
def test_an_undo_whose_registration_raises_is_still_undone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    service, (path,) = _damaged(tmp_path, kind)
    with closing(service):
        original = path.read_bytes()
        (plan,) = apply_repairs.plan_paths(service, [path]).values()
        (repair,) = apply_repairs.run_repairs(service, plan, expected=capture_source_identity(path))

        def register(_self: Any, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            raise RuntimeError("synthetic registration failure")

        monkeypatch.setattr(AudioRepairOperations, "register", register)
        monkeypatch.setattr(Mp2InMp3Operations, "_rescan", register)
        if kind == "mp2_conversion":
            result = service._mp2_in_mp3().undo(conversion_ids=[repair.operation_id])
        else:
            result = service._audio_repairs().undo(repair_ids=[repair.operation_id])
        assert [item["state"] for item in result["results"]] == ["UNDONE"]
        assert path.read_bytes() == original
        assert _open(service, path) == []


# ---- T1010b: what every surface says is what the files are ---------------------------------------


def _undo_fails(monkeypatch: pytest.MonkeyPatch, service: AutomationService) -> None:
    def undo(_operation_id: str) -> dict[str, Any]:
        raise OSError("synthetic offline backup")

    monkeypatch.setattr(service, "undo_truncated_frame_repair", undo)


def test_album_apply_never_claims_a_refused_members_open_trim_was_put_back(
    album: tuple[AutomationService, tuple[Path, ...], Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, (first, second, _outlier), _other = album
    _rewrite(service, first, _truncated(first.read_bytes()))
    _store_audit(service, first, TRUNCATED)
    original, other_bytes = first.read_bytes(), second.read_bytes()
    scope = {"path": str(first)}
    view = service.invoke("review.album.inspect", scope)
    approved = service.invoke("review.album.approve", {**scope, "review_id": view["review_id"]})
    scope["review_id"] = approved["review_id"]
    preview = service.invoke("review.album.apply.preview", scope)
    _audit_raises_for(monkeypatch, first)
    _undo_fails(monkeypatch, service)
    with pytest.raises(ValueError) as stopped:
        service.invoke(
            "review.album.apply.execute",
            {
                **scope,
                "confirmation_id": preview["confirmation_id"],
                "source_removal_confirmation_id": preview["source_removal_confirmation_id"],
            },
        )
    message = str(stopped.value)
    # The trim stayed, with its Undo in Activity; nothing claims it went back.
    assert first.read_bytes() != original and len(_open(service, first)) == 1
    assert second.read_bytes() == other_bytes
    assert "still the repaired one" in message and "Undo it from Activity." in message
    assert "Every repair was put back" not in message and "nothing was written" not in message


def test_bulk_apply_left_with_one_file_never_claims_its_open_trim_was_put_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "too-few")
    with closing(service):
        healthy, healthy_candidate = _second_track(service, seeded, "Healthy.mp3", "Healthy")
        original = _truncate_seeded(service, seeded)
        selections = [
            {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
            {"path": str(healthy), "candidate_id": healthy_candidate},
        ]
        preview = service.preview_bulk_review_apply(selections)
        _audit_raises_for(monkeypatch, seeded.source_path)
        _undo_fails(monkeypatch, service)
        with pytest.raises(ValueError) as stopped:
            service.execute_bulk_review_apply(
                selections, confirmation_id=str(preview["confirmation_id"])
            )
        message = str(stopped.value)
        assert seeded.source_path.read_bytes() != original
        assert len(_open(service, seeded.source_path)) == 1
        assert message.startswith("No tags were written:")
        assert "Undo it from Activity." in message
        assert "Every repair was put back" not in message and "wrote nothing" not in message


@pytest.mark.parametrize("rebuild", ["service", "desktop"])
def test_a_refusal_after_the_repairs_reads_the_file_not_the_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rebuild: str
) -> None:
    seeded, service = _seeded(tmp_path, f"rebuild-{rebuild}")
    with closing(service):
        original = _truncate_seeded(service, seeded)
        path = seeded.source_path
        preview = service.preview_review_apply(path, seeded.candidate_id)
        undo = service.undo_truncated_frame_repair

        def undo_then_replace(operation_id: str) -> dict[str, Any]:
            result = undo(operation_id)
            assert path.read_bytes() == original
            path.write_bytes(b"another program's file")  # after the Undo, before the reply
            return result

        def refuse(*_args: Any, **_kwargs: Any) -> None:
            raise apply_repairs.RepairRefused("Synthetic refusal of the rebuilt write.")

        monkeypatch.setattr(service, "undo_truncated_frame_repair", undo_then_replace)
        if rebuild == "service":
            monkeypatch.setattr(service, "_predicted_write_refusal", refuse)
            with pytest.raises(WriteRefusedError) as refused:
                service.execute_review_apply(
                    path, seeded.candidate_id, confirmation_id=str(preview["confirmation_id"])
                )
            message = refused.value.refusal.message
        else:
            (plan,) = apply_repairs.plan_paths(service, [path]).values()
            confirmed = SimpleNamespace(source=capture_source_identity(path))
            monkeypatch.setattr(apply_repairs, "require_same_write", lambda *_args: None)
            with pytest.raises(apply_repairs.RepairRefused) as stopped:
                apply_repairs.repair_and_rebuild(
                    service,
                    plan,
                    confirmed,  # type: ignore[arg-type]
                    lambda: confirmed,  # type: ignore[arg-type,return-value]
                    check=refuse,
                )
            message = stopped.value.message
            assert stopped.value.restored is False
        assert path.read_bytes() == b"another program's file"
        assert PUT_BACK not in message
        assert "neither the original nor a repaired copy" in message
        assert _open(service, path) == []


def test_a_trim_whose_receipt_fails_never_needs_a_put_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Composed 0.8.64: the trim's receipt is written before anything moves (repair receipts),
    so a receipt that cannot be recorded leaves the file as it was, even where putting a trim
    back would fail: no trimmed bytes are left without an Undo, and no copy is left behind."""

    import beatneat.automation.service as automation_module

    service, (path,) = _damaged(tmp_path, "final_frames")
    with closing(service):
        original = path.read_bytes()

        def fail() -> None:
            def add(_self: Any, **_kwargs: Any) -> None:
                raise RuntimeError("synthetic receipt failure")

            def restore(*_args: Any, **_kwargs: Any) -> None:
                raise OSError("synthetic restore failure")

            monkeypatch.setattr(AudioRepairRepository, "add", add)
            monkeypatch.setattr(automation_module, "undo_truncated_frame_repair", restore)

        message = _refused(service, [path], bulk=False, fail=fail)
        assert path.read_bytes() == original
        assert _open(service, path) == []
        backups = Path(service._settings().backup_directory or "")
        assert [item for item in backups.rglob("*") if item.is_file()] == []
        assert "could not be recorded" in message
        assert message.endswith("The file was not changed.")
        assert "Copy it back" not in message and "Undo it from Activity" not in message


@needs_lame
@pytest.mark.parametrize("survivor", ["healthy", "conversion"])
def test_a_bulk_apply_keeps_room_for_the_copy_its_refused_conversion_parked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, survivor: str
) -> None:
    music = tmp_path / "Music"
    song = _layer_ii_under_mp3(music / "Synthetic Duo - Refused.mp3")
    other = (
        _layer_ii_under_mp3(music / "Synthetic Duo - Converted.mp3")
        if survivor == "conversion"
        else _aac_m4a(music / "Synthetic Band - Healthy A.m4a")
    )
    healthy = _aac_m4a(music / "Synthetic Band - Healthy B.m4a")
    original = song.read_bytes()
    capacity.clear_recovery_usage_cache()
    try:
        with closing(_library_service(tmp_path, **_settings(10**12))) as service:
            selections = [
                {"path": str(path), "candidate_id": _candidate(service, path, f"Approved {n}")}
                for n, path in enumerate((song, other, healthy))
            ]
            preview = service.preview_bulk_review_apply(selections)
            with capacity._USAGE_CACHE_LOCK:
                before = capacity._RESERVATION_ORDER[0]
            _journal_fails(monkeypatch, "mp2_conversion", "CONVERTED", song, once=True)
            result = service.execute_bulk_review_apply(
                selections,
                confirmation_id=str(preview["confirmation_id"]),
                source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            )
            assert len(result["member_receipts"]) == 2
            assert result["refused"][0]["message"].endswith(PUT_BACK)
            assert song.read_bytes() == original and _open(service, song) == []
            _files, reserved = _reserved_since(service, before)
            assert reserved >= _kept(service) > 0
    finally:
        capacity.clear_recovery_usage_cache()


@pytest.mark.parametrize("kind", _kinds("duration_header", "flac_rebuild", "mp4_container"))
def test_a_lossless_put_back_counts_the_repaired_copy_it_parked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    service, (path,) = _damaged(tmp_path, kind)
    capacity.clear_recovery_usage_cache()
    try:
        with closing(service):
            service.update_settings(_settings(10**12))
            original = path.read_bytes()
            with capacity._USAGE_CACHE_LOCK:
                before = capacity._RESERVATION_ORDER[0]
            message = _refused(
                service,
                [path],
                bulk=False,
                fail=lambda: _journal_fails(monkeypatch, kind, "REPAIRED", path, once=True),
            )
            assert message.endswith(PUT_BACK) and path.read_bytes() == original
            _files, reserved = _reserved_since(service, before)
            assert reserved >= _kept(service) > 0
    finally:
        capacity.clear_recovery_usage_cache()


@needs_lame
@pytest.mark.parametrize("journaled", [False, True], ids=["staged", "original-recovered"])
def test_a_conversion_put_back_at_an_empty_name_keeps_the_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, journaled: bool
) -> None:
    service, (song,) = _damaged(tmp_path, "mp2_conversion")
    with closing(service):
        candidate = _candidate(service, song, "Approved title")
        original = song.read_bytes()
        preview = service.preview_review_apply(song, candidate)
        append = Mp2InMp3Operations._append
        stopped: list[str] = []

        def stop(self: Any, entry: str, event: str, run: str, scope: str, *rest: Any) -> None:
            if scope == str(song) and event == "ORIGINAL_RECOVERED" and not stopped:
                stopped.append(entry)
                assert not song.exists()  # the original is in recovery, the name empty
                if journaled:
                    append(self, entry, event, run, scope, *rest)
                raise RuntimeError("the journal fails before the new file takes the name")
            append(self, entry, event, run, scope, *rest)

        monkeypatch.setattr(Mp2InMp3Operations, "_append", stop)
        with pytest.raises(WriteRefusedError) as refused:
            service.execute_review_apply(
                song,
                candidate,
                confirmation_id=str(preview["confirmation_id"]),
                source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            )
        # 0.9.1: the conversion put the original back itself, at once.
        assert stopped and refused.value.refusal.message.endswith(NOT_CHANGED)
        assert song.read_bytes() == original and _open(service, song) == []
        with service.session_factory() as session:
            assert IdentificationReviewRepository(session).get_approved_decision(song, candidate)


@needs_lame
def test_a_bulk_apply_whose_confirmation_is_wrong_gives_its_room_back(tmp_path: Path) -> None:
    music = tmp_path / "Music"
    song = _layer_ii_under_mp3(music / "Synthetic Duo - Conversion.mp3")
    healthy = _aac_m4a(music / "Synthetic Band - Healthy.m4a")
    capacity.clear_recovery_usage_cache()
    try:
        with closing(_library_service(tmp_path, **_settings(10**12))) as service:
            selections = [
                {"path": str(path), "candidate_id": _candidate(service, path, f"Approved {n}")}
                for n, path in enumerate((song, healthy))
            ]
            service.preview_bulk_review_apply(selections)
            with capacity._USAGE_CACHE_LOCK:
                before = capacity._RESERVATION_ORDER[0]
            with pytest.raises(ValueError, match="confirmation does not match"):
                service.execute_bulk_review_apply(selections, confirmation_id="0" * 64)
            assert _reserved_since(service, before) == (0, 0)
    finally:
        capacity.clear_recovery_usage_cache()


@needs_lame
@pytest.mark.parametrize("refusal", ["confirmation", "rehearsal"])
def test_a_single_apply_refused_before_any_change_gives_its_room_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, refusal: str
) -> None:
    from beatneat.application.write_readiness import WriteRefusal

    song = _layer_ii_under_mp3(tmp_path / "Music" / "Synthetic Duo - Conversion.mp3")
    original = song.read_bytes()
    capacity.clear_recovery_usage_cache()
    try:
        with closing(_library_service(tmp_path, **_settings(10**12))) as service:
            candidate = _candidate(service, song, "Approved title")
            preview = service.preview_review_apply(song, candidate)
            with capacity._USAGE_CACHE_LOCK:
                before = capacity._RESERVATION_ORDER[0]
            if refusal == "confirmation":
                with pytest.raises(ValueError, match="confirmation does not match"):
                    service.execute_review_apply(song, candidate, confirmation_id="0" * 64)
            else:
                monkeypatch.setattr(
                    service,
                    "_apply_write_refusal",
                    lambda *_args: WriteRefusal(
                        reason="not_writable_staging", message="Synthetic refusal."
                    ),
                )
                with pytest.raises(WriteRefusedError, match="Synthetic refusal"):
                    service.execute_review_apply(
                        song,
                        candidate,
                        confirmation_id=str(preview["confirmation_id"]),
                        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
                    )
            # Nothing changed, so nothing stays held for it.
            assert song.read_bytes() == original and _kept(service) == 0
            assert _reserved_since(service, before) == (0, 0)
    finally:
        capacity.clear_recovery_usage_cache()


@needs_lame
def test_a_lossless_repair_whose_audit_fails_is_said_to_be_unchecked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, (path,) = _damaged(tmp_path, "duration_header")
    with closing(service):
        original = path.read_bytes()
        message = _refused(
            service, [path], bulk=False, fail=lambda: _audit_raises_for(monkeypatch, path)
        )
        # Never the verdict on the bytes before the repair.
        assert message.startswith(
            "The repair ran, but the audit could not check the repaired file."
        )
        assert "playing time" not in message
        assert message.endswith(PUT_BACK) and path.read_bytes() == original


# ---- T1010c: deeper faults ----------------------------------------------------------------------


def _reservation_order() -> int:
    with capacity._USAGE_CACHE_LOCK:
        return capacity._RESERVATION_ORDER[0]


def _backup_files(service: AutomationService) -> tuple[int, int]:
    root = Path(service._settings().backup_directory or "")
    files = [item for item in root.rglob("*") if item.is_file()]
    return len(files), sum(item.stat().st_size for item in files)


@needs_lame
@pytest.mark.parametrize("kind", ["mp2_conversion", "duration_header"])
def test_a_put_back_at_an_empty_name_never_keeps_another_recordings_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    service, (path,) = _damaged(tmp_path, kind)
    with closing(service):
        original = path.read_bytes()
        _candidate(service, path, "Original track approval")
        owner: Any = Mp2InMp3Operations if kind == "mp2_conversion" else AudioRepairOperations
        append = owner._append
        entries: list[str] = []

        def stop(self: Any, entry: str, event: str, run: str, scope: str, *rest: Any) -> None:
            append(self, entry, event, run, scope, *rest)
            if scope == str(path) and event == "ORIGINAL_RECOVERED" and not entries:
                entries.append(entry)
                raise Stopped("the program ends before the new file takes the name")

        (plan,) = apply_repairs.plan_paths(service, [path]).values()
        with monkeypatch.context() as interrupted:
            interrupted.setattr(owner, "_append", stop)
            with pytest.raises(Stopped):
                apply_repairs._run_step(
                    service,
                    plan.steps[0],
                    path,
                    first=True,
                    expected_sha256=capture_source_identity(path).sha256_hex,
                )
        assert entries and not path.exists()
        # Another track is put at the empty name, scanned and approved, then moved away.
        fx.write(path, fx.tag_bytes() + _FRAME * 300)
        service.scan(selected_files=[path])
        other = _candidate(service, path, "Another track's approval")
        path.unlink()
        if kind == "mp2_conversion":
            result = service._mp2_in_mp3().undo(conversion_ids=entries)
        else:
            result = service._audio_repairs().undo(repair_ids=entries)
        assert [item["state"] for item in result["results"]] == ["UNDONE"]
        assert path.read_bytes() == original
        with service.session_factory() as session:
            assert (
                IdentificationReviewRepository(session).get_approved_decision(path, other) is None
            )


def test_an_unrecorded_trim_never_says_to_copy_over_another_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Composed 0.8.64: the trim's receipt is written before anything moves (repair receipts),
    so another program that takes the name while the receipt fails meets a file the trim never
    touched: it stays, nothing is open in Activity, and no words say to copy over it. The words
    say BeatNeat didn't change the file and that the file at its name is not the confirmed
    one, never "The file was not changed"."""

    service, (path,) = _damaged(tmp_path, "final_frames")
    with closing(service):
        candidate = _candidate(service, path, "Approved")
        original = path.read_bytes()
        replacement = b"An unrelated synthetic file at the same name."
        preview = service.preview_review_apply(path, candidate)

        def add(*_args: Any, **_kwargs: Any) -> None:
            assert path.read_bytes() == original  # the receipt comes before any change
            path.write_bytes(replacement)  # another program takes the name
            raise OSError("synthetic receipt failure")

        monkeypatch.setattr(AudioRepairRepository, "add", add)
        with pytest.raises(WriteRefusedError) as refused:
            service.execute_review_apply(
                path,
                candidate,
                confirmation_id=str(preview["confirmation_id"]),
                source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            )
        message = refused.value.refusal.message
        assert path.read_bytes() == replacement and _open(service, path) == []
        assert "could not be recorded" in message
        assert "over the file" not in message and "Copy it back" not in message
        assert "Every repair of the file was put back" not in message
        assert "The file was not changed" not in message
        assert message.endswith(
            "BeatNeat didn't change the file, but the file at its name is no longer the one "
            "the preview confirmed."
        )


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ("replace", "the file at its name is no longer the one the preview confirmed"),
        ("remove", "no file is at its name now"),
    ],
)
def test_a_refusal_before_any_repair_reads_the_file_before_saying_unchanged(
    tmp_path: Path, change: str, words: str
) -> None:
    """0.8.64: BeatNeat changed nothing, but the words come from the file: "The file was not
    changed" only while the confirmed bytes are at its name."""

    path = tmp_path / "Synthetic Artist - Synthetic Title.mp3"
    path.write_bytes(b"confirmed synthetic bytes")
    confirmed = capture_source_identity(path).sha256_hex
    words_now, restored = apply_repairs._after_put_back(path, confirmed, (), ())
    assert (words_now, restored) == (" The file was not changed.", True)
    if change == "replace":
        path.write_bytes(b"another program's synthetic bytes")
    else:
        path.unlink()
    words_now, restored = apply_repairs._after_put_back(path, confirmed, (), ())
    assert words_now == f" BeatNeat didn't change the file, but {words}."
    assert restored  # nothing of BeatNeat's is left to put back


def test_cancelling_bulk_apply_reports_a_refused_members_open_trim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, paths = _damaged(tmp_path, "final_frames", 2)
    with closing(service):
        first, second = paths
        originals = [path.read_bytes() for path in paths]
        selections = [
            {"path": str(path), "candidate_id": _candidate(service, path, f"Approved {n}")}
            for n, path in enumerate(paths)
        ]
        preview = service.preview_bulk_review_apply(selections)
        _audit_raises_for(monkeypatch, first)
        _undo_fails(monkeypatch, service)
        result = service.execute_bulk_review_apply(
            selections,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            is_cancelled=lambda: first.read_bytes() == originals[0][:-_PARTIAL],
        )
        assert result["cancelled"] is True and result["media_changed"] is True
        assert first.read_bytes() == originals[0][:-_PARTIAL] and len(_open(service, first)) == 1
        assert second.read_bytes() == originals[1]
        assert first.name in result["message"] and "Undo it from Activity." in result["message"]
        assert "Nothing was repaired" not in result["message"]


def test_a_later_rebuild_refusal_keeps_an_earlier_members_open_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import beatneat.automation.service as automation_module

    service, (damaged,) = _damaged(tmp_path, "final_frames")
    with closing(service):
        healthy = [_aac_m4a(damaged.parent / f"Synthetic Band - Healthy {n}.m4a") for n in (1, 2)]
        service.scan(selected_files=healthy)
        paths = [damaged, *healthy]
        originals = [path.read_bytes() for path in paths]
        selections = [
            {"path": str(path), "candidate_id": _candidate(service, path, f"Approved {n}")}
            for n, path in enumerate(paths)
        ]
        preview = service.preview_bulk_review_apply(selections)
        _audit_raises_for(monkeypatch, damaged)
        _undo_fails(monkeypatch, service)

        def refuse(*_args: Any, **_kwargs: Any) -> None:
            raise apply_repairs.RepairRefused("Synthetic refusal of the rebuilt plan.")

        monkeypatch.setattr(automation_module, "require_same_write", refuse)
        with pytest.raises(ValueError, match="Synthetic refusal of the rebuilt plan") as stopped:
            service.execute_bulk_review_apply(
                selections,
                confirmation_id=str(preview["confirmation_id"]),
                source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            )
        message = str(stopped.value)
        assert damaged.read_bytes() == originals[0][:-_PARTIAL] and _open(service, damaged)
        assert [path.read_bytes() for path in healthy] == originals[1:]
        assert message.startswith("No tags were written:")
        assert damaged.name in message and "Undo it from Activity." in message


@pytest.mark.parametrize("kind", _kinds("duration_header", "flac_rebuild", "mp4_container"))
def test_a_copy_parked_by_an_undo_whose_journal_fails_is_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    service, (path,) = _damaged(tmp_path, kind)
    capacity.clear_recovery_usage_cache()
    try:
        with closing(service):
            service.update_settings(_settings(10**12))
            original = path.read_bytes()
            before = _reservation_order()

            def fail() -> None:
                _journal_fails(monkeypatch, kind, "REPAIRED", path, once=True)
                _journal_fails(monkeypatch, kind, "UNDONE", path)  # after the copy was parked

            message = _refused(service, [path], bulk=False, fail=fail)
            assert path.read_bytes() == original and _open(service, path)
            assert "The file is back as it was, but" in message
            _files, reserved = _reserved_since(service, before)
            assert reserved >= _kept(service) > len(original)
    finally:
        capacity.clear_recovery_usage_cache()


@needs_lame
def test_a_bulk_apply_whose_only_conversion_is_put_back_counts_what_stayed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    music = tmp_path / "Music"
    song = _layer_ii_under_mp3(music / "Synthetic Duo - Only Conversion.mp3")
    healthy = [_aac_m4a(music / f"Synthetic Band - Healthy {n}.m4a") for n in (1, 2)]
    original = song.read_bytes()
    capacity.clear_recovery_usage_cache()
    try:
        with closing(_library_service(tmp_path, **_settings(10**12))) as service:
            selections = [
                {"path": str(path), "candidate_id": _candidate(service, path, f"Approved {n}")}
                for n, path in enumerate((song, *healthy))
            ]
            preview = service.preview_bulk_review_apply(selections)
            before = _reservation_order()
            _journal_fails(monkeypatch, "mp2_conversion", "CONVERTED", song, once=True)
            result = service.execute_bulk_review_apply(
                selections,
                confirmation_id=str(preview["confirmation_id"]),
                source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            )
            assert len(result["member_receipts"]) == 2 and _open(service, song) == []
            assert song.read_bytes() == original
            # Exactly what stayed in the folder is counted: no room for the refused file's
            # tag backup, which was never made.
            assert _reserved_since(service, before) == _backup_files(service)
    finally:
        capacity.clear_recovery_usage_cache()


@pytest.mark.parametrize("bulk", [False, True], ids=["single", "bulk"])
def test_a_healthy_apply_refused_before_any_change_gives_its_room_back(
    tmp_path: Path, bulk: bool
) -> None:
    music = tmp_path / "Music"
    paths = [_aac_m4a(music / f"Synthetic Band - Healthy {n}.m4a") for n in range(2 if bulk else 1)]
    originals = [path.read_bytes() for path in paths]
    capacity.clear_recovery_usage_cache()
    try:
        with closing(_library_service(tmp_path, **_settings(10**12))) as service:
            selections = [
                {"path": str(path), "candidate_id": _candidate(service, path, f"Approved {n}")}
                for n, path in enumerate(paths)
            ]
            before = _reservation_order()
            with pytest.raises(ValueError, match="confirmation does not match"):
                if bulk:
                    service.execute_bulk_review_apply(selections, confirmation_id="0" * 64)
                else:
                    service.execute_review_apply(
                        paths[0], selections[0]["candidate_id"], confirmation_id="0" * 64
                    )
            assert [path.read_bytes() for path in paths] == originals and _kept(service) == 0
            assert _reserved_since(service, before) == (0, 0)
    finally:
        capacity.clear_recovery_usage_cache()


# ---- T1010d: every ending of a batch says each file left changed; approvals by identity ----------


def _approved(service: AutomationService, path: Path, candidate: str) -> bool:
    with service.session_factory() as session:
        return (
            IdentificationReviewRepository(session).get_approved_decision(path, candidate)
            is not None
        )


def _with_a_second_step(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each damaged file's plan gets a second step (as a cut-short MP3 with a wrong duration
    header has: the trim, then the header); a Cancel before it means it never runs."""

    import beatneat.automation.service as automation_module

    real = automation_module.plan_apply_damage

    def two_steps(service: Any, paths: Any) -> dict[str, Any]:
        extra = apply_repairs.RepairStep(
            "duration_header", "Repair: rewrite the wrong duration header", {}
        )
        return {
            key: replace(plan, steps=(*plan.steps, extra)) if plan.steps else plan
            for key, plan in real(service, paths).items()
        }

    monkeypatch.setattr(automation_module, "plan_apply_damage", two_steps)


def test_a_cancel_between_two_repairs_of_one_file_names_it_when_its_put_back_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, paths = _damaged(tmp_path, "final_frames", 2)
    with closing(service):
        first, second = paths
        originals = [path.read_bytes() for path in paths]
        selections = [
            {"path": str(path), "candidate_id": _candidate(service, path, f"Approved {n}")}
            for n, path in enumerate(paths)
        ]
        _with_a_second_step(monkeypatch)
        preview = service.preview_bulk_review_apply(selections)
        assert preview["repair_count"] == 4
        _undo_fails(monkeypatch, service)
        result = service.execute_bulk_review_apply(
            selections,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            is_cancelled=lambda: first.read_bytes() == originals[0][:-_PARTIAL],
        )
        assert first.read_bytes() == originals[0][:-_PARTIAL] and len(_open(service, first)) == 1
        assert second.read_bytes() == originals[1]
        message = result["message"]
        assert result["cancelled"] is True and result["media_changed"] is True
        assert "Nothing was repaired" not in message
        assert first.name in message and "Undo it from Activity" in message
        (left,) = result["not_put_back"]
        assert left["path"] == str(first) and len(left["repairs"]) == 1


def test_cancel_words_never_say_nothing_was_repaired_over_a_put_back_that_failed() -> None:
    problem = "Repair final frames of Two steps.mp3: synthetic offline backup"
    words = apply_repairs.kept_words((), (problem,))
    assert "Putting back the file whose repair was under way failed" in words
    assert "Nothing was repaired" not in words
    # A batch says the interrupted file once: its own words, with what is there and its Undo.
    key = normalize_path(Path("Two steps.mp3"))
    batch = apply_repairs.RepairBatch(stopped=True, interrupted=key, put_back_problems=(problem,))
    batch.unrestored[key] = apply_repairs.LeftChanged(
        Path("Two steps.mp3"), "Cancel came while it was being repaired. Undo it from Activity."
    )
    words = batch.ended_words()
    assert words.count("synthetic offline backup") == 0 and words.count("Two steps.mp3") == 1
    assert "Nothing was repaired" not in words and "Undo it from Activity." in words


def test_a_failed_bulk_write_names_the_left_out_file_still_trimmed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, paths = _damaged(tmp_path, "final_frames", 3)
    with closing(service):
        first, *survivors = paths
        originals = [path.read_bytes() for path in paths]
        selections = [
            {"path": str(path), "candidate_id": _candidate(service, path, f"Approved {n}")}
            for n, path in enumerate(paths)
        ]
        preview = service.preview_bulk_review_apply(selections)
        _audit_raises_for(monkeypatch, first)
        real_undo = service.undo_truncated_frame_repair

        def undo(operation_id: str) -> dict[str, Any]:
            with service.session_factory() as session:
                receipt = AudioRepairRepository(session).get(operation_id)
            if receipt is not None and Path(receipt.path) == first:
                raise OSError("synthetic offline backup")  # only the first file's put-back fails
            return dict(real_undo(operation_id))

        def write(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
            raise MetadataMutationError(
                f"Nothing was written: Bulk Apply stopped at file 1 of 2, {survivors[0].name}, "
                "because the synthetic disk is full."
            )

        monkeypatch.setattr(service, "undo_truncated_frame_repair", undo)
        monkeypatch.setattr(service, "_write_bulk_review_plan", write)
        with pytest.raises(MetadataMutationError) as stopped:
            service.execute_bulk_review_apply(
                selections,
                confirmation_id=str(preview["confirmation_id"]),
                source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            )
        message = str(stopped.value)
        assert [path.read_bytes() for path in survivors] == originals[1:]
        assert first.read_bytes() == originals[0][:-_PARTIAL] and len(_open(service, first)) == 1
        assert not message.startswith("Nothing was written")
        assert first.name in message and "Undo it from Activity" in message


def test_a_write_that_stopped_names_each_file_left_changed_once() -> None:
    note = "Left.mp3: The file at its name is still the repaired one. Undo it from Activity."
    service: Any = SimpleNamespace()  # no repairs: nothing is put back
    error = MetadataMutationError("Nothing was written: the synthetic disk is full.")
    with pytest.raises(MetadataMutationError) as stopped:
        apply_repairs.undo_for_error(service, (), error, written=False, unrestored=(note,))
    assert str(stopped.value) == f"No tags were written: the synthetic disk is full. {note}"
    # Words that already say it are left as they are (the caller raises them).
    said = MetadataMutationError(f"No tags were written: refused. {note}")
    apply_repairs.undo_for_error(service, (), said, written=False, unrestored=(note,))


@needs_lame
def test_recording_a_conversions_undo_from_activity_keeps_its_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, (path,) = _damaged(tmp_path, "mp2_conversion")
    with closing(service):
        candidate = _candidate(service, path, "Approved title")
        original = path.read_bytes()

        def fail() -> None:
            _journal_fails(monkeypatch, "mp2_conversion", "CONVERTED", path, once=True)
            _journal_fails(monkeypatch, "mp2_conversion", "UNDONE", path, once=True)

        message = _refused(service, [path], bulk=False, fail=fail)
        assert path.read_bytes() == original and _approved(service, path, candidate)
        assert message.endswith("Undo it from Activity to record it.")
        (entry,) = _open(service, path)
        # The owner does what the message says.
        result = service.undo_mp2_in_mp3(conversion_ids=[entry])
        assert [item["state"] for item in result["results"]] == ["UNDONE"]
        assert result["results"][0]["registration"] == {"inventory": "kept"}
        assert _open(service, path) == [] and path.read_bytes() == original
        assert _approved(service, path, candidate)


def _conversion_differs(monkeypatch: pytest.MonkeyPatch) -> None:
    """The conversion's own source check refuses from here on (NOT_READY ``source_changed``):
    Apply refuses it before anything is converted."""

    real = Mp2InMp3Operations.convert_before_write

    def convert_before_write(self: Any, path: Path, **kwargs: Any) -> dict[str, Any]:
        return dict(real(self, path, **{**kwargs, "expected_sha256": "0" * 64}))

    monkeypatch.setattr(Mp2InMp3Operations, "convert_before_write", convert_before_write)


@needs_lame
def test_a_single_apply_whose_conversion_is_refused_before_it_runs_holds_no_room(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _layer_ii_under_mp3(tmp_path / "Music" / "Synthetic Duo - Layer II.mp3")
    original = path.read_bytes()
    capacity.clear_recovery_usage_cache()
    try:
        with closing(_library_service(tmp_path, **_settings(10**12))) as service:
            candidate = _candidate(service, path, "Approved")
            preview = service.preview_review_apply(path, candidate)
            assert preview["repairs"]["steps"][0]["kind"] == "mp2_conversion"
            before = _reservation_order()
            _conversion_differs(monkeypatch)
            with pytest.raises(WriteRefusedError, match="it was not converted"):
                service.execute_review_apply(
                    path,
                    candidate,
                    confirmation_id=preview["confirmation_id"],
                    source_removal_confirmation_id=preview["source_removal_confirmation_id"],
                )
            assert path.read_bytes() == original and _kept(service) == 0
            assert _reserved_since(service, before) == (0, 0)
    finally:
        capacity.clear_recovery_usage_cache()


@needs_lame
def test_a_bulk_apply_whose_only_conversion_is_refused_before_it_runs_counts_what_stayed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    music = tmp_path / "Music"
    song = _layer_ii_under_mp3(music / "Synthetic Duo - Only Conversion.mp3")
    healthy = [_aac_m4a(music / f"Synthetic Band - Healthy {n}.m4a") for n in (1, 2)]
    original = song.read_bytes()
    capacity.clear_recovery_usage_cache()
    try:
        with closing(_library_service(tmp_path, **_settings(10**12))) as service:
            selections = [
                {"path": str(path), "candidate_id": _candidate(service, path, f"Approved {n}")}
                for n, path in enumerate((song, *healthy))
            ]
            preview = service.preview_bulk_review_apply(selections)
            before = _reservation_order()
            _conversion_differs(monkeypatch)
            result = service.execute_bulk_review_apply(
                selections,
                confirmation_id=str(preview["confirmation_id"]),
                source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            )
            assert len(result["member_receipts"]) == 2 and song.read_bytes() == original
            assert _open(service, song) == []
            assert _reserved_since(service, before) == _backup_files(service)
    finally:
        capacity.clear_recovery_usage_cache()


def test_a_cancel_after_a_member_whose_bytes_are_back_is_no_media_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, paths = _damaged(tmp_path, "final_frames", 2)
    with closing(service):
        first, _second = paths
        originals = [path.read_bytes() for path in paths]
        selections = [
            {"path": str(path), "candidate_id": _candidate(service, path, f"Approved {n}")}
            for n, path in enumerate(paths)
        ]
        preview = service.preview_bulk_review_apply(selections)
        _audit_raises_for(monkeypatch, first)

        recording_failed = False

        def fail_mark(_self: AudioRepairRepository, _operation_id: str) -> None:
            nonlocal recording_failed
            recording_failed = True
            raise OSError("synthetic Undo record failure")

        # The trim's Undo records its end once the bytes are back (``finish_undo`` where the
        # repair receipts are pending first, else ``mark_undone``): that record fails.
        for recorder in ("mark_undone", "finish_undo"):
            if hasattr(AudioRepairRepository, recorder):
                monkeypatch.setattr(AudioRepairRepository, recorder, fail_mark)
        result = service.execute_bulk_review_apply(
            selections,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            is_cancelled=lambda: recording_failed,
        )
        # Every file is as it was; only the first one's Undo is unrecorded.
        assert [path.read_bytes() for path in paths] == originals
        assert result["cancelled"] is True and result["media_changed"] is False
        assert "The file is back as it was, but" in result["message"]
        assert result["not_put_back"] == []
        (unrecorded,) = result["undo_not_recorded"]
        assert unrecorded["path"] == str(first) and len(unrecorded["repairs"]) == 1


@needs_lame
def test_an_undo_whose_record_fails_still_reports_the_media_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, (path,) = _damaged(tmp_path, "duration_header")
    with closing(service):
        original = path.read_bytes()
        (plan,) = apply_repairs.plan_paths(service, [path]).values()
        (done,) = apply_repairs.run_repairs(service, plan, expected=capture_source_identity(path))
        assert path.read_bytes() != original
        _journal_fails(monkeypatch, "duration_header", "UNDONE", path, once=True)
        result = service.undo_lossless_repairs(repair_ids=[done.operation_id])
        assert path.read_bytes() == original
        (item,) = result["results"]
        assert item["restored"] is True and item.get("repaired_recovery_path")
        assert result["media_changed"] is True and result["undone_count"] == 0


@needs_lame
def test_an_undone_conversion_whose_record_fails_reports_the_media_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, (path,) = _damaged(tmp_path, "mp2_conversion")
    with closing(service):
        original = path.read_bytes()
        (plan,) = apply_repairs.plan_paths(service, [path]).values()
        (done,) = apply_repairs.run_repairs(service, plan, expected=capture_source_identity(path))
        _journal_fails(monkeypatch, "mp2_conversion", "UNDONE", path, once=True)
        result = service.undo_mp2_in_mp3(conversion_ids=[done.operation_id])
        assert path.read_bytes() == original
        assert result["results"][0]["restored"] is True and result["media_changed"] is True


@needs_lame
@pytest.mark.parametrize("kind", ["duration_header", "mp2_conversion"])
def test_a_touched_originals_own_approval_survives_a_put_back_at_an_empty_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    service, (path,) = _damaged(tmp_path, kind)
    with closing(service):
        candidate = _candidate(service, path, "Original track approval")
        # Touched after its scan (a sync or backup tool): the same bytes, a newer time.
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
        original = path.read_bytes()
        owner: Any = Mp2InMp3Operations if kind == "mp2_conversion" else AudioRepairOperations
        append = owner._append
        entries: list[str] = []

        def stop(self: Any, entry: str, event: str, run: str, scope: str, *rest: Any) -> None:
            append(self, entry, event, run, scope, *rest)
            if scope == str(path) and event == "ORIGINAL_RECOVERED" and not entries:
                entries.append(entry)
                raise Stopped("the program ends before the new file takes the name")

        (plan,) = apply_repairs.plan_paths(service, [path]).values()
        with monkeypatch.context() as interrupted:
            interrupted.setattr(owner, "_append", stop)
            with pytest.raises(Stopped):
                apply_repairs._run_step(
                    service,
                    plan.steps[0],
                    path,
                    first=True,
                    expected_sha256=capture_source_identity(path).sha256_hex,
                )
        assert entries and not path.exists() and _approved(service, path, candidate)
        if kind == "mp2_conversion":
            result = service._mp2_in_mp3().undo(conversion_ids=entries)
        else:
            result = service._audio_repairs().undo(repair_ids=entries)
        assert [item["state"] for item in result["results"]] == ["UNDONE"]
        assert path.read_bytes() == original and _approved(service, path, candidate)


def test_a_copy_parked_by_an_incomplete_rollback_is_counted(tmp_path: Path) -> None:
    parked = tmp_path / "recovery" / "repaired copy.mp3"
    parked.parent.mkdir()
    parked.write_bytes(b"x" * 1234)
    held: list[tuple[str, int, int]] = []

    class Reservation:
        def hold_unchecked(self, _root: Path, part: str, files: int, size: int) -> None:
            held.append((part, files, size))

    service: Any = SimpleNamespace(
        _settings=lambda: SimpleNamespace(backup_directory=str(tmp_path))
    )
    reservation: Any = Reservation()
    result = {"results": [{"state": "UNDO_FAILED", "rollback_path": str(parked)}]}
    apply_repairs._count_parked(service, result, reservation)
    assert held == [("parked", 1, 1234)]


# ---- T1010e: room by what each conversion did; a stopped batch keeps its recovery signal ---------


@needs_lame
def test_a_rolled_back_conversion_keeps_room_for_the_original_copy_it_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation import media_repairs

    path = _layer_ii_under_mp3(tmp_path / "Music" / "Synthetic Duo - Layer II.mp3")
    original = path.read_bytes()
    capacity.clear_recovery_usage_cache()
    try:
        with closing(_library_service(tmp_path, **_settings(10**12))) as service:
            candidate = _candidate(service, path, "Approved")
            preview = service.preview_review_apply(path, candidate)
            before = _reservation_order()

            def held(_swap: Any) -> None:
                # The converted file cannot take the name: the original goes back (its copy stays
                # in the backup folder) and the entry ends FAILED.
                raise OSError("synthetic: the name is held for a moment")

            monkeypatch.setattr(media_repairs, "put_in_place", held)
            with pytest.raises(WriteRefusedError, match="could not convert"):
                service.execute_review_apply(
                    path,
                    candidate,
                    confirmation_id=preview["confirmation_id"],
                    source_removal_confirmation_id=preview["source_removal_confirmation_id"],
                )
            assert path.read_bytes() == original
            files, size = _backup_files(service)
            assert files == 1 and size == len(original)
            reserved_files, reserved_bytes = _reserved_since(service, before)
            assert reserved_files >= files and reserved_bytes >= size
    finally:
        capacity.clear_recovery_usage_cache()


@needs_lame
def test_a_bulk_conversion_refused_before_it_ran_beside_one_that_ran_holds_only_that_room(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    music = tmp_path / "Music"
    ran = _layer_ii_under_mp3(music / "Synthetic Duo - Converted.mp3")
    refused = _layer_ii_under_mp3(music / "Synthetic Trio - Refused.mp3")
    healthy = _aac_m4a(music / "Synthetic Band - Healthy 1.m4a")
    refused_original = refused.read_bytes()
    capacity.clear_recovery_usage_cache()
    try:
        with closing(_library_service(tmp_path, **_settings(10**12))) as service:
            selections = [
                {"path": str(path), "candidate_id": _candidate(service, path, f"Approved {n}")}
                for n, path in enumerate((ran, refused, healthy))
            ]
            preview = service.preview_bulk_review_apply(selections)
            before = _reservation_order()
            real = Mp2InMp3Operations.convert_before_write

            def convert(self: Any, path: Path, **kwargs: Any) -> dict[str, Any]:
                if Path(path) == refused:  # its own source check refuses: nothing converted
                    kwargs = {**kwargs, "expected_sha256": "0" * 64}
                return dict(real(self, path, **kwargs))

            monkeypatch.setattr(Mp2InMp3Operations, "convert_before_write", convert)
            result = service.execute_bulk_review_apply(
                selections,
                confirmation_id=str(preview["confirmation_id"]),
                source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            )
            assert len(result["member_receipts"]) == 2
            assert refused.read_bytes() == refused_original
            # Two tag backups and the converted file's original: exactly what is counted.
            assert _reserved_since(service, before) == _backup_files(service)
    finally:
        capacity.clear_recovery_usage_cache()


def _undo_fails_for(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    """Only ``path``'s trim Undo raises (every service instance, the desktop's too)."""

    real = AutomationService.undo_truncated_frame_repair

    def undo(self: AutomationService, operation_id: str) -> dict[str, Any]:
        with self.session_factory() as session:
            receipt = AudioRepairRepository(session).get(operation_id)
        if receipt is not None and Path(receipt.path) == path:
            raise OSError("synthetic offline backup")
        return dict(real(self, operation_id))

    monkeypatch.setattr(AutomationService, "undo_truncated_frame_repair", undo)


@pytest.mark.parametrize("left_out", [False, True], ids=["alone", "left-out"])
def test_a_failed_bulk_write_naming_a_left_out_file_keeps_its_recovery_signal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, left_out: bool
) -> None:
    from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationError
    from beatneat.automation.transaction_refusals import media_write_error_detail

    service, paths = _damaged(tmp_path, "final_frames", 3 if left_out else 2)
    with closing(service):
        first = paths[0]
        survivors = paths[1:] if left_out else paths
        selections = [
            {"path": str(path), "candidate_id": _candidate(service, path, f"Approved {n}")}
            for n, path in enumerate(paths)
        ]
        preview = service.preview_bulk_review_apply(selections)
        if left_out:
            _audit_raises_for(monkeypatch, first)
            _undo_fails_for(monkeypatch, first)

        def write(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
            # A batch write that could not restore a member it wrote: recovery is required.
            raise BulkMetadataMutationError(
                f"Bulk Apply stopped after writing file 1 of 2, {survivors[0].name}: the "
                "synthetic disk failed, and the file it wrote could not be restored.",
                operation_id="a" * 32,
                failed_member_index=1,
                completed_members=1,
                compensated=False,
                refused_member_indexes=(0,),
            )

        monkeypatch.setattr(service, "_write_bulk_review_plan", write)
        with pytest.raises(BulkMetadataMutationError) as stopped:
            service.execute_bulk_review_apply(
                selections,
                confirmation_id=str(preview["confirmation_id"]),
                source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            )
        detail = media_write_error_detail(stopped.value)  # the HTTP 409 body
        assert detail is not None and detail["error"] == "bulk_metadata_mutation_failed"
        assert detail["recovery_required"] is True and detail["files_restored"] is False
        assert detail["operation_id"] == "a" * 32 and detail["failed_member_index"] == 1
        assert detail["refused_member_indexes"] == [0]
        if left_out:
            assert first.name in detail["message"] and "Undo it from Activity" in detail["message"]


@needs_lame
def test_a_conversion_refused_before_its_step_gives_its_share_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    music = tmp_path / "Music"
    ran = _layer_ii_under_mp3(music / "Synthetic Duo - Converted.mp3")
    changed = _layer_ii_under_mp3(music / "Synthetic Trio - Changed.mp3")
    healthy = _aac_m4a(music / "Synthetic Band - Healthy 1.m4a")
    capacity.clear_recovery_usage_cache()
    try:
        with closing(_library_service(tmp_path, **_settings(10**12))) as service:
            selections = [
                {"path": str(path), "candidate_id": _candidate(service, path, f"Approved {n}")}
                for n, path in enumerate((ran, changed, healthy))
            ]
            preview = service.preview_bulk_review_apply(selections)
            before = _reservation_order()
            real = Mp2InMp3Operations.convert_before_write

            def convert(self: Any, path: Path, **kwargs: Any) -> dict[str, Any]:
                result = dict(real(self, path, **kwargs))
                if Path(path) == ran:
                    # Another program writes the next Layer II file meanwhile: its own turn
                    # refuses it ("changed after the preview") before its step starts.
                    with changed.open("ab") as handle:
                        handle.write(b"\x00" * 417)
                return result

            monkeypatch.setattr(Mp2InMp3Operations, "convert_before_write", convert)
            result = service.execute_bulk_review_apply(
                selections,
                confirmation_id=str(preview["confirmation_id"]),
                source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            )
            refused = {Path(item["path"]).name: item for item in result["refused"]}
            assert "changed after the preview" in refused[changed.name]["message"]
            assert len(result["member_receipts"]) == 2
            # Two tag backups and the converted file's original: exactly what is counted.
            assert _reserved_since(service, before) == _backup_files(service)
    finally:
        capacity.clear_recovery_usage_cache()
