"""A verified write must keep earlier recording evidence bound to its original file."""

from __future__ import annotations

from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import APIC, ID3, TIT2
from PIL import Image
from tests.unit.audio import duration_header_fixtures as dh
from tests.unit.audio import riff_fixtures as rf
from tests.unit.audio import trim_fixtures as fx
from tests.unit.automation import audio_trim_support as support
from tests.unit.automation import repair_bench
from tests.unit.automation import test_v0717_single_rewrite as combined
from tests.unit.automation.test_v0797b_mp2_in_mp3 import _generated_mp2
from tests.unit.automation.test_v092_review_recording import (
    _OTHER,
    _PRINT,
    Approval,
    _row,
    _sound,
    _touch,
    _writing,
)
from tests.unit.automation.test_v092_review_recording import approved as approved

from beatneat.application.review_recording import full_auto_recording_hold
from beatneat.application.uat_seed import _RELEASE_ID, seed_synthetic_uat
from beatneat.application.write_readiness import WriteRefusedError
from beatneat.audio.media import inspect_media
from beatneat.automation.media_repairs import up_to_date
from beatneat.automation.service import AutomationService, _FullAutoExpectedOutcome
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import FingerprintModel, IdentificationRunModel, InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionTarget
from beatneat.domain.audit_currency import AUDIT_VERSION
from beatneat.domain.pipeline import RECORDING_CHECK_REASONS, recording_check_after_write


@pytest.mark.parametrize("changed", [True, False])
def test_cover_cannot_change_the_approved_recording_evidence(
    changed: bool, approved: Approval, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = approved
    source = seeded.source_path
    service.update_settings({"embed_artwork": True})
    picture = tmp_path / "Cover.png"
    Image.new("RGB", (800, 800), "green").save(picture)
    record = _row(service, source)
    with service.session_factory.begin() as session:
        model = session.get(InventoryRecordModel, record.id)
        assert model is not None
        model.duration_seconds, model.header_duration_seconds = 52.0, 51.5
    if changed:
        _touch(source)
    reads = _sound(monkeypatch, _OTHER)
    if changed:
        with pytest.raises(ValueError, match="changed since the last scan"):
            service.preview_artwork_embed(
                source, seeded.candidate_id, scope="exact", image_path=picture
            )
        assert not reads and _row(service, source).artwork_count == record.artwork_count
        with pytest.raises(WriteRefusedError, match="different recording"):
            service.preview_review_apply(source, seeded.candidate_id)
        assert reads == [source]
        return
    preview = service.preview_artwork_embed(
        source, seeded.candidate_id, scope="exact", image_path=picture
    )
    service.execute_artwork_embed(
        source,
        seeded.candidate_id,
        scope="exact",
        image_path=picture,
        confirmation_id=preview["confirmation_id"],
        synchronize_plex=False,
    )
    service.preview_review_apply(source, seeded.candidate_id)
    assert not reads
    projected = _row(service, source)
    assert projected.fingerprint == _PRINT
    assert projected.artwork_count == 1
    assert projected.modified_time_ns == source.stat().st_mtime_ns
    assert (projected.duration_seconds, projected.header_duration_seconds) == (52.0, 51.5)


def _legacy_cover(
    service: AutomationService, path: Path, tmp_path: Path, colour: str
) -> dict[str, Any]:
    """Exercise warnings saved by earlier versions, which allowed a cover before a scan."""
    row = _row(service, path)
    stat = path.stat()
    if (stat.st_size, stat.st_mtime_ns) != (row.size_bytes, row.modified_time_ns):
        inspection = inspect_media(path)
        with service.session_factory.begin() as session:
            song = session.get(InventoryRecordModel, row.id)
            song.unresolved_reason = recording_check_after_write(
                song.unresolved_reason,
                approved=song.review_state == "approved",
                changed=True,
                retained=song.duration_seconds == inspection.technical.duration_seconds,
            )
            song.size_bytes, song.modified_time_ns = stat.st_size, stat.st_mtime_ns
            InventoryRepository(session).mark_inspected(path=path, **inspection.to_record())
    return _cover(service, path, tmp_path, colour)


def _cover(service: AutomationService, path: Path, tmp_path: Path, colour: str) -> dict[str, Any]:
    picture = tmp_path / f"{colour}.png"
    Image.new("RGB", (800, 800), colour).save(picture)
    preview = service.invoke(
        "artwork.cover_only.preview",
        {"path": str(path), "image_path": str(picture), "scope": "exact"},
    )
    return service.invoke(
        "artwork.cover_only.execute",
        {
            "path": str(path),
            "confirmation_id": preview["confirmation_id"],
            "synchronize_plex": False,
        },
    )


def _outside_edit(path: Path) -> None:
    tags = ID3(path)
    tags.add(TIT2(encoding=3, text=["Other title"]))
    tags.save(path)
    _touch(path)


def _outside_picture(path: Path) -> None:
    """An outside edit that changes nothing under Now, so that the approval stands."""
    tags = ID3(path)
    tags.add(APIC(encoding=3, mime="image/png", type=4, desc="Back", data=b"\x89PNG\r\n\x1a\n"))
    tags.save(path)
    _touch(path)


@pytest.mark.skipif(not dh.has_lame(), reason="requires ffmpeg with libmp3lame")
def test_cover_keeps_only_a_length_already_known_at_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "Music" / "Song.mp3"
    path.parent.mkdir()
    path.write_bytes(support.tagged(fx.mp3("-q:a", "2", seconds=150, header=False)))
    with closing(support.open_library(tmp_path)) as service:
        service.update_settings({"approve_values_without_research": True, "embed_artwork": True})
        # Without the header fpcalc can estimate 155 s for 150 s of audio.
        _sound(monkeypatch, _PRINT, 155)
        service.invoke("library.fingerprint", {"paths": [str(path)]})
        approval = service.invoke(
            "review.approve_values",
            {
                "path": str(path),
                "title": "Title",
                "artist": "Artist",
                "album": "Album",
                "evidence_note": "Listened",
            },
        )
        with _writing(service):  # one role for all: nothing may write after it was given back
            for seconds in (150, 145):
                if seconds == 145:
                    path.write_bytes(support.tagged(fx.mp3("-q:a", "2", seconds=145)))
                _outside_edit(path)
                reads = _sound(monkeypatch, _PRINT, seconds)
                for colour in ("green", "blue"):
                    _legacy_cover(service, path, tmp_path, colour)
                assert _row(service, path).duration_seconds == pytest.approx(seconds, abs=0.1)
                if seconds == 150:
                    for _ in range(2):
                        service.preview_review_apply(path, approval["candidate_id"])
                    assert reads == [path]
                else:
                    with pytest.raises(WriteRefusedError, match="sounds different"):
                        service.preview_review_apply(path, approval["candidate_id"])


def test_rename_moves_the_row_without_adopting_an_outside_change(approved: Approval) -> None:
    seeded, service = approved
    source = seeded.source_path
    prior = _row(service, source)
    _outside_edit(source)
    service.update_settings(
        {"path_update_mode": "standardized", "naming_template": "{artist} - {title}.mp3"}
    )
    preview = service.preview_filename_rename([source])
    (change,) = preview["changes"]
    service.execute_filename_rename([source], confirmation_id=preview["confirmation_id"])
    target = Path(change["target"])
    moved = _row(service, target)
    assert moved.id == prior.id and moved.fingerprint == prior.fingerprint
    assert moved.modified_time_ns == target.stat().st_mtime_ns
    assert moved.title == "Other title"
    assert moved.review_state == "required"


@pytest.mark.parametrize("pending", [False, True])
def test_cover_after_an_outside_edit_updates_the_library_through_scan(
    pending: bool, approved: Approval, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = approved
    path = seeded.source_path
    if not pending:
        plan = service.preview_review_apply(path, seeded.candidate_id)
        service.execute_review_apply(
            path, seeded.candidate_id, confirmation_id=plan["confirmation_id"]
        )
    from beatneat.application.file_checks import FileCheckMemory, identity_of
    from beatneat.audio.media import media_audio_payload_digest

    memory = FileCheckMemory(service.session_factory, may_store=True)
    assert memory.remember(
        str(path),
        "audio_payload",
        {"digest": media_audio_payload_digest(path).hex()},
        identity_of(str(path)),
    )
    memory.flush()
    _outside_edit(path)
    reads = _sound(monkeypatch, _PRINT)
    with pytest.raises(ValueError, match="changed since the last scan"):
        _cover(service, path, tmp_path, "green")
    service.scan(selected_files=[path])
    for colour in ("green", "blue"):
        _cover(service, path, tmp_path, colour)
        row = _row(service, path)
        assert row.title == "Other title" and row.artwork_count == 1
        assert (row.size_bytes, row.modified_time_ns) == (
            path.stat().st_size,
            path.stat().st_mtime_ns,
        )
    service.scan(selected_files=[path])
    assert not reads
    if pending:
        # The sound is proven, but the approved title changed outside BeatNeat.
        assert _row(service, path).review_state == "required"
    else:
        assert _row(service, path).identification_state == "identified"


def test_missing_fingerprint_tool_keeps_the_approval_and_explains_setup(
    approved: Approval, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = approved
    path = seeded.source_path
    before = _row(service, path)
    _touch(path)
    original = path.read_bytes()
    service.update_settings({"fingerprint_executable": str(tmp_path / "missing.exe")})
    with pytest.raises(WriteRefusedError) as exc:
        service.preview_review_apply(path, seeded.candidate_id)
    assert "fpcalc" in str(exc.value) and "Settings" in str(exc.value)
    assert "Scan" not in str(exc.value)
    assert _row(service, path) == before
    assert path.read_bytes() == original
    reads = _sound(monkeypatch, _PRINT)
    service.preview_review_apply(path, seeded.candidate_id)
    assert reads == [path]
    assert path.read_bytes() == original


def test_library_fingerprint_can_retry_after_fpcalc_becomes_available(
    approved: Approval, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = approved
    path = seeded.source_path
    _forget_print(service, path)
    original = path.read_bytes()
    service.update_settings({"fingerprint_executable": str(tmp_path / "missing-fpcalc.exe")})
    request = {"paths": [str(path)]}
    service.invoke("library.fingerprint", request)
    blocked = _row(service, path)
    assert blocked.fingerprint_state == "blocked" and blocked.fingerprint is None
    assert path.read_bytes() == original

    reads = _sound(monkeypatch, _PRINT)
    service.invoke("library.fingerprint", request)
    assert reads == [path]
    ready = _row(service, path)
    assert ready.fingerprint_state == "ready" and ready.fingerprint == _PRINT
    assert path.read_bytes() == original


def _replace(kind: str, path: Path, tmp_path: Path) -> None:
    if kind == "mp2":
        path.write_bytes(_generated_mp2(tmp_path / "Other.mp3", seconds=5).read_bytes())
    elif kind == "riff":
        rf.write_riff_mp3(path, rf.synthetic_frames(80), leading_tag=True, id3v1=True)
    else:
        path.write_bytes(support.tagged(fx.mp3("-q:a", "2", seconds=12, header=kind != "header")))
    _touch(path)


@pytest.mark.parametrize("kind", repair_bench.KINDS)
@pytest.mark.parametrize("cover", [False, True])
@pytest.mark.parametrize("replaced", [False, True])
def test_repair_after_an_outside_edit_never_writes_an_approval_to_another_recording(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, cover: bool, replaced: bool
) -> None:
    with repair_bench.opened(kind, tmp_path, monkeypatch) as bench:
        service, path = bench.service, bench.song
        service.update_settings({"approve_values_without_research": True, "embed_artwork": True})
        _sound(monkeypatch, _PRINT)
        service.invoke("library.fingerprint", {"paths": [str(path)]})
        approval = service.invoke(
            "review.approve_values",
            {
                "path": str(path),
                "title": "Title",
                "artist": "Artist",
                "album": "Album",
                "evidence_note": "Listened",
            },
        )
        if replaced:
            _replace(kind, path, tmp_path)
        else:
            _outside_edit(path)
        reads = _sound(monkeypatch, _OTHER if replaced else _PRINT)
        if cover:
            if kind == "mp2":
                # The cover writer refuses Layer II under an MP3 name. Check that
                # refusal, then exercise the Library transition independently.
                original = path.read_bytes()
                with pytest.raises(ValueError, match="before commit"):
                    _legacy_cover(service, path, tmp_path, "blue")
                assert path.read_bytes() == original
                stat = path.stat()
                with service.session_factory.begin() as session:
                    InventoryRepository(session).project_artwork_source_identity(
                        path=path,
                        size_bytes=stat.st_size,
                        modified_time_ns=stat.st_mtime_ns,
                        previous=(stat.st_size, stat.st_mtime_ns),
                        status=inspect_media(path).status,
                        inspection=inspect_media(path),
                    )
            else:
                _legacy_cover(service, path, tmp_path, "blue")
            assert _row(service, path).recording_check_pending
        before = path.read_bytes()
        reads.clear()
        result = bench.repair()
        assert result["state"] in {"REPAIRED", "CONVERTED"}, result
        row = _row(service, path)
        # Standalone Layer II conversion reopens an approval across the
        # recording gap, even if the scan finds a matching fingerprint.
        waits = cover and not replaced and kind != "mp2"
        if kind == "mp2" and cover and not replaced:
            assert path in reads and row.fingerprint == _PRINT
            assert row.review_state == "required"
        assert (row.review_state == "approved") == waits
        assert row.recording_check_pending == (cover or replaced)
        assert row.modified_time_ns == path.stat().st_mtime_ns
        if waits:
            _sound(monkeypatch, _OTHER)
            with pytest.raises(WriteRefusedError, match=r"sounds different|different recording"):
                service.preview_review_apply(path, approval["candidate_id"])
            _sound(monkeypatch, _PRINT)
            service.preview_review_apply(path, approval["candidate_id"])
        for _ in range(0 if waits else 2):
            with pytest.raises(ValueError, match=r"[Aa]pprove") as blocked:
                service.preview_review_apply(path, approval["candidate_id"])
            if kind in {"trim", "header"} and not cover:
                expected = "trimmed" if kind == "trim" else "repaired"
                assert f"changed outside BeatNeat and was then {expected}" in str(blocked.value)
        assert bench.undo()["state"] == "UNDONE"
        assert path.read_bytes() == before
        restored = _row(service, path)
        # A conversion that ended the approval doesn't give it back over an outside edit.
        if kind in {"mp2", "riff"} and not waits:
            assert restored.review_state != "approved"
            assert restored.recording_check_pending == (cover or replaced)
            with pytest.raises(ValueError, match=r"[Aa]pprove"):
                service.preview_review_apply(path, approval["candidate_id"])
        else:
            assert restored.recording_check_pending == cover
            assert restored.fingerprint == _PRINT
            if replaced:
                with pytest.raises(
                    WriteRefusedError, match=r"sounds different|different recording"
                ):
                    service.preview_review_apply(path, approval["candidate_id"])
            else:
                service.preview_review_apply(path, approval["candidate_id"])


@pytest.mark.parametrize("direct", [True, False])
def test_full_auto_does_not_fall_back_to_a_cover_for_another_recording(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, direct: bool
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-combined-replacement")
    source = seeded.source_path
    original = source.read_bytes()
    with closing(combined._service(seeded, monkeypatch)) as service:
        record = _row(service, source)
        with service.session_factory.begin() as session:
            model = session.get(InventoryRecordModel, record.id)
            assert model is not None
            model.fingerprint = _PRINT
            model.fingerprint_duration_seconds = 52.0
        reads = _sound(monkeypatch, _OTHER)
        preview = service._preview_artwork_embed

        def replace_before_confirmation(*args: Any, **kwargs: Any) -> dict[str, Any]:
            # The confirmation binds the changed file, but the approval predates it.
            _touch(source)
            return preview(*args, **kwargs)

        monkeypatch.setattr(service, "_preview_artwork_embed", replace_before_confirmation)
        if direct:
            combined._settings(service, seeded)
            candidate = seeded.candidate_id
            service.approve(source, candidate)
            service.discover_artwork(source, candidate)
            options = {"image_id": 7, "provider_key": "coverartarchive"}
            with pytest.raises(ValueError, match="changed since the last scan"):
                service._preview_artwork_embed(source, candidate, scope_paths=(source,), **options)
            # A plan from before the preview guard still has to pass the execution guard.
            plan = service._build_artwork_plan(source, candidate, scope_paths=(source,), **options)
            with pytest.raises(_FullAutoExpectedOutcome) as stopped:
                service._execute_full_auto_single_rewrite(
                    source,
                    candidate,
                    plan,
                    naming_template=combined._TEMPLATE,
                    path_update_mode="standardized",
                )
            assert stopped.value.outcome == "write_refused"
        else:
            result = combined._run_full_auto(service, seeded, [], monkeypatch)
            (item,) = result["items"]
            assert item["outcome"] == "write_refused", item
            assert item["write_refusal"]["reason"] == "source_changed"
        assert reads == [source]
        assert not combined._file_events(service) and not combined._artwork_event_count(service)
        assert source.read_bytes() == original


def test_repair_snapshot_with_or_without_approval_evidence() -> None:
    current = {"recorded_snapshot": [10, 20], "size_bytes": 10, "modified_time_ns": 20}
    assert up_to_date({})
    assert up_to_date(current)
    assert not up_to_date({**current, "size_bytes": 11})
    for values in (None, {}, {"unresolved_reason": "Needs research"}):
        assert up_to_date({**current, "library_before": {"values": values}})
    for reason in RECORDING_CHECK_REASONS:
        before = {"values": {"unresolved_reason": reason}}
        assert not up_to_date({**current, "library_before": before})


def _forget_print(service: AutomationService, path: Path) -> None:
    record = _row(service, path)
    with service.session_factory.begin() as session:
        model = session.get(InventoryRecordModel, record.id)
        assert model is not None
        model.fingerprint = None
        model.fingerprint_duration_seconds = None
        model.fingerprint_state = "not_started"
        model.current_fingerprint_id = None


@pytest.mark.parametrize("withdraw", [False, True], ids=["first", "withdrawn"])
@pytest.mark.parametrize("route", ["all", "automatic", "person"])
def test_proposals_still_need_a_recording_check_after_a_cover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, withdraw: bool, route: str
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-proposal")
    source, candidate = seeded.source_path, seeded.candidate_id
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"backup_directory": str(seeded.backup_directory)})
        with service.session_factory.begin() as session:
            row = session.get(InventoryRecordModel, _row(service, source).id)
            assert row is not None
            row.fingerprint, row.fingerprint_duration_seconds = _PRINT, 52.0
        if withdraw:
            assert "recording_accepted" not in service.approve(source, candidate)
        else:
            with service.session_factory() as session:
                assert IdentificationReviewRepository(session).get_latest_decision(source) is None
        _outside_edit(source)
        _legacy_cover(service, source, tmp_path, "blue")
        reads = _sound(monkeypatch, _OTHER)
        if withdraw:
            assert service.invoke("review.unapprove", {"path": str(source)})["withdrawn"]
        assert _row(service, source).recording_check_pending
        service.scan(selected_files=[source])
        before = source.read_bytes()
        # Several at once and Full Auto take only songs without a warning (0.9.10).
        if route == "all":
            assert service.invoke("review.approve_all", {})["approved"] == 0
        elif route == "automatic":
            with pytest.raises(_FullAutoExpectedOutcome) as held:
                service.approve(source, candidate, decision_origin="full_auto")
            assert held.value.requires_attention and "outside BeatNeat" in held.value.message
        else:
            approval = service.approve(source, candidate)
            assert not approval["renewed"] and approval["recording_accepted"] is True
            if not withdraw:
                assert "proposal" in approval["message"] and "earlier" not in approval["message"]
                assert "its sound differs" in approval["message"]
            assert not _row(service, source).recording_check_pending
            assert _row(service, source).fingerprint == _OTHER
            service.preview_review_apply(source, candidate)
            assert service.unapprove(source)["withdrawn"]
            assert not _row(service, source).recording_check_pending
            assert reads == [source]
            return
        assert not reads and _row(service, source).recording_check_pending
        assert _row(service, source).review_state == "required"
        with pytest.raises(ValueError, match="Approve this exact Review proposal"):
            service.preview_review_apply(source, candidate)
        assert not reads and source.read_bytes() == before
        assert _row(service, source).fingerprint == _PRINT


@pytest.mark.parametrize("accepted", [True, False])
def test_cover_undo_preserves_only_an_outstanding_check(
    approved: Approval, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, accepted: bool
) -> None:
    seeded, service = approved
    source, candidate = seeded.source_path, seeded.candidate_id
    _outside_edit(source)
    before = source.read_bytes()
    receipt = _legacy_cover(service, source, tmp_path, "blue")
    reads = _sound(monkeypatch, _OTHER)
    if accepted:
        service.approve(source, candidate)
    assert service.unapprove(source)["withdrawn"]
    service.undo_artwork(receipt["undo"]["operation_ids"][0])
    assert source.read_bytes() == before
    assert _row(service, source).recording_check_pending == (not accepted)
    # A song that still needs the check is left to the person.
    assert service.approve_all()["approved"] == int(accepted)
    if accepted:
        service.preview_review_apply(source, candidate)
    else:
        with pytest.raises(ValueError, match="Approve this exact Review proposal"):
            service.preview_review_apply(source, candidate)
    assert reads == ([source] if accepted else [])


@pytest.mark.parametrize("kind", ["candidate", "values"])
def test_replaying_a_standing_decision_cannot_accept_a_later_replacement(
    approved: Approval, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    seeded, service = approved
    source = seeded.source_path
    choice = {"release_id": _RELEASE_ID} if kind == "candidate" else {"values": {"title": "A"}}
    recorded = service.invoke(
        "review.decisions.record",
        {"path": str(source), "kind": kind, "note": "I listened to A.", **choice},
    )
    assert recorded["materialized"]["action"] == "approved"
    _outside_edit(source)
    _legacy_cover(service, source, tmp_path, "blue")
    assert service.unapprove(source)["withdrawn"]
    reads = _sound(monkeypatch, _OTHER)
    (action,) = service.invoke("review.decisions.reconcile", {"paths": [str(source)]})["items"]
    # The words are kept, but a song with a warning is approved by the person alone.
    assert action["action"] == "not_approved" and "Check the recording" in action["message"]
    assert not reads and _row(service, source).recording_check_pending
    assert _row(service, source).review_state == "required"


@pytest.mark.parametrize("kind", ["candidate", "values"])
def test_standing_approval_names_and_keeps_the_new_recording(
    approved: Approval, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    seeded, service = approved
    source = seeded.source_path
    _outside_edit(source)
    _legacy_cover(service, source, tmp_path, "blue")
    reads = _sound(monkeypatch, _OTHER)
    choice = {"release_id": _RELEASE_ID} if kind == "candidate" else {"values": {"title": "B"}}
    recorded = service.invoke(
        "review.decisions.record",
        {"path": str(source), "kind": kind, "note": "I listened to B.", **choice},
    )
    approval = recorded["materialized"]["approval"]
    for reply in (recorded, approval):
        assert reply["recording_accepted"] is True
        assert "sound changed" in reply["message"]
        assert "accepts the file as it is now" in reply["message"]
    assert recorded["decision"]["fit"] == "fits"
    assert not _row(service, source).recording_check_pending
    assert _row(service, source).fingerprint == _OTHER
    (item,) = service.invoke("review.decisions.reconcile", {"paths": [str(source)]})["items"]
    assert item["action"] == "already_approved"
    service.preview_review_apply(source, approval["candidate_id"])
    assert reads == [source]


def test_failed_standing_approval_cannot_clear_a_pending_check(
    approved: Approval, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = approved
    source = seeded.source_path
    _outside_edit(source)
    _legacy_cover(service, source, tmp_path, "blue")
    before = _row(service, source)
    _sound(monkeypatch, _OTHER)

    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise ValueError("The proposal changed.")

    monkeypatch.setattr(IdentificationReviewRepository, "approve_candidates", refuse)
    with pytest.raises(ValueError, match="proposal changed"):
        service.record_reviewer_decision(
            source, kind="candidate", note="I listened to B.", release_id=_RELEASE_ID
        )
    assert _row(service, source) == before
    assert not service.list_reviewer_decisions(paths=[source])["items"]


@pytest.mark.parametrize("sound", [_OTHER, None], ids=["different", "timeout"])
def test_another_cover_preserves_full_auto_attention_and_comparison(
    approved: Approval, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sound: str | None
) -> None:
    seeded, service = approved
    source = seeded.source_path
    _outside_edit(source)
    reads = _sound(monkeypatch, sound)
    for colour in ("blue", "green"):
        _legacy_cover(service, source, tmp_path, colour)
        hold = full_auto_recording_hold(
            service.session_factory, service._settings(), _row(service, source)
        )
        assert hold is not None and hold[1] is (colour == "blue")
    assert reads == ([source] if sound else [source, source])


@pytest.mark.parametrize("values", [False, True])
@pytest.mark.parametrize("fresh", [_OTHER, _PRINT, None], ids=["replacement", "first", "missing"])
def test_only_explicit_approval_can_accept_the_pending_file(
    approved: Approval,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    values: bool,
    fresh: str | None,
) -> None:
    seeded, service = approved
    source, candidate = seeded.source_path, seeded.candidate_id
    if fresh != _OTHER:
        _forget_print(service, source)
    _outside_edit(source)
    _legacy_cover(service, source, tmp_path, "blue")
    _sound(monkeypatch, fresh)
    service.scan(selected_files=[source])
    target = ReviewDecisionTarget(path=source, candidate_id=candidate)
    for options in ({"reuse_unused": True}, {"origin": "full_auto"}):
        with service.session_factory.begin() as session:
            IdentificationReviewRepository(session).renew_approved_candidates((target,), **options)
        assert _row(service, source).recording_check_pending
        with pytest.raises(WriteRefusedError) as failure:
            service.preview_review_apply(source, candidate)
        message = str(failure.value)
        assert "Listen to it and approve it again" in message and "Scan" not in message
        assert ("sounds different" if fresh == _OTHER else "can't be compared") in message
    if values:
        result = service.invoke(
            "review.approve_values",
            {
                "path": str(source),
                "title": "Checked the recording",
                "artist": "Artist",
                "album": "Album",
                "evidence_note": "I listened to it.",
            },
        )
        candidate = result["candidate_id"]
    else:
        result = service.invoke("review.approve", {"path": str(source), "candidate_id": candidate})
        assert result["renewed"] is True
    assert result["recording_accepted"] is True
    assert "accepts the file as it is now" in result["message"]
    assert ("sound changed" in result["message"]) == (fresh == _OTHER)
    current = _row(service, source)
    assert not current.recording_check_pending
    assert current.fingerprint == fresh
    assert (current.fingerprint_state == "ready") == bool(fresh)
    reads = _sound(monkeypatch, _PRINT)
    preview = service.preview_review_apply(source, candidate)
    receipt = service.execute_review_apply(
        source, candidate, confirmation_id=preview["confirmation_id"]
    )
    assert not reads
    assert _row(service, source).review_state != "approved"
    service.undo_review_apply(receipt["operation_id"])
    assert not _row(service, source).recording_check_pending


@pytest.mark.parametrize("sound", [_OTHER, None], ids=["replacement", "unmeasurable"])
def test_new_approval_preserves_past_research_and_withdrawal_does_not_revive_the_mark(
    approved: Approval, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sound: str | None
) -> None:
    seeded, service = approved
    source = seeded.source_path
    _outside_edit(source)
    _legacy_cover(service, source, tmp_path, "blue")
    before = _row(service, source)
    with service.session_factory() as session:
        row = session.get(InventoryRecordModel, before.id)
        assert row is not None and row.current_identification_run_id
        previous = session.get(IdentificationRunModel, row.current_identification_run_id)
        assert previous is not None
        original = previous.id, previous.fingerprint_id
    _sound(monkeypatch, sound)
    service.approve(source, seeded.candidate_id)
    with service.session_factory.begin() as session:
        previous = session.get(IdentificationRunModel, original[0])
        assert previous is not None and previous.fingerprint_id == original[1]
        work = IdentificationWorkRepository(session)
        assert not work.identification_run_is_current(previous.id)
        assert IdentificationReviewRepository(session).withdraw_approval(source)
    assert not _row(service, source).recording_check_pending
    with service.session_factory.begin() as session:
        work = IdentificationWorkRepository(session)
        run = work.begin_identification_run(
            inventory_record_id=before.id,
            resolver_version="test",
            scoring_policy_version="test",
            now=datetime.now(UTC),
        )
        assert run.fingerprint_id != original[1]
        linked = session.get(FingerprintModel, run.fingerprint_id)
        assert linked is not None
        if sound:
            assert linked.fingerprint_payload == sound
        else:
            assert linked.algorithm != "chromaprint"
        assert not IdentificationReviewRepository(session).list_current_candidates(source, limit=5)


@pytest.mark.parametrize(
    "case", ["different", "unmeasured", "failed", "damaged", "unmarked", "recovering"]
)
def test_full_auto_leaves_a_pending_song_for_review_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-repeat")
    source = seeded.source_path
    with closing(combined._service(seeded, monkeypatch)) as service:
        combined._settings(service, seeded)
        service.approve(source, seeded.candidate_id)
        if case == "different":
            record = _row(service, source)
            with service.session_factory.begin() as session:
                model = session.get(InventoryRecordModel, record.id)
                assert model is not None
                model.fingerprint = _PRINT
                model.fingerprint_duration_seconds = 52.0
        else:
            _forget_print(service, source)
        if case != "unmarked":
            _outside_edit(source)
        _legacy_cover(service, source, tmp_path, "blue")
        record = _row(service, source)
        assert record.recording_check_pending == (case != "unmarked")
        if case == "recovering":
            monkeypatch.setattr(
                "beatneat.automation.service.recovery_holds",
                lambda _factory: frozenset({normalize_path(source)}),
            )
        if case in {"failed", "damaged", "unmarked", "recovering"}:
            with service.session_factory.begin() as session:
                model = session.get(InventoryRecordModel, record.id)
                assert model is not None
                model.fingerprint_state = "failed"
                if case == "damaged":
                    model.audio_integrity_version = AUDIT_VERSION
                    model.audio_integrity_state = "fail"
                    model.audio_integrity_findings = (
                        '[{"code":"mpeg_header_missing","severity":"fail","message":"No header."}]'
                    )
        before = source.read_bytes()
        reads = _sound(monkeypatch, _OTHER)
        review = service._review_queue_item(source)
        assert review is not None
        selected = replace(review, review_state="approved", reason="Approved by the listener.")
        monkeypatch.setattr(service, "process_library", lambda *_a, **_kw: {"requested": 1})
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (selected, False))
        for first in (True, False):
            preview = service.preview_full_auto([source])
            result = service.execute_full_auto([source], confirmation_id=preview["confirmation_id"])
            (item,) = result["items"]
            assert source.read_bytes() == before
            if case in {"damaged", "unmarked", "recovering"}:
                assert item["outcome"] == "source_recovery_required"
                assert item["requires_attention"]
                health = item["recovery_classification"]
                assert health["damaged_source"] == (case == "damaged")
                assert "fingerprint failed" in health["signals"]
                assert "Listen to it" not in item["outcome_reason"]
                assert not reads
                return
            assert item["outcome"] == "write_refused"
            assert item["requires_attention"] is first
            assert "Listen to it and approve it again" in item["outcome_reason"]
            assert _row(service, source).recording_check_pending
            service.scan(selected_files=[source])
        assert reads == ([source] if case == "different" else [])


@pytest.mark.parametrize("initial", ["approved", "proposed"])
@pytest.mark.parametrize("later", [_PRINT, _OTHER], ids=["same", "different"])
def test_full_auto_retries_an_inconclusive_comparison_once_per_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, later: str, initial: str
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-timeout")
    source = seeded.source_path
    with closing(combined._service(seeded, monkeypatch)) as service:
        combined._settings(service, seeded)
        review = service._review_queue_item(source)
        assert review is not None
        if initial == "approved":
            service.approve(source, seeded.candidate_id)
        with service.session_factory.begin() as session:
            row = session.get(InventoryRecordModel, _row(service, source).id)
            assert row is not None
            row.fingerprint = _PRINT
            row.fingerprint_duration_seconds = 52.0
        _outside_edit(source)
        _legacy_cover(service, source, tmp_path, "blue")
        before = source.read_bytes()
        selected = replace(
            review,
            review_state="approved" if initial == "approved" else "required",
            reason="High-confidence provider evidence agrees with the explicit filename.",
        )
        monkeypatch.setattr(service, "process_library", lambda *_a, **_kw: {"requested": 1})
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (selected, False))
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_kw: None)
        for attempt, sound in enumerate((None, None, later, later)):
            reads = _sound(monkeypatch, sound)
            preview = service.preview_full_auto([source])
            result = service.execute_full_auto([source], confirmation_id=preview["confirmation_id"])
            (item,) = result["items"]
            # A measured difference is remembered. A timeout only remembers the warning.
            assert reads == ([source] if attempt < 3 else [])
            if sound == _PRINT:
                assert item["outcome"] == "applied", item
                assert not _row(service, Path(item["target_path"])).recording_check_pending
                return
            assert source.read_bytes() == before
            assert item["outcome"] == "write_refused"
            assert item["requires_attention"] is (attempt == 0)
            reason = "can't be compared" if sound is None else "sounds different"
            assert reason in item["outcome_reason"]
            assert _row(service, source).recording_check_pending
            service.scan(selected_files=[source])
