"""The loudness audit and confirmation through the public shared service."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from mutagen.flac import FLAC

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.loudness_tags import read_loudness_tags
from beatneat.audio.media import media_audio_payload_digest
from beatneat.audio.synthetic_media import write_flac
from beatneat.automation.service import AutomationService
from beatneat.domain.loudness import ALBUM_GAIN, ALBUM_MEMBERSHIP, TRACK_GAIN


def _album_track(folder: Path, number: int, total: int, *, old_gain: str | None = None) -> Path:
    path = write_flac(folder / f"{number}.flac")
    audio = FLAC(path)
    audio["title"] = f"Synthetic track {number}"
    audio["album"] = "Synthetic album"
    audio["artist"] = "Synthetic artist"
    audio["albumartist"] = "Synthetic artist"
    audio["tracknumber"] = f"{number}/{total}"
    audio["comment"] = ["Unchanged 1", "Unchanged 2"]
    if old_gain is not None:
        audio[TRACK_GAIN] = old_gain
    audio.save()
    return path


def test_audit_preview_confirmation_album_and_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.audio.loudness import LoudnessMeasurement

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-gain")
    folder = seeded.media_directory / "Synthetic album"
    folder.mkdir()
    first = _album_track(folder, 1, 2, old_gain="-5.25 dB")
    second = _album_track(folder, 2, 2)
    service = AutomationService.open(seeded.app_paths)
    try:
        paths = {"paths": [str(first), str(second)]}
        service.scan(roots=[seeded.media_directory])
        service.update_settings({"backup_directory": str(seeded.backup_directory)})
        original = {path: path.read_bytes() for path in (first, second)}
        audio = {path: media_audio_payload_digest(path) for path in original}
        audit = service.invoke("library.loudness_tags.audit", paths)
        assert audit["media_changed"] is False
        assert "Missing track gain or peak" in audit["items"][0]["findings"]
        assert service.invoke("library.loudness_tags.preview", paths)["executable"] is False

        monkeypatch.setattr(
            "beatneat.automation.loudness_operations.measure_loudness",
            lambda *_args, **_kwargs: LoudnessMeasurement(((-20000, 8),), 0.5),
        )
        monkeypatch.setattr(
            "beatneat.automation.loudness_operations.resolve_ffmpeg", lambda _: "ffmpeg"
        )
        service.update_settings(
            {"loudness_tags_enabled": True, "backup_strategy": "database_history"}
        )
        preview = service.invoke("library.loudness_tags.preview", paths)
        assert preview["executable"]
        assert preview["items"][0]["before"][TRACK_GAIN] == ["-5.25 dB"]
        assert TRACK_GAIN not in preview["items"][0]["after"]
        assert all(path.read_bytes() == original[path] for path in original)
        with pytest.raises(ValueError, match="confirmation"):
            service.invoke("library.loudness_tags.execute", {**paths, "confirmation_id": "wrong"})

        result = service.invoke(
            "library.loudness_tags.execute",
            {
                **paths,
                "confirmation_id": preview["confirmation_id"],
            },
        )
        assert result["written_files"] == 2
        assert result["backup_retained"] is False
        assert read_loudness_tags(first)[TRACK_GAIN] == ("-5.25 dB",)
        assert read_loudness_tags(second)[TRACK_GAIN] == ("+2.00 dB",)
        assert read_loudness_tags(first)[ALBUM_GAIN] == read_loudness_tags(second)[ALBUM_GAIN]
        assert (
            read_loudness_tags(first)[ALBUM_MEMBERSHIP]
            == read_loudness_tags(second)[ALBUM_MEMBERSHIP]
        )
        assert all(media_audio_payload_digest(path) == audio[path] for path in original)

        third = _album_track(folder, 3, 3)
        service.scan(roots=[seeded.media_directory])
        stale = service.invoke("library.loudness_tags.audit", {"paths": [str(first), str(third)]})
        assert "Album membership has changed" in stale["items"][0]["findings"]

        receipt = result["units"][0]
        service.undo_bulk_review_apply(receipt["bulk_operation_id"])
        assert all(path.read_bytes() == original[path] for path in original)
    finally:
        service.close()


def test_apply_refuses_same_size_and_timestamp_edit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.audio.loudness import LoudnessMeasurement

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-gain")
    path = _album_track(seeded.media_directory, 1, 1)
    service = AutomationService.open(seeded.app_paths)
    try:
        service.scan(roots=[seeded.media_directory])
        monkeypatch.setattr(
            "beatneat.automation.loudness_operations.measure_loudness",
            lambda *_args, **_kwargs: LoudnessMeasurement(((-20000, 8),), 0.5),
        )
        monkeypatch.setattr(
            "beatneat.automation.loudness_operations.resolve_ffmpeg", lambda _: "ffmpeg"
        )
        service.update_settings(
            {
                "backup_directory": str(seeded.backup_directory),
                "loudness_tags_enabled": True,
                "loudness_tags_album": False,
            }
        )
        arguments = {"paths": [str(path)]}
        preview = service.invoke("library.loudness_tags.preview", arguments)
        current = path.stat()
        path.write_bytes(path.read_bytes().replace(b"Unchanged 1", b"Other text!"))
        os.utime(path, ns=(current.st_atime_ns, current.st_mtime_ns))
        edited = path.read_bytes()
        assert path.stat().st_size == current.st_size
        with pytest.raises(ValueError, match="confirmation"):
            service.invoke(
                "library.loudness_tags.execute",
                {
                    **arguments,
                    "confirmation_id": preview["confirmation_id"],
                },
            )
        assert path.read_bytes() == edited
    finally:
        service.close()


def test_album_write_is_compensated_if_one_staged_copy_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from beatneat.application import metadata_mutation
    from beatneat.audio.id3_writer import ID3WriteError
    from beatneat.audio.loudness import LoudnessMeasurement

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-loudness-atomic")
    folder = seeded.media_directory / "Synthetic album"
    folder.mkdir()
    first = _album_track(folder, 1, 2)
    second = _album_track(folder, 2, 2)
    service = AutomationService.open(seeded.app_paths)
    try:
        paths = {"paths": [str(first), str(second)]}
        service.scan(roots=[seeded.media_directory])
        service.update_settings(
            {
                "backup_directory": str(seeded.backup_directory),
                "backup_strategy": "database_history",
                "loudness_tags_enabled": True,
            }
        )
        monkeypatch.setattr(
            "beatneat.automation.loudness_operations.measure_loudness",
            lambda *_args, **_kwargs: LoudnessMeasurement(((-20000, 8),), 0.5),
        )
        monkeypatch.setattr(
            "beatneat.automation.loudness_operations.resolve_ffmpeg", lambda _: "ffmpeg"
        )
        staged = metadata_mutation.stage_id3_copy

        def refuse_second(source: Path, target: Path, *args: object, **kwargs: object) -> Path:
            if source.name == second.name:
                raise ID3WriteError("Synthetic staging refusal.")
            return staged(source, target, *args, **kwargs)

        preview = service.invoke("library.loudness_tags.preview", paths)
        original = {path: path.read_bytes() for path in (first, second)}
        monkeypatch.setattr(metadata_mutation, "stage_id3_copy", refuse_second)
        result = service.invoke(
            "library.loudness_tags.execute",
            {
                **paths,
                "confirmation_id": preview["confirmation_id"],
            },
        )
        assert result["written_files"] == 0
        assert [item["status"] for item in result["items"]] == ["failed", "failed"]
        assert all(path.read_bytes() == original[path] for path in original)
    finally:
        service.close()


def test_preview_holds_album_if_live_folder_has_an_unscanned_member(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from beatneat.audio.loudness import LoudnessMeasurement

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-loudness-new")
    folder = seeded.media_directory / "Synthetic album"
    folder.mkdir()
    first = _album_track(folder, 1, 2)
    second = _album_track(folder, 2, 2)
    service = AutomationService.open(seeded.app_paths)
    try:
        paths = {"paths": [str(first), str(second)]}
        service.scan(roots=[seeded.media_directory])
        service.update_settings(
            {
                "backup_directory": str(seeded.backup_directory),
                "loudness_tags_enabled": True,
            }
        )
        monkeypatch.setattr(
            "beatneat.automation.loudness_operations.measure_loudness",
            lambda *_args, **_kwargs: LoudnessMeasurement(((-20000, 8),), 0.5),
        )
        monkeypatch.setattr(
            "beatneat.automation.loudness_operations.resolve_ffmpeg", lambda _: "ffmpeg"
        )
        initial = service.invoke("library.loudness_tags.preview", paths)
        assert ALBUM_GAIN in initial["items"][0]["after"]
        added = _album_track(folder, 3, 3)
        originals = {path: path.read_bytes() for path in (first, second, added)}
        with pytest.raises(ValueError, match="confirmation"):
            service.invoke(
                "library.loudness_tags.execute",
                {
                    **paths,
                    "confirmation_id": initial["confirmation_id"],
                },
            )
        updated = service.invoke("library.loudness_tags.preview", paths)
        assert "Scan it again" in updated["album_holds"][0]["reason"]
        assert ALBUM_GAIN not in updated["items"][0]["after"]
        assert all(path.read_bytes() == originals[path] for path in originals)
    finally:
        service.close()


def test_albums_in_disc_folders_are_written_and_undone_as_one_unit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from beatneat.audio.loudness import LoudnessMeasurement

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-loudness-discs")
    folder = seeded.media_directory / "Synthetic album"
    first, second = (folder / "Disc 1", folder / "Disc 2")
    paths = []
    for disc, directory in enumerate((first, second), 1):
        directory.mkdir(parents=True)
        path = _album_track(directory, 1, 1)
        audio = FLAC(path)
        audio["discnumber"] = f"{disc}/2"
        audio.save()
        paths.append(path)
    service = AutomationService.open(seeded.app_paths)
    try:
        arguments = {"paths": [str(path) for path in paths]}
        service.scan(roots=[seeded.media_directory])
        service.update_settings(
            {
                "backup_directory": str(seeded.backup_directory),
                "loudness_tags_enabled": True,
            }
        )
        monkeypatch.setattr(
            "beatneat.automation.loudness_operations.measure_loudness",
            lambda *_args, **_kwargs: LoudnessMeasurement(((-20000, 8),), 0.5),
        )
        monkeypatch.setattr(
            "beatneat.automation.loudness_operations.resolve_ffmpeg", lambda _: "ffmpeg"
        )
        preview = service.invoke("library.loudness_tags.preview", arguments)
        assert [item["after"][ALBUM_GAIN] for item in preview["items"]] == ["+2.00 dB"] * 2
        original = {path: path.read_bytes() for path in paths}
        applied = service.invoke(
            "library.loudness_tags.execute",
            {
                **arguments,
                "confirmation_id": preview["confirmation_id"],
            },
        )
        assert len(applied["units"]) == 1
        service.undo_bulk_review_apply(applied["units"][0]["bulk_operation_id"])
        assert all(path.read_bytes() == original[path] for path in paths)
        with pytest.raises(ValueError, match="confirmation"):
            service.invoke(
                "library.loudness_tags.execute",
                {
                    **arguments,
                    "confirmation_id": preview["confirmation_id"],
                },
            )
    finally:
        service.close()


def test_full_decode_cache_feeds_loudness_preview_only_for_exact_bytes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from beatneat.audio.quality_analysis import resolve_ffmpeg

    if resolve_ffmpeg(None) is None:
        pytest.skip("ffmpeg is needed for the synthetic full-decode check")
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-loudness-cache")
    path = _album_track(seeded.media_directory, 1, 1)
    service = AutomationService.open(seeded.app_paths)
    try:
        service.scan(roots=[seeded.media_directory])
        service.update_settings(
            {
                "backup_directory": str(seeded.backup_directory),
                "loudness_tags_enabled": True,
                "loudness_tags_album": False,
            }
        )
        assert service.check_decodes([path], reverify=True)["stored"] == 1

        def force_uncached(*_args: object, **_kwargs: object) -> None:
            raise ValueError("A separate loudness decode was requested.")

        monkeypatch.setattr(
            "beatneat.automation.loudness_operations.measure_loudness", force_uncached
        )
        paths = {"paths": [str(path)]}
        assert service.invoke("library.loudness_tags.preview", paths)["executable"]
        status = path.stat()
        path.write_bytes(path.read_bytes().replace(b"Unchanged 1", b"Other text!"))
        os.utime(path, ns=(status.st_atime_ns, status.st_mtime_ns))
        changed = service.invoke("library.loudness_tags.preview", paths)
        assert changed["executable"] is False
        assert "separate loudness decode" in changed["skipped"][0]["reason"]
    finally:
        service.close()


def test_a_stopped_write_run_continues_only_the_unwritten_track(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import time
    from threading import Event

    from beatneat.audio.loudness import LoudnessMeasurement
    from beatneat.automation.isolated_writes import IsolatedMetadataWriter

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-loudness-continue")
    first, second = (_album_track(seeded.media_directory, number, 2) for number in (1, 2))
    service = AutomationService.open(seeded.app_paths)
    committed_first = Event()
    release_writer = Event()
    try:
        service.scan(roots=[seeded.media_directory])
        service.update_settings(
            {
                "backup_directory": str(seeded.backup_directory),
                "loudness_tags_enabled": True,
                "loudness_tags_album": False,
            }
        )
        monkeypatch.setattr(
            "beatneat.automation.loudness_operations.measure_loudness",
            lambda *_args, **_kwargs: LoudnessMeasurement(((-20000, 8),), 0.5),
        )
        monkeypatch.setattr(
            "beatneat.automation.loudness_operations.resolve_ffmpeg", lambda _: "ffmpeg"
        )
        write = IsolatedMetadataWriter.write

        def hold_after_first(writer, files, *args, **kwargs):
            result = write(writer, files, *args, **kwargs)
            if files[0].path == first:
                committed_first.set()
                release_writer.wait(15)
            return result

        monkeypatch.setattr(IsolatedMetadataWriter, "write", hold_after_first)
        arguments = {"paths": [str(first), str(second)]}
        confirmed = service.preview_loudness_tags([first, second])
        service.operation_runs.background = True
        run = service.submit_operation_run(
            "library.loudness_tags.execute",
            {
                **arguments,
                "confirmation_id": confirmed["confirmation_id"],
            },
        )
        run_id = run["run_id"]

        def settled(status):
            deadline = time.monotonic() + 15
            current = service.get_operation_run(run_id, items_limit=5)
            while current["status"] != status and time.monotonic() < deadline:
                current = service.get_operation_run(run_id, items_limit=5, wait_seconds=0.1)
            assert current["status"] == status, current.get("error")
            return current

        assert committed_first.wait(15)
        service.stop_operation_run(run_id)
        release_writer.set()
        stopped = settled("paused")
        assert stopped["stop_reason"] == "paused"
        assert [item["state"] for item in stopped["items"]] == ["completed", "pending"]
        assert not read_loudness_tags(second)

        next_preview = service.preview_loudness_tags([second])
        service.resume_operation_run(
            run_id,
            arguments={"confirmation_id": next_preview["confirmation_id"]},
        )
        done = settled("completed")
        assert done["arguments"]["paths"] == [str(second)]
        assert done["result"]["written_files"] == 1
        assert read_loudness_tags(first)[TRACK_GAIN] == read_loudness_tags(second)[TRACK_GAIN]
    finally:
        release_writer.set()
        service.close()


def test_track_gain_is_available_before_title_and_artist_are_tagged(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from beatneat.audio.loudness import LoudnessMeasurement
    from beatneat.audio.media import inspect_media

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-loudness-untagged")
    path = write_flac(seeded.media_directory / "Untagged.flac")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.scan(roots=[seeded.media_directory])
        service.update_settings(
            {
                "backup_directory": str(seeded.backup_directory),
                "loudness_tags_enabled": True,
            }
        )
        monkeypatch.setattr(
            "beatneat.automation.loudness_operations.measure_loudness",
            lambda *_args, **_kwargs: LoudnessMeasurement(((-20000, 8),), 0.5),
        )
        monkeypatch.setattr(
            "beatneat.automation.loudness_operations.resolve_ffmpeg", lambda _: "ffmpeg"
        )
        original = path.read_bytes()
        preview = service.preview_loudness_tags([path])
        assert preview["executable"]
        applied = service.execute_loudness_tags([path], confirmation_id=preview["confirmation_id"])
        assert applied["written_files"] == 1
        assert read_loudness_tags(path)[TRACK_GAIN] == ("+2.00 dB",)
        metadata = inspect_media(path).metadata
        assert metadata.title is None and metadata.artists == ()
        service.undo_review_apply(applied["units"][0]["file_operation_ids"][0])
        assert path.read_bytes() == original
    finally:
        service.close()
