"""Verified, recoverable WAV/SHN -> FLAC conversion (0.7.42), with an ffmpeg double.

The user's decision: convert WAV and SHN losslessly to FLAC (on by default) and replace the
originals, which go to the recovery folder (on by default). These tests pin the transaction:
the FLAC is promoted only after verification, a failed check never touches the original, a taken
name is reported and never overwritten, replaced originals are byte-identical in recovery, Undo
restores them, and a crash between checkpoints is finished from the journal.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.lossless_conversion_support import FakeCodec, wav_bytes, write_wav

from beatneat.application import lossless_conversion
from beatneat.application.lossless_conversion import (
    RECOVERY_NAMESPACE,
    ConversionProgress,
    ConversionSettings,
    LosslessConversionService,
    RegistrationResult,
    recover_interrupted_conversions,
)
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.lossless_codec import (
    LosslessCodecCancelled,
    LosslessCodecError,
    read_flac_streaminfo,
    read_flac_vorbis_comments,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.lossless_conversion_repository import LosslessConversionEventStore
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.lossless_conversion import staging_path


class Harness:
    def __init__(self, tmp_path: Path) -> None:
        engine = create_database(tmp_path / "inventory.sqlite3")
        self.engine = engine
        self.store = LosslessConversionEventStore(create_session_factory(engine))
        self.media = tmp_path / "media"
        self.media.mkdir()
        self.recovery = tmp_path / "recovery"
        self.codec = FakeCodec()
        self.registered: list[Path] = []
        self.retired: list[Path] = []

    def service(
        self,
        *,
        enabled: bool = True,
        replace: bool = True,
        level: int = 8,
        recovery: bool = True,
    ) -> LosslessConversionService:
        def register(path: Path) -> RegistrationResult:
            self.registered.append(path)
            return RegistrationResult(status="registered", message="ok", inventory_record_id=7)

        return LosslessConversionService(
            store=self.store,
            codec=self.codec,
            settings=ConversionSettings(
                enabled=enabled,
                replace_originals=replace,
                compression_level=level,
                recovery_directory=self.recovery if recovery else None,
            ),
            register=register,
            retire=lambda path, _reason: self.retired.append(path),
        )

    def events(self, operation_id: str) -> list[str]:
        return [event.event_type for event in self.store.events(operation_id)]


@pytest.fixture
def harness(tmp_path: Path) -> Iterator[Harness]:
    value = Harness(tmp_path)
    yield value
    value.engine.dispose()


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _convert(service: LosslessConversionService, *paths: Path) -> dict[str, Any]:
    preview = service.preview(list(paths))
    return service.execute(list(paths), confirmation_id=preview["confirmation_id"])


def test_replace_on_promotes_a_verified_flac_and_moves_the_original_to_recovery(
    harness: Harness,
) -> None:
    source = harness.media / "Song A.wav"
    pcm = write_wav(source, info={"INAM": "Song A", "IART": "Artist", "ITRK": "3/12", "IRTD": "80"})
    (harness.media / "show.txt").write_text("notes", encoding="utf-8")
    (harness.media / "show.md5").write_text("abc *Song A.wav", encoding="utf-8")
    original_sha = _sha(source)
    service = harness.service()

    preview = service.preview([source])
    item = preview["items"][0]
    assert item["status"] == "ready"
    assert item["target_path"] == str(harness.media / "Song A.flac")
    assert item["vorbis_comments"] == {
        "TITLE": "Song A",
        "ARTIST": "Artist",
        "TRACKNUMBER": "3",
        "TRACKTOTAL": "12",
    }
    assert item["unmapped_info_tags"] == {"IRTD": "80"}
    assert item["sidecars"] == ["show.md5", "show.txt"]
    assert preview["recovery_root"] == str(harness.recovery / RECOVERY_NAMESPACE)
    assert preview["media_changed"] is False

    result = service.execute([source], confirmation_id=preview["confirmation_id"])

    converted = result["items"][0]
    assert converted["outcome"] == "converted"
    assert result["converted_count"] == result["replaced_count"] == 1
    target = harness.media / "Song A.flac"
    assert not source.exists()
    recovery_copy = Path(converted["original_recovery_path"])
    assert recovery_copy.parent.parent == harness.recovery / RECOVERY_NAMESPACE
    assert _sha(recovery_copy) == original_sha
    info = read_flac_streaminfo(target)
    assert (info.sample_rate, info.channels, info.bits_per_sample) == (44_100, 2, 16)
    assert info.md5 == hashlib.md5(pcm).hexdigest() == converted["pcm_md5"]
    assert ("TITLE", "Song A") in read_flac_vorbis_comments(target)
    assert converted["flac_sha256"] == _sha(target)
    assert converted["registration"]["status"] == "registered"
    assert harness.registered == [target]
    assert result["registered_paths"] == [str(target)]
    # Sidecars are reported and never touched; no staging copy is left behind.
    assert (harness.media / "show.md5").read_text(encoding="utf-8") == "abc *Song A.wav"
    assert sorted(path.name for path in harness.media.iterdir()) == [
        "Song A.flac",
        "show.md5",
        "show.txt",
    ]
    assert harness.events(converted["operation_id"]) == [
        "STARTED",
        "VERIFIED",
        "PROMOTED",
        "ORIGINAL_RECOVERY_INTENT",
        "ORIGINAL_RECOVERED",
        "COMPLETED",
    ]
    started = harness.store.events(converted["operation_id"])[0].details
    assert started["info_tags"]["IRTD"] == "80"
    assert harness.codec.encoded[0][2] == 8


def test_replace_off_writes_the_flac_next_to_the_original(harness: Harness) -> None:
    source = harness.media / "Live.WAV"
    write_wav(source)
    original_sha = _sha(source)

    result = _convert(harness.service(replace=False, level=5), source)

    item = result["items"][0]
    assert item["outcome"] == "converted" and item["original_replaced"] is False
    assert _sha(source) == original_sha
    assert (harness.media / "Live.flac").is_file()
    assert not harness.recovery.exists()
    assert harness.events(item["operation_id"]) == ["STARTED", "VERIFIED", "PROMOTED", "COMPLETED"]
    assert harness.codec.encoded[0][2] == 5


@pytest.mark.parametrize(
    ("switch", "mismatch"),
    [
        ("flac_decode_differs", "differ from the source samples"),
        ("flac_decode_shorter", "bytes of samples"),
        ("streaminfo_md5_differs", "STREAMINFO MD5"),
        ("streaminfo_samples_differ", "samples per channel"),
    ],
)
def test_a_failed_verification_discards_the_flac_and_leaves_the_original(
    harness: Harness, switch: str, mismatch: str
) -> None:
    source = harness.media / "Song.wav"
    write_wav(source, info={"INAM": "Song"})
    original_sha = _sha(source)
    setattr(harness.codec, switch, True)

    result = _convert(harness.service(), source)

    item = result["items"][0]
    assert item["outcome"] == "verification_failed"
    assert mismatch in item["message"]
    assert _sha(source) == original_sha
    assert sorted(path.name for path in harness.media.iterdir()) == ["Song.wav"]
    assert not harness.recovery.exists()
    assert result["verification_failed_count"] == result["failed_count"] == 1
    events = harness.store.events(item["operation_id"])
    assert [event.event_type for event in events] == ["STARTED", "FAILED"]
    assert events[-1].details["staging_removed"] is True
    assert harness.registered == []


def test_wav_tags_are_written_by_the_flac_tag_writer(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = harness.media / "Tagged.wav"
    write_wav(
        source,
        info={"INAM": "Tagged", "ICRD": "70s", "IGNR": "Rock", "ICMT": "a comment"},
    )
    service = harness.service(replace=False)
    preview = service.preview([source])
    item = preview["items"][0]
    # A value the managed writer cannot store is kept in the journal, not written.
    assert item["vorbis_comments"] == {"TITLE": "Tagged", "GENRE": "Rock"}
    assert item["rejected_tags"] == {"DATE": "70s"}
    assert item["unmapped_info_tags"] == {}
    assert "comment" in item["tags_to_copy"]
    staged: list[tuple[str, str]] = []
    real = lossless_conversion.stage_flac_metadata_copy

    def spy(encoded: Path, staging: Path, values: Any) -> Path:
        staged.append((encoded.name, staging.name))
        assert encoded.name.startswith(".Tagged.") and encoded.name.endswith(".convert-encode.flac")
        return real(encoded, staging, values)

    monkeypatch.setattr(lossless_conversion, "stage_flac_metadata_copy", spy)

    result = service.execute([source], confirmation_id=preview["confirmation_id"])

    assert result["items"][0]["outcome"] == "converted"
    assert len(staged) == 1
    comments = dict(read_flac_vorbis_comments(harness.media / "Tagged.flac"))
    assert comments["TITLE"] == "Tagged" and comments["GENRE"] == "Rock"
    assert "DATE" not in comments and comments["COMMENT"] == "a comment"
    assert sorted(path.name for path in harness.media.iterdir()) == ["Tagged.flac", "Tagged.wav"]
    started = harness.store.events(result["items"][0]["operation_id"])[0].details
    assert started["info_tags"]["ICMT"] == "a comment"
    assert started["encode_path"].endswith(".convert-encode.flac")


def test_a_refused_tag_write_leaves_no_flac_and_the_original(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = harness.media / "Tagged.wav"
    write_wav(source, info={"INAM": "Tagged"})
    original = _sha(source)

    def refuse(_encoded: Path, _staging: Path, _values: Any) -> Path:
        raise ID3WriteError("The staged FLAC copy changed the audio frames.")

    monkeypatch.setattr(lossless_conversion, "stage_flac_metadata_copy", refuse)
    item = _convert(harness.service(), source)["items"][0]

    assert item["outcome"] == "failed"
    assert "changed the audio frames" in item["message"]
    assert _sha(source) == original
    assert sorted(path.name for path in harness.media.iterdir()) == ["Tagged.wav"]


def test_tags_missing_from_the_staged_flac_fail_verification(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = harness.media / "Tagged.wav"
    write_wav(source, info={"INAM": "Tagged", "IART": "Act"})

    def untagged_copy(encoded: Path, staging: Path, _comments: Any) -> None:
        staging.write_bytes(encoded.read_bytes())

    monkeypatch.setattr(lossless_conversion, "_stage_tags", untagged_copy)
    item = _convert(harness.service(), source)["items"][0]

    assert item["outcome"] == "verification_failed"
    assert "tags not written: ARTIST, TITLE" in item["message"]
    assert sorted(path.name for path in harness.media.iterdir()) == ["Tagged.wav"]


def test_managed_tag_values_keep_only_what_the_writer_accepts() -> None:
    accepted, rejected = lossless_conversion.managed_tag_values(
        {"TRACKTOTAL": "12", "TITLE": " padded ", "DATE": "1993-02-30", "GENRE": "Blues"}
    )
    assert accepted == {"GENRE": "Blues"}
    assert rejected == {"TRACKTOTAL": "12", "TITLE": " padded ", "DATE": "1993-02-30"}
    accepted, rejected = lossless_conversion.managed_tag_values(
        {"TRACKNUMBER": "4", "TRACKTOTAL": "3"}
    )
    assert accepted == {"TRACKNUMBER": "4"} and rejected == {"TRACKTOTAL": "3"}


def test_a_source_that_fails_to_decode_is_reported_as_damaged(harness: Harness) -> None:
    source = harness.media / "broken.wav"
    write_wav(source)
    empty = harness.media / "empty.wav"
    empty.write_bytes(b"")
    unreadable = harness.media / "garbage.wav"
    write_wav(unreadable)
    harness.codec.decode_errors.add("garbage.wav")  # ffprobe already fails
    harness.codec.encode_errors.add("broken.wav")  # the full decode fails while encoding
    service = harness.service()

    preview = service.preview([source, empty, unreadable])
    assert [item["status"] for item in preview["items"]] == ["ready", "damaged", "damaged"]
    assert "empty (0 bytes)" in preview["items"][1]["reason"]
    result = service.execute(
        [source, empty, unreadable], confirmation_id=preview["confirmation_id"]
    )

    outcomes = {Path(item["path"]).name: item for item in result["items"]}
    assert outcomes["broken.wav"]["outcome"] == "damaged_source"
    assert "reported as damaged" in outcomes["broken.wav"]["message"]
    assert outcomes["empty.wav"]["outcome"] == "skipped"
    assert outcomes["garbage.wav"]["status"] == "damaged"
    assert result["damaged_count"] == 3
    # The partial staging copy is removed; every source is untouched.
    assert sorted(path.name for path in harness.media.iterdir()) == [
        "broken.wav",
        "empty.wav",
        "garbage.wav",
    ]
    events = harness.store.events(outcomes["broken.wav"]["operation_id"])
    assert [event.event_type for event in events] == ["STARTED", "FAILED"]
    assert events[-1].details == {"outcome": "damaged_source", "staging_removed": True}


def test_a_taken_flac_name_is_reported_and_never_overwritten(harness: Harness) -> None:
    source = harness.media / "Song.wav"
    write_wav(source)
    occupant = harness.media / "Song.flac"
    occupant.write_bytes(b"someone else's file")
    other = harness.media / "Other.wav"
    write_wav(other)
    service = harness.service()

    preview = service.preview([source, other])
    collision = preview["items"][0]
    assert collision["status"] == "collision"
    assert collision["filename_collision"]["path"] == str(occupant)
    assert collision["filename_collision"]["compared_with"] == str(source)
    assert "no numbered name" in collision["reason"]

    result = service.execute([source, other], confirmation_id=preview["confirmation_id"])

    assert occupant.read_bytes() == b"someone else's file"
    assert source.is_file()
    assert result["collision_count"] == 1
    assert result["converted_count"] == 1
    assert result["items"][0]["filename_collision"]["path"] == str(occupant)


def test_two_sources_of_one_flac_name_convert_only_the_first(harness: Harness) -> None:
    wav = harness.media / "Set.wav"
    shn = harness.media / "Set.shn"
    write_wav(wav)
    write_wav(shn)  # the double reads any synthetic file as PCM

    preview = harness.service().preview([wav, shn])

    assert [item["status"] for item in preview["items"]] == ["ready", "collision"]
    assert "Set.wav" in preview["items"][1]["reason"]


def test_changes_during_the_batch_block_only_the_affected_files(harness: Harness) -> None:
    first = harness.media / "A.wav"
    second = harness.media / "B.wav"
    third = harness.media / "C.wav"
    for path in (first, second, third):
        write_wav(path)
    service = harness.service()
    preview = service.preview([first, second, third])
    # The preview binds every file: a change before execution refuses the whole batch.
    (harness.media / "B.flac").write_bytes(b"too early")
    with pytest.raises(ValueError, match="changed since the preview"):
        service.execute([first, second, third], confirmation_id=preview["confirmation_id"])
    (harness.media / "B.flac").unlink()

    def interfere(source: Path, _destination: Path) -> None:
        if source == first:  # while A converts, B's name is taken and C is rewritten
            (harness.media / "B.flac").write_bytes(write_wav(harness.media / "other.wav"))
            write_wav(third, seed=11)

    harness.codec.on_encode = interfere
    result = service.execute([first, second, third], confirmation_id=preview["confirmation_id"])

    outcomes = {Path(item["path"]).name: item for item in result["items"]}
    assert outcomes["A.wav"]["outcome"] == "converted"
    collision = outcomes["B.wav"]
    assert collision["outcome"] == "collision"
    assert collision["filename_collision"]["audio_identical"] is False
    assert "no numbered name" in collision["message"]
    assert harness.events(collision["operation_id"]) == ["BLOCKED"]
    assert outcomes["C.wav"]["outcome"] == "changed"
    assert harness.events(outcomes["C.wav"]["operation_id"]) == ["BLOCKED"]
    assert second.is_file() and third.is_file()
    assert result["collision_count"] == 1


def test_an_earlier_conversion_is_recognized_as_the_same_audio(harness: Harness) -> None:
    source = harness.media / "Song.wav"
    write_wav(source)
    service = harness.service(replace=False)
    _convert(service, source)
    flac = harness.media / "Song.flac"
    copy = harness.media / "Again.wav"
    copy.write_bytes(source.read_bytes())
    preview = service.preview([copy])

    def take_name(_source: Path, _destination: Path) -> None:
        raise AssertionError("never encoded")

    harness.codec.on_encode = take_name
    flac.replace(harness.media / "Again.flac")
    with pytest.raises(ValueError, match="changed since the preview"):
        service.execute([copy], confirmation_id=preview["confirmation_id"])
    report = service._audio_identical(  # the collision comparison of an execution
        copy, harness.media / "Again.flac", {"flac_bits": 16}
    )
    assert report is True


def test_a_name_taken_between_verification_and_promotion_is_a_collision(
    harness: Harness,
) -> None:
    source = harness.media / "Song.wav"
    write_wav(source)

    def occupy(_source: Path, _destination: Path) -> None:
        (harness.media / "Song.flac").write_bytes(b"raced")

    harness.codec.on_encode = occupy
    result = _convert(harness.service(), source)

    item = result["items"][0]
    assert item["outcome"] == "collision"
    assert (harness.media / "Song.flac").read_bytes() == b"raced"
    assert source.is_file()
    assert harness.events(item["operation_id"]) == ["STARTED", "VERIFIED", "FAILED"]
    assert sorted(path.name for path in harness.media.iterdir()) == ["Song.flac", "Song.wav"]


def test_a_source_changed_after_the_preview_is_not_converted(harness: Harness) -> None:
    source = harness.media / "Song.wav"
    write_wav(source)
    service = harness.service()
    preview = service.preview([source])
    before = source.stat()
    with pytest.raises(ValueError, match="changed since the preview"):
        write_wav(source, seed=9)
        # The preview binds size and modification time. The same-size rewrite can land within
        # the file-time resolution of the first write (it did in the v0.7.56 matrix, under
        # load); a real change moves the time, so this one does too.
        os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000_000))
        service.execute([source], confirmation_id=preview["confirmation_id"])
    assert not (harness.media / "Song.flac").exists()


def test_undo_restores_the_original_and_moves_the_flac_to_recovery(harness: Harness) -> None:
    source = harness.media / "Song.wav"
    write_wav(source)
    original_sha = _sha(source)
    service = harness.service()
    operation_id = _convert(service, source)["items"][0]["operation_id"]
    target = harness.media / "Song.flac"
    flac_sha = _sha(target)

    undone = service.undo(operation_id)

    assert undone["outcome"] == "undone" and undone["original_restored"] is True
    assert _sha(source) == original_sha
    assert not target.exists()
    assert _sha(Path(undone["flac_recovery_path"])) == flac_sha
    assert harness.retired == [target]
    assert harness.events(operation_id)[-4:] == [
        "UNDO_STARTED",
        "ORIGINAL_RESTORED",
        "FLAC_RECOVERED",
        "UNDONE",
    ]
    history = service.history()["items"][0]
    assert history["state"] == "UNDONE" and history["undo_available"] is False
    with pytest.raises(ValueError, match="cannot be undone"):
        service.undo(operation_id)


def test_verified_lossless_conversion_and_restore_project_their_file_snapshots(
    harness: Harness,
) -> None:
    source = harness.media / "Song.wav"
    target = source.with_suffix(".flac")
    write_wav(source)
    factory = create_session_factory(harness.engine)
    with factory.begin() as session:
        inventory = InventoryRepository(session)
        for path in (source, target):
            for size in (5, 7):
                record = inventory.upsert_discovered_file(
                    path=path,
                    size_bytes=size,
                    modified_time_ns=3,
                    status="ok",
                    observed_by_scan=True,
                )
            assert record.outside_change_observed_at_ns is not None
    service = harness.service()
    operation_id = _convert(service, source)["items"][0]["operation_id"]

    def assert_projected(path: Path) -> None:
        with factory() as session:
            record = InventoryRepository(session).get_by_path(path)
            assert record is not None
            stat = path.stat()
            assert (record.size_bytes, record.modified_time_ns) == (stat.st_size, stat.st_mtime_ns)
            assert record.outside_change_observed_at_ns is None

    assert_projected(target)
    assert service.undo(operation_id)["outcome"] == "undone"
    assert_projected(source)


def test_undo_is_refused_when_the_flac_changed(harness: Harness) -> None:
    source = harness.media / "Song.wav"
    write_wav(source)
    service = harness.service()
    operation_id = _convert(service, source)["items"][0]["operation_id"]
    target = harness.media / "Song.flac"
    target.write_bytes(target.read_bytes() + b"tags written later")

    with pytest.raises(ValueError, match="changed after the conversion"):
        service.undo(operation_id)
    assert harness.events(operation_id)[-1] == "COMPLETED"
    assert not source.exists()


def test_undo_without_replacement_moves_only_the_flac(harness: Harness) -> None:
    source = harness.media / "Song.wav"
    write_wav(source)
    service = harness.service(replace=False)
    operation_id = _convert(service, source)["items"][0]["operation_id"]

    undone = service.undo(operation_id)

    assert source.is_file() and not (harness.media / "Song.flac").exists()
    assert harness.events(operation_id)[-3:] == ["UNDO_STARTED", "FLAC_RECOVERED", "UNDONE"]
    assert undone["original_restored"] is True


def test_undo_needs_a_recovery_folder_and_refuses_an_occupied_original_path(
    harness: Harness,
) -> None:
    source = harness.media / "Song.wav"
    write_wav(source)
    operation_id = _convert(harness.service(), source)["items"][0]["operation_id"]

    with pytest.raises(ValueError, match="choose a backup folder"):
        harness.service(recovery=False).undo(operation_id)
    source.write_bytes(b"a new file at the old name")
    with pytest.raises(ValueError, match="exists again with other content"):
        harness.service().undo(operation_id)
    assert harness.events(operation_id)[-1] == "COMPLETED"
    with pytest.raises(ValueError, match="Unknown"):
        harness.service().undo("f" * 32)


def test_settings_bind_the_confirmation_and_gate_the_conversion(harness: Harness) -> None:
    source = harness.media / "Song.wav"
    write_wav(source)
    ids = {
        harness.service().preview([source])["confirmation_id"],
        harness.service(level=5).preview([source])["confirmation_id"],
        harness.service(replace=False).preview([source])["confirmation_id"],
    }
    assert len(ids) == 3

    disabled = harness.service(enabled=False).preview([source])
    assert disabled["items"][0]["status"] == "conversion_disabled"
    assert disabled["ready_count"] == 0
    with pytest.raises(ValueError, match="turned off"):
        harness.service(enabled=False).execute(
            [source], confirmation_id=disabled["confirmation_id"]
        )
    harness.codec.available = False
    missing = harness.service().preview([source])
    assert missing["items"][0]["status"] == "ffmpeg_unavailable"
    assert missing["ffmpeg"]["available"] is False
    with pytest.raises(ValueError, match="ffmpeg was not found"):
        harness.service().execute([source], confirmation_id=missing["confirmation_id"])
    harness.codec.available = True
    with pytest.raises(ValueError, match="choose a backup folder"):
        harness.service(recovery=False).preview([source])
    assert harness.service(recovery=False, replace=False).preview([source])["ready_count"] == 1
    with pytest.raises(ValueError, match="between 1 and 256"):
        harness.service().preview([])
    with pytest.raises(ValueError, match="distinct"):
        harness.service().preview([source, source])
    assert source.is_file()


def test_unsupported_and_other_files_are_left_alone(harness: Harness) -> None:
    source = harness.media / "float.wav"
    write_wav(source)
    harness.codec.codec_name = "pcm_f32le"
    mp3 = harness.media / "song.mp3"
    mp3.write_bytes(b"ID3")
    missing = harness.media / "gone.wav"

    preview = harness.service().preview([source, mp3, missing])

    statuses = {Path(item["path"]).name: item for item in preview["items"]}
    assert statuses["float.wav"]["status"] == "unsupported"
    assert "Floating-point" in statuses["float.wav"]["reason"]
    assert statuses["song.mp3"]["status"] == "not_a_source"
    assert statuses["gone.wav"]["status"] == "unreadable"


def test_progress_reports_each_file_with_an_estimate(harness: Harness) -> None:
    first = harness.media / "a.wav"
    second = harness.media / "b.wav"
    write_wav(first)
    write_wav(second)
    service = harness.service(replace=False)
    preview = service.preview([first, second])
    updates: list[ConversionProgress] = []

    service.execute(
        [first, second], confirmation_id=preview["confirmation_id"], progress=updates.append
    )

    assert [(update.stage, update.completed) for update in updates] == [
        ("started", 0),
        ("finished", 1),
        ("started", 1),
        ("finished", 2),
    ]
    assert updates[-1].bytes_completed == updates[-1].bytes_total
    assert updates[1].eta_seconds is not None and updates[-1].eta_seconds == 0.0


def test_cancellation_stops_before_the_next_file(harness: Harness) -> None:
    first = harness.media / "a.wav"
    second = harness.media / "b.wav"
    write_wav(first)
    write_wav(second)
    service = harness.service(replace=False)
    preview = service.preview([first, second])
    stop: list[bool] = []

    def progress(update: ConversionProgress) -> None:
        if update.stage == "finished":
            stop.append(True)

    result = service.execute(
        [first, second],
        confirmation_id=preview["confirmation_id"],
        progress=progress,
        is_cancelled=lambda: bool(stop),
    )

    assert [item["outcome"] for item in result["items"]] == ["converted", "cancelled"]
    assert result["cancelled"] is True
    assert second.is_file() and not (harness.media / "b.flac").exists()


def test_a_cancelled_encode_discards_the_staging_copy(harness: Harness) -> None:
    source = harness.media / "a.wav"
    write_wav(source)
    service = harness.service()
    preview = service.preview([source])
    calls = iter([False])

    result = service.execute(
        [source], confirmation_id=preview["confirmation_id"], is_cancelled=lambda: next(calls, True)
    )

    assert result["items"][0]["outcome"] == "cancelled"
    assert sorted(path.name for path in harness.media.iterdir()) == ["a.wav"]


@pytest.mark.parametrize(
    ("error", "outcome"),
    [
        (LosslessCodecCancelled("Stopped."), "cancelled"),
        (LosslessCodecError("ffmpeg was cancelled by the system (exit code 255)."), "failed"),
    ],
)
def test_only_a_cancel_kind_reports_a_cancelled_file(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, error: Exception, outcome: str
) -> None:
    """0.9.7: the outcome follows the error's kind, never words in its message."""
    source = harness.media / "a.wav"
    write_wav(source)
    service = harness.service()
    preview = service.preview([source])

    def encode(*_args: object, **_kwargs: object) -> None:
        raise error

    monkeypatch.setattr(harness.codec, "encode_flac", encode)
    result = service.execute([source], confirmation_id=preview["confirmation_id"])

    assert result["items"][0]["outcome"] == outcome
    assert sorted(path.name for path in harness.media.iterdir()) == ["a.wav"]


def test_the_capacity_check_refuses_before_any_change(harness: Harness) -> None:
    source = harness.media / "a.wav"
    write_wav(source)
    service = harness.service()
    preview = service.preview([source])
    seen: list[tuple[int, int]] = []

    def refuse(files: int, size: int) -> None:
        seen.append((files, size))
        raise ValueError("Recovery location limit reached")

    with pytest.raises(ValueError, match="limit reached"):
        service.execute(
            [source], confirmation_id=preview["confirmation_id"], require_capacity=refuse
        )
    assert seen == [(1, source.stat().st_size)]
    assert sorted(path.name for path in harness.media.iterdir()) == ["a.wav"]
    assert harness.store.list_recent() == ()


def test_a_failing_registration_hook_never_undoes_a_verified_flac(harness: Harness) -> None:
    source = harness.media / "a.wav"
    write_wav(source)

    def broken(_path: Path) -> RegistrationResult:
        raise RuntimeError("scan failed")

    service = LosslessConversionService(
        store=harness.store,
        codec=harness.codec,
        settings=ConversionSettings(True, False, 8, harness.recovery),
        register=broken,
        retire=lambda _path, _reason: None,
    )

    item = _convert(service, source)["items"][0]

    assert item["outcome"] == "converted"
    assert item["registration"]["status"] == "failed"
    assert "scan failed" in item["registration"]["message"]
    assert (harness.media / "a.flac").is_file()


def test_candidates_list_wav_and_shn_files_without_hidden_ones(harness: Harness) -> None:
    nested = harness.media / "Show" / "set1"
    nested.mkdir(parents=True)
    (harness.media / "B.WAV").write_bytes(wav_bytes(b"\0\0\0\0"))
    (nested / "t01.shn").write_bytes(b"ajkg")
    (nested / "t02.shn").write_bytes(b"ajkg")
    (nested / "t02.flac").write_bytes(b"fLaC")
    (harness.media / ".hidden.wav").write_bytes(b"x")
    hidden = harness.media / ".hidden"
    hidden.mkdir()
    (hidden / "x.wav").write_bytes(b"x")
    (harness.media / "song.mp3").write_bytes(b"x")
    service = harness.service()

    found = service.candidates([harness.media])

    assert [Path(item["path"]).name for item in found["items"]] == [
        "B.WAV",
        "t01.shn",
        "t02.shn",
    ]
    assert (found["wav_count"], found["shn_count"]) == (1, 2)
    assert [item["target_exists"] for item in found["items"]] == [False, False, True]
    assert found["media_changed"] is False
    flat = service.candidates([harness.media], recursive=False)
    assert [Path(item["path"]).name for item in flat["items"]] == ["B.WAV"]
    limited = service.candidates([harness.media], limit=2)
    assert limited["count"] == 2 and limited["truncated"] is True
    with pytest.raises(ValueError, match="between 1 and 16"):
        service.candidates([])
    with pytest.raises(ValueError, match="limit"):
        service.candidates([harness.media], limit=0)
    stopped = service.candidates([harness.media], is_cancelled=lambda: True)
    assert stopped["cancelled"] is True and stopped["count"] == 0


# ---------------------------------------------------------------------- crash recovery


def _started(harness: Harness, source: Path, operation_id: str, **details: Any) -> Path:
    target = source.with_suffix(".flac")
    staging = staging_path(target, operation_id)
    harness.store.append(
        operation_id=operation_id,
        event_type="STARTED",
        source_path=source,
        message="started",
        details={
            "target_path": str(target),
            "staging_path": str(staging),
            "size_bytes": source.stat().st_size if source.exists() else 0,
            "modified_time_ns": source.stat().st_mtime_ns if source.exists() else 0,
            "recovery_directory": str(harness.recovery),
            **details,
        },
    )
    return staging


def test_recovery_removes_a_staging_copy_left_before_promotion(harness: Harness) -> None:
    source = harness.media / "a.wav"
    write_wav(source)
    operation_id = "a" * 32
    staging = _started(harness, source, operation_id)
    staging.write_bytes(b"half-written flac")

    summary = recover_interrupted_conversions(harness.store)

    assert summary.examined == 1 and summary.failed == 1
    assert not staging.exists() and source.is_file()
    event = harness.store.events(operation_id)[-1]
    assert event.event_type == "FAILED" and event.details["staging_removed"] is True
    assert recover_interrupted_conversions(harness.store).examined == 0


def test_recovery_records_a_promotion_that_happened(harness: Harness) -> None:
    source = harness.media / "a.wav"
    write_wav(source)
    operation_id = "b" * 32
    _started(harness, source, operation_id)
    target = harness.media / "a.flac"
    factory = create_session_factory(harness.engine)
    with factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=target, size_bytes=7, modified_time_ns=3, status="ok"
        )
    target.write_bytes(b"verified flac bytes")
    harness.store.append(
        operation_id=operation_id,
        event_type="VERIFIED",
        source_path=source,
        message="verified",
        details={"verification": {"flac_sha256": _sha(target)}},
    )

    summary = harness.service().recover_interrupted()

    assert summary.completed == 1
    assert harness.events(operation_id)[-2:] == ["PROMOTED", "COMPLETED"]
    assert source.is_file() and target.is_file()
    with factory() as session:
        record = InventoryRepository(session).get_by_path(target)
        assert record is not None
        assert record.modified_time_ns == target.stat().st_mtime_ns
        assert record.outside_change_observed_at_ns is None


def test_recovery_finds_an_original_whose_move_completed(harness: Harness) -> None:
    source = harness.media / "a.wav"
    write_wav(source)
    operation_id = "c" * 32
    _started(harness, source, operation_id)
    identity = source.stat()
    for event_type in ("VERIFIED", "PROMOTED", "ORIGINAL_RECOVERY_INTENT"):
        harness.store.append(
            operation_id=operation_id, event_type=event_type, source_path=source, message="x"
        )
    moved = harness.recovery / RECOVERY_NAMESPACE / ("d" * 32) / source.name
    moved.parent.mkdir(parents=True)
    source.replace(moved)
    assert moved.stat().st_mtime_ns == identity.st_mtime_ns

    summary = recover_interrupted_conversions(harness.store)

    assert summary.completed == 1
    events = harness.store.events(operation_id)
    assert [event.event_type for event in events][-2:] == ["ORIGINAL_RECOVERED", "COMPLETED"]
    assert events[-2].details["recovery_path"] == str(moved)
    assert events[-1].details["original_replaced"] is True


def test_recovery_keeps_an_original_that_never_moved_and_flags_a_lost_one(
    harness: Harness,
) -> None:
    kept = harness.media / "kept.wav"
    write_wav(kept)
    lost = harness.media / "lost.wav"
    write_wav(lost)
    for operation_id, source in (("1" * 32, kept), ("2" * 32, lost)):
        _started(harness, source, operation_id)
        for event_type in ("VERIFIED", "PROMOTED", "ORIGINAL_RECOVERY_INTENT"):
            harness.store.append(
                operation_id=operation_id, event_type=event_type, source_path=source, message="x"
            )
    lost.unlink()

    summary = recover_interrupted_conversions(harness.store)

    assert (summary.completed, summary.recovery_required) == (1, 1)
    assert harness.events("1" * 32)[-1] == "COMPLETED"
    assert harness.events("2" * 32)[-1] == "ORIGINAL_RECOVERY_INTENT"


def test_recovery_finishes_promoted_recovered_and_undo_checkpoints(harness: Harness) -> None:
    source = harness.media / "a.wav"
    write_wav(source)
    heads = {
        "3" * 32: ["VERIFIED", "PROMOTED"],
        "4" * 32: ["VERIFIED", "PROMOTED", "ORIGINAL_RECOVERY_INTENT", "ORIGINAL_RECOVERED"],
        "5" * 32: ["VERIFIED", "PROMOTED", "COMPLETED", "UNDO_STARTED"],
        "6" * 32: ["VERIFIED", "PROMOTED", "COMPLETED", "UNDO_STARTED", "FLAC_RECOVERED"],
    }
    for operation_id, sequence in heads.items():
        _started(harness, source, operation_id)
        for event_type in sequence:
            harness.store.append(
                operation_id=operation_id,
                event_type=event_type,  # type: ignore[arg-type]
                source_path=source,
                message="x",
                details={"recovery_path": "r"} if event_type == "ORIGINAL_RECOVERED" else None,
            )

    summary = recover_interrupted_conversions(harness.store)

    assert (summary.completed, summary.undo_failed, summary.undone) == (2, 1, 1)
    assert harness.events("3" * 32)[-1] == "COMPLETED"
    assert harness.events("4" * 32)[-1] == "COMPLETED"
    assert harness.events("5" * 32)[-1] == "UNDO_FAILED"
    assert harness.events("6" * 32)[-1] == "UNDONE"


def test_an_interrupted_undo_can_be_run_again(harness: Harness) -> None:
    source = harness.media / "Song.wav"
    write_wav(source)
    original_sha = _sha(source)
    service = harness.service()
    operation_id = _convert(service, source)["items"][0]["operation_id"]
    # The process stopped right after the original came back.
    events = harness.store.events(operation_id)
    recovered = next(event for event in events if event.event_type == "ORIGINAL_RECOVERED")
    Path(recovered.details["recovery_path"]).replace(source)
    harness.store.append(
        operation_id=operation_id, event_type="UNDO_STARTED", source_path=source, message="x"
    )
    harness.store.append(
        operation_id=operation_id, event_type="ORIGINAL_RESTORED", source_path=source, message="x"
    )
    assert recover_interrupted_conversions(harness.store).undo_failed == 1
    assert service.history()["items"][0]["undo_available"] is True

    undone = service.undo(operation_id)

    assert undone["outcome"] == "undone"
    assert _sha(source) == original_sha
    assert not (harness.media / "Song.flac").exists()


def test_eight_bit_audio_is_stored_as_exactly_widened_16_bit_flac(harness: Harness) -> None:
    source = harness.media / "clip.wav"
    pcm = write_wav(source, channels=1, bits=8, sample_count=1_001)
    service = harness.service(replace=False)

    preview = service.preview([source])
    item = preview["items"][0]
    assert (item["codec"], item["sample_bits"], item["flac_bits"]) == ("pcm_u8", 8, 16)
    result = service.execute([source], confirmation_id=preview["confirmation_id"])

    converted = result["items"][0]
    assert converted["outcome"] == "converted"
    info = read_flac_streaminfo(harness.media / "clip.flac")
    assert (info.bits_per_sample, info.channels, info.total_samples) == (16, 1, len(pcm))
    verified = harness.store.events(converted["operation_id"])[1].details["verification"]
    assert (verified["source_bits"], verified["flac_bits"]) == (8, 16)

    # A FLAC whose samples do not narrow back to the source's bytes is refused.
    other = harness.media / "clip2.wav"
    write_wav(other, channels=1, bits=8, seed=5)
    harness.codec.flac_decode_differs = True
    refused = _convert(service, other)["items"][0]
    assert refused["outcome"] == "verification_failed"
    assert "narrowed back to 8 bits" in refused["message"]
    assert not (harness.media / "clip2.flac").exists()


def test_recovery_leaves_a_different_file_at_the_verified_stage(harness: Harness) -> None:
    source = harness.media / "a.wav"
    write_wav(source)
    operation_id = "b" * 32
    stage = _started(harness, source, operation_id)
    stage.write_bytes(b"first")
    harness.store.append(
        operation_id=operation_id,
        event_type="VERIFIED",
        source_path=source,
        message="verified",
        details={"verification": {"flac_size_bytes": 5, "flac_sha256": _sha(stage)}},
    )
    stage.write_bytes(b"other")
    assert harness.service().recover_interrupted().recovery_required == 1
    assert stage.read_bytes() == b"other"
    assert harness.events(operation_id)[-1] == "VERIFIED"
