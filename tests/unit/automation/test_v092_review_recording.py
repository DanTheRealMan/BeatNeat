"""An approval belongs to the recording, even before the next scan."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from random import Random
from shutil import which

import pytest
from mutagen.apev2 import BINARY, APEv2, APEValue
from mutagen.id3 import ID3, TIT2
from tests.unit.audio import duration_header_fixtures as dh
from tests.unit.audio import trim_fixtures as fx
from tests.unit.automation import audio_trim_support as support
from tests.unit.automation.test_v0861_repair_on_apply import _second_track, _seeded

from beatneat.application.uat_seed import UatSeedResult
from beatneat.application.write_readiness import WriteRefusal, WriteRefusedError
from beatneat.audio.fingerprint import (
    ChromaprintAdapter,
    FingerprintAvailability,
    FingerprintGenerationError,
    FingerprintResult,
)
from beatneat.audio.media import inspect_media
from beatneat.automation.service import AutomationService
from beatneat.db.decode_verify_repository import DecodeVerifyStore, VerificationEntry
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRecord, InventoryRepository
from beatneat.db.writer_lease import WriterLease
from beatneat.domain.chromaprint import compress_fingerprint
from beatneat.domain.decode_verify import DecodeMeasurement, verdict

_ADVICE = "Scan it, then check it again."
_random = Random(1133)
_ITEMS = [_random.getrandbits(32) for _ in range(400)]
_PRINT = compress_fingerprint(_ITEMS)
_OTHER = compress_fingerprint([x ^ 0xFFFFFFFF for x in _ITEMS])

type Approval = tuple[UatSeedResult, AutomationService]


@pytest.fixture
def approved(tmp_path: Path) -> Iterator[Approval]:
    seeded, service = _seeded(tmp_path, "recording", path_update_mode="keep_current")
    with closing(service):
        with service.session_factory.begin() as session:
            record = InventoryRepository(session).get_by_path(seeded.source_path)
            assert record is not None
            row = session.get(InventoryRecordModel, record.id)
            assert row is not None
            row.fingerprint = _PRINT
            row.fingerprint_duration_seconds = 52.0
        yield seeded, service


@contextmanager
def _writing(service: AutomationService) -> Iterator[None]:
    lease = WriterLease(service.engine, kind="desktop", heartbeat_seconds=3600)
    assert lease.start()
    try:
        yield
    finally:
        lease.stop()


def _row(service: AutomationService, path: Path) -> InventoryRecord:
    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    assert record is not None
    return record


def _touch(path: Path) -> None:
    before = path.stat()
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns + 7_000_000_000))


def _sound(
    monkeypatch: pytest.MonkeyPatch, payload: str | None, duration: float = 52.0
) -> list[Path]:
    reads: list[Path] = []

    def sound(_adapter: ChromaprintAdapter, path: Path) -> FingerprintResult:
        reads.append(path)
        if payload is None:
            raise FingerprintGenerationError("fpcalc failed")
        return FingerprintResult(payload, duration)

    # library.fingerprint checks availability before asking for the test recording.
    ready = FingerprintAvailability(available=True, executable="fpcalc", reason="")
    monkeypatch.setattr(ChromaprintAdapter, "availability", lambda _adapter: ready)
    monkeypatch.setattr(ChromaprintAdapter, "fingerprint", sound)
    return reads


@pytest.mark.parametrize("source", [r"C:\private\Album\One.mp3", "/private/Album/One.mp3"])
def test_recording_refusal_names_only_the_file_in_its_message(source: str) -> None:
    refusal = WriteRefusal("source_changed", "This song changed.")
    error = WriteRefusedError(Path(source), refusal)
    for message in (str(error), error.document()["message"]):
        assert message.count("One.mp3") == 1 and "private" not in message
    assert error.document()["path"] == str(Path(source))


def test_unchanged_needs_no_fingerprint(
    approved: Approval, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = approved
    reads = _sound(monkeypatch, None)
    plan = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    service.execute_review_apply(
        seeded.source_path, seeded.candidate_id, confirmation_id=plan["confirmation_id"]
    )
    assert not reads


@pytest.mark.skipif(os.name != "nt", reason="Windows file sharing")
def test_open_writer_calls_for_closing_the_program_and_retrying(
    approved: Approval, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = approved
    path = seeded.source_path
    before = _row(service, path)
    _touch(path)
    reads = _sound(monkeypatch, _PRINT)
    with path.open("r+b"), pytest.raises(WriteRefusedError) as error:
        service.preview_review_apply(path, seeded.candidate_id)
    assert "Close that program" in str(error.value)
    assert "Scan" not in str(error.value)
    assert not reads and _row(service, path) == before
    service.preview_review_apply(path, seeded.candidate_id)
    assert reads == [path]


@pytest.mark.skipif(
    not dh.has_lame() or which("fpcalc") is None,
    reason="requires local fpcalc and ffmpeg with libmp3lame",
)
@pytest.mark.parametrize(
    "edit, header, seconds",
    [
        ("id3v1", False, 20),
        ("gain", False, 20),
        ("cover", False, 20),
        ("cover", True, 60),
        ("cover", True, 121),
        ("shorter", False, 130),
        ("prefix", True, 150),
    ],
)
def test_trailing_mp3_tags_do_not_change_the_approved_recording(
    tmp_path: Path, edit: str, header: bool, seconds: int
) -> None:
    song = tmp_path / "Music" / "Album" / "Song.mp3"
    song.parent.mkdir(parents=True)
    options = ("-b:a", "128k") if edit in ("shorter", "prefix") else ("-q:a", "2")
    song.write_bytes(support.tagged(fx.mp3(*options, seconds=seconds, header=header)))
    with closing(support.open_library(tmp_path)) as service:
        service.update_settings(
            {"approve_values_without_research": True, "fingerprint_executable": which("fpcalc")}
        )
        service.invoke("library.fingerprint", {"paths": [str(song)]})
        before = _row(service, song)
        assert before.fingerprint
        approval = service.invoke(
            "review.approve_values",
            {
                "path": str(song),
                "evidence_note": "Listened before adding tags",
                "title": "Approved Title",
                "artist": "Approved Artist",
                "album": "Approved Album",
            },
        )
        if edit == "prefix":
            # Both copies yield all 948 items of fpcalc's first 120 seconds.
            song.write_bytes(support.tagged(fx.mp3(*options, seconds=119.99)))
            adapter = ChromaprintAdapter()
            adapter.measure_duration = True
            fresh = adapter.fingerprint(song)
            assert fresh.duration_seconds == pytest.approx(119.99)
            assert fresh.fingerprint == before.fingerprint
            with pytest.raises(WriteRefusedError, match="different recording"):
                service.preview_review_apply(song, approval["candidate_id"])
            assert _row(service, song).size_bytes == before.size_bytes
            return
        if edit == "shorter":
            # Same 120-second prefix. Replace eight seconds of music by a tag
            # with the same byte count, so a size-based estimate stays unchanged.
            shortened = support.tagged(fx.mp3(*options, seconds=122, header=False))
            tags = APEv2()
            tags["Cover Art (Front)"] = APEValue(b"x", BINARY)
            song.write_bytes(shortened)
            tags.save(song)
            padding = before.size_bytes - song.stat().st_size
            tags["Cover Art (Front)"] = APEValue(b"x" * (padding + 1), BINARY)
            tags.save(song)
            assert song.stat().st_size == before.size_bytes
            _touch(song)
            assert ChromaprintAdapter().fingerprint(song).fingerprint == before.fingerprint
            with pytest.raises(WriteRefusedError, match="different recording"):
                service.preview_review_apply(song, approval["candidate_id"])
            return
        if edit == "id3v1":
            ID3(song).save(song, v1=2)
        else:
            tags = APEv2()
            if edit == "gain":
                tags["MP3GAIN_MINMAX"] = "100,200"
                tags["REPLAYGAIN_TRACK_GAIN"] = "-7.1 dB"
            else:
                image = (
                    b"cover.jpg\0\xff\xd8\xff\xe0" + Random(1135).randbytes(1_500_000) + b"\xff\xd9"
                )
                tags["Cover Art (Front)"] = APEValue(image, BINARY)
            tags.save(song)
        _touch(song)
        current = song.read_bytes()
        with _writing(service):
            service.preview_review_apply(song, approval["candidate_id"])
        after = _row(service, song)
        assert after.fingerprint == before.fingerprint
        assert after.fingerprint_duration_seconds == before.fingerprint_duration_seconds
        assert after.size_bytes == len(current) and song.read_bytes() == current


@pytest.mark.parametrize("length", ["duration_seconds", "header_duration_seconds", "decode"])
def test_long_recording_can_match_another_approved_length(
    approved: Approval, monkeypatch: pytest.MonkeyPatch, length: str
) -> None:
    seeded, service = approved
    path = seeded.source_path
    before = _row(service, path)
    if length == "decode":
        result = DecodeMeasurement(status="decoded", decoded_seconds=150.0)
        entry = VerificationEntry(
            str(path),
            before.size_bytes,
            before.modified_time_ns,
            result,
            verdict(result, "standard"),
            "standard",
        )
        assert DecodeVerifyStore(service.session_factory).put_many([entry]) == 1
    else:
        with service.session_factory.begin() as session:
            row = session.get(InventoryRecordModel, before.id)
            assert row is not None
            setattr(row, length, 150.0)
    _touch(path)
    _sound(monkeypatch, _PRINT, 149.5)
    service.preview_review_apply(path, seeded.candidate_id)
    _touch(path)
    _sound(monkeypatch, _PRINT, 147.75)
    with pytest.raises(WriteRefusedError, match="different recording"):
        service.preview_review_apply(path, seeded.candidate_id)


@pytest.mark.parametrize("sound", [_OTHER, None, "", "not-a-print"])
def test_changed_time_refuses_another_or_unknown_recording(
    approved: Approval, monkeypatch: pytest.MonkeyPatch, sound: str | None
) -> None:
    seeded, service = approved
    path = seeded.source_path
    prior = _row(service, path)
    _touch(path)
    reads = _sound(monkeypatch, sound)
    with pytest.raises(WriteRefusedError, match=_ADVICE) as error:
        service.preview_review_apply(path, seeded.candidate_id)
    assert error.value.document()["reason"] == "source_changed"
    for message in (str(error.value), error.value.document()["message"]):
        assert path.name in message and str(path.parent) not in message
    if sound == _OTHER:
        assert "This file holds a different recording than the one you approved." in str(
            error.value
        )
    assert reads == [path]
    assert _row(service, path) == prior


def test_changed_size_alone_without_a_stored_print(
    approved: Approval, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = approved
    path, candidate = _second_track(service, seeded, "Other.mp3", "Other")
    old = path.stat()
    path.write_bytes(path.read_bytes() + b"changed")
    os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
    reads = _sound(monkeypatch, _PRINT)
    with pytest.raises(WriteRefusedError, match=_ADVICE):
        service.preview_review_apply(path, candidate)
    assert not reads


def test_external_now_change_requires_fresh_approval_before_planning(
    approved: Approval,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seeded, service = approved
    path = seeded.source_path
    tags = ID3(path)
    tags.setall("TIT2", [TIT2(encoding=3, text=["Outside title"])])
    tags.save(path)
    _touch(path)
    reads = _sound(monkeypatch, _PRINT)
    with _writing(service), pytest.raises(WriteRefusedError, match="values under Now changed"):
        service.preview_review_apply(path, seeded.candidate_id)
    assert reads == [path]
    row = _row(service, path)
    assert row.title == "Outside title"
    assert (row.size_bytes, row.modified_time_ns) == (path.stat().st_size, path.stat().st_mtime_ns)
    assert row.review_state == "required"


def test_a_swap_during_fpcalc_cannot_refresh_the_row(
    approved: Approval,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seeded, service = approved
    path = seeded.source_path
    before = _row(service, path)
    _touch(path)

    def swap(_adapter: ChromaprintAdapter, path: Path) -> FingerprintResult:
        old = path.stat()
        data = path.read_bytes()
        path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
        return FingerprintResult(_PRINT, 52.0)

    monkeypatch.setattr(ChromaprintAdapter, "fingerprint", swap)
    with pytest.raises(WriteRefusedError, match=_ADVICE):
        service.preview_review_apply(path, seeded.candidate_id)
    assert _row(service, path) == before


def test_execute_checks_the_sound_again(
    approved: Approval, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = approved
    path = seeded.source_path
    plan = service.preview_review_apply(path, seeded.candidate_id)
    _touch(path)
    reads = _sound(monkeypatch, _OTHER)
    original = path.read_bytes()
    with pytest.raises(WriteRefusedError, match=_ADVICE):
        service.execute_review_apply(
            path, seeded.candidate_id, confirmation_id=plan["confirmation_id"]
        )
    assert reads == [path]
    assert path.read_bytes() == original


def _batch(approved: Approval) -> list[dict[str, str]]:
    seeded, service = approved
    batch = [{"path": str(seeded.source_path), "candidate_id": seeded.candidate_id}]
    for title in ("Second", "Third"):
        path, candidate = _second_track(service, seeded, title + ".mp3", title)
        batch.append({"path": str(path), "candidate_id": candidate})
    return batch


def test_bulk_lists_only_the_replacement_and_writes_the_rest(
    approved: Approval,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seeded, service = approved
    batch = _batch(approved)
    path = seeded.source_path
    _touch(path)
    original = path.read_bytes()
    reads = _sound(monkeypatch, _OTHER)
    plan = service.preview_bulk_review_apply(batch)
    (refused,) = plan["refused"]
    assert refused["path"] == str(path) and refused["reason"] == "source_changed"
    assert _ADVICE in refused["message"]
    assert path.name in refused["message"] and str(path.parent) not in refused["message"]
    result = service.execute_bulk_review_apply(batch, confirmation_id=plan["confirmation_id"])
    assert reads == [path, path]
    assert result["refused"] == [refused]
    assert path.read_bytes() == original
    assert [inspect_media(Path(i["path"])).metadata.title for i in batch[1:]] == ["Second", "Third"]


def test_bulk_skips_a_changed_recording_and_only_writes_confirmed_independent_tags(
    approved: Approval,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seeded, service = approved
    batch = _batch(approved)
    plan = service.preview_bulk_review_apply(batch)
    _touch(seeded.source_path)
    reads = _sound(monkeypatch, _OTHER)
    originals = [Path(i["path"]).read_bytes() for i in batch]
    result = service.execute_bulk_review_apply(batch, confirmation_id=plan["confirmation_id"])
    (refused,) = result["refused"]
    assert refused["path"] == str(seeded.source_path) and refused["reason"] == "source_changed"
    assert seeded.source_path not in reads
    assert seeded.source_path.read_bytes() == originals[0]
    assert [inspect_media(Path(i["path"])).metadata.title for i in batch[1:]] == ["Second", "Third"]


def test_bulk_names_each_refusal_and_summarizes_the_changed_selection(
    approved: Approval, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = approved
    batch = _batch(approved)
    last, candidate = _second_track(service, seeded, "Last.mp3", "Last")
    batch.append({"path": str(last), "candidate_id": candidate})
    plan = service.preview_bulk_review_apply(batch)
    paths = [Path(item["path"]) for item in batch]
    originals = [path.read_bytes() for path in paths]
    _sound(monkeypatch, _OTHER)
    for path in paths[:2]:
        _touch(path)
    refused = service.preview_bulk_review_apply(batch)["refused"]
    assert [item["path"] for item in refused] == list(map(str, paths[:2]))
    for path, item in zip(paths[:2], refused, strict=True):
        assert item["reason"] == "source_changed"
        assert path.name in item["message"] and str(path.parent) not in item["message"]
    result = service.execute_bulk_review_apply(batch, confirmation_id=plan["confirmation_id"])
    assert result["refused_count"] == 2
    assert [row["path"] for row in result["refused"]] == list(map(str, paths[:2]))
    assert [path.read_bytes() for path in paths[:2]] == originals[:2]
    assert [inspect_media(path).metadata.title for path in paths[2:]] == ["Third", "Last"]


def test_desktop_recheck_counts_only_songs_that_changed_after_confirmation(
    approved: Approval, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.metadata_mutation import MetadataMutationError
    from beatneat.application.review_recording import recheck_confirmed_recordings

    _seeded, service = approved
    batch = _batch(approved)
    manifests = []
    build = service._build_file_manifest

    def capture(**kwargs):
        resolved = build(**kwargs)
        manifests.append(resolved.manifest)
        return resolved

    monkeypatch.setattr(service, "_build_file_manifest", capture)
    service.preview_bulk_review_apply(batch)
    paths = [Path(item["path"]) for item in batch]
    for path in paths[1:]:
        _touch(path)
    with pytest.raises(MetadataMutationError) as refused:
        recheck_confirmed_recordings(service.session_factory, service._settings(), tuple(manifests))
    detail = str(refused.value)
    assert paths[1].name in detail and "1 more" in detail
    assert _ADVICE in detail
    assert paths[0].name not in detail and paths[2].name not in detail


def test_mixed_bulk_refusals_keep_the_first_code_and_its_reason(
    approved: Approval, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.over_long_paths import KeptPathRefused

    seeded, service = approved
    batch = _batch(approved)
    build = service._build_file_manifest

    def mixed(**kwargs):
        if kwargs["path"] == seeded.source_path:
            raise WriteRefusedError(
                seeded.source_path, WriteRefusal("not_writable_path", "Shorten the file name.")
            )
        return build(**kwargs)

    monkeypatch.setattr(service, "_build_file_manifest", mixed)
    for selection in batch[1:]:
        _touch(Path(selection["path"]))
    with pytest.raises(KeptPathRefused) as error:
        service.preview_bulk_review_apply(batch)
    assert error.value.reason == "not_writable_path"
    detail = str(error.value)
    assert detail.startswith("Shorten the file name.")
    assert "Second.mp3" in detail and "1 more" in detail and _ADVICE in detail


def test_scanning_first_still_invalidates_approval(approved: Approval) -> None:
    seeded, service = approved
    path = seeded.source_path
    _touch(path)
    service.scan(roots=[path.parent])
    with pytest.raises(ValueError, match="Approve this exact"):
        service.preview_review_apply(path, seeded.candidate_id)


def test_successive_tail_cuts_do_not_move_the_baseline(
    approved: Approval,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seeded, service = approved
    path = seeded.source_path
    for seconds in (1, 2, 3):
        _touch(path)
        reads = _sound(monkeypatch, compress_fingerprint(_ITEMS[: -8 * seconds]), 52.0 - seconds)
        if seconds == 3:
            with pytest.raises(WriteRefusedError, match=_ADVICE):
                service.preview_review_apply(path, seeded.candidate_id)
        else:
            with _writing(service):
                service.preview_review_apply(path, seeded.candidate_id)
        assert reads == [path]
        current = _row(service, path)
        assert current.fingerprint == _PRINT
        assert current.fingerprint_duration_seconds == 52.0
        assert (current.modified_time_ns == path.stat().st_mtime_ns) == (seconds < 3)


@pytest.mark.parametrize("race", ["approval", "snapshot", "fingerprint"])
def test_changed_library_evidence_during_comparison_is_not_overwritten(
    approved: Approval,
    monkeypatch: pytest.MonkeyPatch,
    race: str,
) -> None:
    seeded, service = approved
    path = seeded.source_path
    old = _row(service, path)
    _touch(path)

    def race_with_refresh(_adapter: ChromaprintAdapter, song: Path) -> FingerprintResult:
        from beatneat.db.review_repository import IdentificationReviewRepository

        with service.session_factory.begin() as session:
            row = session.get(InventoryRecordModel, old.id)
            assert row is not None
            if race == "snapshot":
                row.size_bytes += 1
            elif race == "fingerprint":
                row.fingerprint = _OTHER
            else:
                IdentificationReviewRepository(session).reopen_for_reviewer_decision(song)
        return FingerprintResult(_PRINT, 52.0)

    monkeypatch.setattr(ChromaprintAdapter, "fingerprint", race_with_refresh)
    with pytest.raises(WriteRefusedError, match=_ADVICE):
        service.preview_review_apply(path, seeded.candidate_id)
    after = _row(service, path)
    assert after.modified_time_ns == old.modified_time_ns
    assert after.size_bytes == old.size_bytes + int(race == "snapshot")
    assert after.fingerprint == (_OTHER if race == "fingerprint" else _PRINT)
    assert (after.review_state == old.review_state) == (race != "approval")


def test_same_recording_changed_after_preview_still_requires_confirmation(
    approved: Approval,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seeded, service = approved
    path = seeded.source_path
    plan = service.preview_review_apply(path, seeded.candidate_id)
    _touch(path)
    original = path.read_bytes()
    reads = _sound(monkeypatch, _PRINT)
    with pytest.raises(ValueError, match="Preview again"):
        service.execute_review_apply(
            path, seeded.candidate_id, confirmation_id=plan["confirmation_id"]
        )
    assert reads == [path]
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    "operation", ["review.apply.preview", "review.apply.bulk_preview", "review.album.apply.preview"]
)
def test_preview_needs_no_cli_writer_lease_and_mcp_declares_it(
    operation: str,
) -> None:
    from beatneat.automation import interface_map
    from beatneat.automation.service import changes_library

    assert not changes_library(operation)
    tool = interface_map.mcp_tools()[operation.replace(".", "_")]
    assert tool.annotations.read_only_hint is True
    assert tool.annotations.destructive_hint is False


@pytest.mark.skipif(
    not dh.has_lame() or which("fpcalc") is None,
    reason="requires local fpcalc and ffmpeg with libmp3lame",
)
@pytest.mark.parametrize("scan_first", [False, True])
def test_replacement_cannot_receive_another_recordings_approved_title(
    tmp_path: Path, scan_first: bool
) -> None:
    song = support.write_song(tmp_path / "Music" / "Album")
    with closing(support.open_library(tmp_path)) as service:
        service.update_settings(
            {"approve_values_without_research": True, "fingerprint_executable": which("fpcalc")}
        )
        service.invoke("library.fingerprint", {"paths": [str(song)]})
        assert support.record(service, song).fingerprint
        approved = service.invoke(
            "review.approve_values",
            {
                "path": str(song),
                "evidence_note": "Listened to the first recording",
                "title": "Title of A",
                "artist": "Artist of A",
                "album": "Album of A",
            },
        )
        replacement = support.tagged(fx.mp3("-q:a", "4", seconds=7.0))
        song.write_bytes(replacement)
        work = {"path": str(song), "candidate_id": approved["candidate_id"]}
        if scan_first:
            service.scan(roots=[tmp_path / "Music"])
            with pytest.raises(ValueError, match="Approve this exact"):
                service.invoke("review.apply.preview", work)
        else:
            with pytest.raises(WriteRefusedError, match="different recording"):
                service.invoke("review.apply.preview", work)
        assert song.read_bytes() == replacement
        assert inspect_media(song).metadata.title == "Generated Song"
