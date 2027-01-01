"""User-facing conversion scope, confirmation and durable operation-run proofs."""

from contextlib import closing
from pathlib import Path

import pytest
from mutagen.flac import FLAC
from mutagen.id3 import TPE1, TXXX
from mutagen.wave import WAVE
from tests.unit.application.lossless_conversion_support import write_wav

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.automation.argument_rules import ArgumentRefused
from beatneat.automation.service import AutomationService


def test_preset_preview_lists_copied_fields_omissions_and_untouched_sidecars(
    tmp_path: Path,
) -> None:
    if not FfmpegCodec().availability().available:
        pytest.skip("ffmpeg and ffprobe are required for synthetic conversion")
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-conversion")
    source = seeded.media_directory / "Synthetic.wav"
    write_wav(source, info={"INAM": "Title", "ICRD": "70s"})
    bare = seeded.media_directory / "Bare.wav"
    write_wav(bare)
    source.with_suffix(".tag").write_text("Artist=Not evidence", encoding="utf-8")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        preview = service.invoke(
            "library.convert_formats.preview",
            {"request": {"scope": {"paths": [str(source), str(bare)]}, "legacy_wav_shn": True}},
        )
        first, second = preview["items"]
        assert first["tags_to_copy"] == ["title"]
        assert "70s" in " ".join(first["unmapped_fields"])
        assert "Synthetic.tag" in first["sidecars"]
        assert "no tags" in second["tag_note"]


def test_format_conversion_is_a_confirmed_operation_run(tmp_path: Path) -> None:
    if not FfmpegCodec().availability().available:
        pytest.skip("ffmpeg and ffprobe are required for synthetic conversion")
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-conversion")
    source = seeded.media_directory / "Synthetic.wav"
    write_wav(source, info={"INAM": "Synthetic title"})
    # Another editor's list can exist without MusicBrainz IDs or a BeatNeat approval.
    media = WAVE(source)
    media.add_tags()
    media.tags.add(TPE1(encoding=3, text=["The Pines & The Alders"]))
    media.tags.add(TXXX(encoding=3, desc="ARTISTS", text=["The Pines", "The Alders"]))
    media.save()
    before = source.read_bytes()
    with closing(AutomationService.open(seeded.app_paths)) as service:
        arguments = {"request": {"scope": {"paths": [str(source)]}, "target": "flac"}}
        count = service.invoke("library.convert_formats.plan", arguments)
        assert count["total"] == 1
        preview = service.invoke("library.convert_formats.preview", arguments)
        assert preview["ready_count"] == 1
        assert "ARTISTS" in preview["items"][0]["unmapped_fields"]
        assert "separate artist list" in preview["items"][0]["song_artists_note"]
        assert source.read_bytes() == before
        assert not source.with_suffix(".flac").exists()

        run = service.invoke(
            "library.convert_formats.execute", {"confirmation_id": preview["confirmation_id"]}
        )
        completed = service.get_operation_run(run["run_id"], wait_seconds=30)
        assert completed["status"] == "completed"
        result = completed["result"]
        assert result["items"][0]["state"] == "COMMITTED", result["items"][0]["message"]
        assert source.with_suffix(".flac").is_file()
        converted = FLAC(source.with_suffix(".flac"))
        assert converted["ARTIST"] == ["The Pines & The Alders"]
        assert "ARTISTS" not in converted
        assert source.read_bytes() == before
        with pytest.raises(ValueError, match="already"):
            service.invoke(
                "library.convert_formats.execute",
                {"confirmation_id": preview["confirmation_id"]},
            )
        restored = service.invoke(
            "library.convert_formats.undo", {"operation_id": result["items"][0]["id"]}
        )
        assert restored["state"] == "UNDONE"
        assert not source.with_suffix(".flac").exists()
        assert source.read_bytes() == before


@pytest.mark.parametrize("location", ["beside", "replace"])
def test_conversion_pilot_binds_only_first_unique_candidates_and_never_writes_the_remainder(
    tmp_path: Path,
    location: str,
) -> None:
    if not FfmpegCodec().availability().available:
        pytest.skip("FFmpeg and FFprobe are required for synthetic conversion.")
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-pilot")
    sources = [seeded.media_directory / f"Pilot {number:04}.wav" for number in range(1_001)]
    first, stale, remaining = sources[0], sources[1], sources[50]
    for source in (first, stale, remaining):
        write_wav(source)

    with closing(AutomationService.open(seeded.app_paths)) as service:
        preview = service.invoke(
            "library.convert_formats.preview",
            {
                "request": {
                    "scope": {"paths": [str(first), *(str(source) for source in sources)]},
                    "location": location,
                    "pilot_first": True,
                }
            },
        )
        assert preview["total"] == 50
        assert [item["source"] for item in preview["items"]] == [str(p) for p in sources[:50]]
        assert preview["pilot"]["remaining_paths"] == [str(p) for p in sources[50:]]
        assert preview["ready_count"] == 2
        write_wav(stale, info={"INAM": "Changed after the confirmed pilot preview"})
        stale_bytes = stale.read_bytes()

        confirmation = preview["confirmation_id"]
        with pytest.raises(ArgumentRefused, match="paths"):
            service.invoke(
                "library.convert_formats.execute",
                {"confirmation_id": confirmation, "paths": [str(remaining)]},
            )
        run = service.invoke("library.convert_formats.execute", {"confirmation_id": confirmation})
        results = run["result"]["items"]
        assert [item["scope"] for item in results] == [str(first), str(stale)]
        assert results[0]["state"] == "COMMITTED", results[0]["message"]
        assert results[1]["state"] != "COMMITTED"
        assert stale.read_bytes() == stale_bytes
        assert not stale.with_suffix(".flac").exists()
        assert not remaining.with_suffix(".flac").exists()
        with pytest.raises(ValueError, match="already"):
            service.invoke("library.convert_formats.execute", {"confirmation_id": confirmation})

        pending = service.invoke(
            "library.convert_formats.preview",
            {"request": {"scope": {"paths": preview["pilot"]["remaining_paths"]}}},
        )
        assert pending["ready_count"] == 1
        assert pending["items"][0]["source"] == str(remaining)
        assert pending["confirmation_id"] != confirmation
        assert not remaining.with_suffix(".flac").exists()
        undone = service.invoke("library.convert_formats.undo", {"operation_id": results[0]["id"]})
        assert undone["state"] == "UNDONE"
        assert not first.with_suffix(".flac").exists()
        assert first.is_file()


@pytest.mark.parametrize("location", ["mirror_tree", "export_only"])
def test_conversion_rejects_pilots_that_could_split_companions(
    tmp_path: Path, location: str
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-companion-pilot")
    with (
        closing(AutomationService.open(seeded.app_paths)) as service,
        pytest.raises(ValueError, match="cross-folder copies"),
    ):
        service.invoke(
            "library.convert_formats.preview",
            {
                "request": {
                    "scope": {"folder": str(seeded.media_directory)},
                    "location": location,
                    "output_root": str(tmp_path / "Converted"),
                    "pilot_first": True,
                }
            },
        )


def test_conversion_defaults_are_exported_with_machine_local_workers() -> None:
    from beatneat.application import settings_profile
    from beatneat.config import UserSettings

    defaults = UserSettings()
    assert defaults.conversion_workers == 8
    assert defaults.conversion_location == "beside"
    assert defaults.conversion_export_by_album is False
    assert defaults.conversion_cover_max_dimension == 0
    assert set(settings_profile._PORTABLE_FIELDS) >= settings_profile.V0844CV_PROFILE_FIELDS
    assert {"conversion_workers"} == settings_profile.V0844CV_MACHINE_LOCAL_FIELDS
    assert "conversion_workers" not in settings_profile._PORTABLE_FIELDS


@pytest.mark.parametrize("location", ["mirror_tree", "export_only"])
def test_conversion_copies_reviewed_companions_and_undo_retires_only_the_copies(
    tmp_path: Path, location: str
) -> None:
    if not FfmpegCodec().availability().available:
        pytest.skip("ffmpeg and ffprobe are required for synthetic conversion")
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-conversion")
    album = seeded.media_directory / "Synthetic Artist" / "Synthetic Album"
    album.mkdir(parents=True)
    source = album / "Track.wav"
    write_wav(source)
    lyrics, cover = album / "Track.LRC", album / "Folder.jpg"
    lyrics.write_bytes(b"[00:00.00] Synthetic line")
    cover.write_bytes(b"Synthetic image payload")
    target_root = tmp_path / "Copies"
    with closing(AutomationService.open(seeded.app_paths)) as service:
        arguments = {
            "request": {
                "scope": {"folder": str(album)},
                "target": "flac",
                "location": location,
                "output_root": str(target_root),
            }
        }
        preview = service.invoke("library.convert_formats.preview", arguments)
        assert preview["ready_count"] == 1, preview
        run = service.invoke(
            "library.convert_formats.execute", {"confirmation_id": preview["confirmation_id"]}
        )
        item = run["result"]["items"][0]
        assert item["state"] == "COMMITTED", item["message"]
        target = Path(item["started"]["target"])
        assert (target.parent / lyrics.name).read_bytes() == lyrics.read_bytes()
        assert (target.parent / cover.name).read_bytes() == cover.read_bytes()

        undone = service.invoke("library.convert_formats.undo", {"operation_id": item["id"]})
        assert undone["state"] == "UNDONE", undone["message"]
        assert not target.exists()
        assert not (target.parent / lyrics.name).exists()
        assert not (target.parent / cover.name).exists()
        assert lyrics.is_file() and cover.is_file()
        assert not target_root.exists()


@pytest.mark.parametrize("other_intake", [False, True])
def test_conversion_does_not_copy_shared_images_after_source_becomes_intake(
    tmp_path: Path, other_intake: bool
) -> None:
    if not FfmpegCodec().availability().available:
        pytest.skip("ffmpeg and ffprobe are required for synthetic conversion")
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-conversion")
    intake = seeded.media_directory / "Incoming"
    album = intake / "Synthetic Album"
    album.mkdir(parents=True)
    source = album / "Track.wav"
    write_wav(source)
    image = album / "Folder.jpg"
    image.write_bytes(b"Synthetic shared image")
    target = tmp_path / "Copies"
    arguments = {
        "request": {
            "scope": {"folder": str(album)},
            "target": "flac",
            "location": "export_only",
            "output_root": str(target),
        }
    }
    with closing(AutomationService.open(seeded.app_paths)) as service:
        # No Intake folder (none is held back) or another one at the preview.
        if other_intake:
            service.update_settings({"intake_folders": [str(tmp_path / "Other")]})
        preview = service.invoke("library.convert_formats.preview", arguments)
        assert preview["ready_count"] == 1, preview
        service.update_settings({"intake_folders": [str(intake)]})
        submitted = service.invoke(
            "library.convert_formats.execute", {"confirmation_id": preview["confirmation_id"]}
        )
        run = service.get_operation_run(submitted["run_id"], wait_seconds=30)
        # 0.8.61: refused before any work (the preview no longer holds), nothing changed.
        assert run["status"] == "refused", run
        assert image.read_bytes() == b"Synthetic shared image"
        assert not target.exists()
        refreshed = service.invoke("library.convert_formats.preview", arguments)
        assert refreshed["ready_count"] == 0
        assert refreshed["items"][0]["status"] == "companions_blocked"
        assert "intake_note" not in refreshed


def test_folder_export_by_album_uses_the_sources_embedded_tags(tmp_path: Path) -> None:
    if not FfmpegCodec().availability().available:
        pytest.skip("FFmpeg and FFprobe are required for synthetic conversion")
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-conversion")
    source = seeded.media_directory / "Track.wav"
    write_wav(source, info={"IART": "Tagged Artist", "IPRD": "Tagged Album"})
    target_root = tmp_path / "Device"

    with closing(AutomationService.open(seeded.app_paths)) as service:
        preview = service.invoke(
            "library.convert_formats.preview",
            {
                "request": {
                    "scope": {"folder": str(seeded.media_directory), "suffixes": ["wav"]},
                    "location": "export_only",
                    "output_root": str(target_root),
                    "export_by_album": True,
                    "target": "flac",
                }
            },
        )

    assert preview["ready_count"] == 1, preview
    (item,) = preview["items"]
    assert Path(item["target"]) == target_root / "Tagged Artist" / "Tagged Album" / "Track.flac"
    assert not target_root.exists()


def _conversion_batch(tmp_path: Path, count: int) -> tuple[object, list[Path]]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-conversion")
    tracks = [seeded.media_directory / f"Track {index}.wav" for index in range(count)]
    for track in tracks:
        write_wav(track)
    return seeded.app_paths, tracks


def test_conversion_workers_stage_together_and_publish_in_preview_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from threading import Barrier

    from beatneat.audio.format_conversion_codec import FormatConversionCodec

    if not FfmpegCodec().availability().available:
        pytest.skip("FFmpeg and FFprobe are required for synthetic conversion")
    paths, tracks = _conversion_batch(tmp_path, 2)
    both_started = Barrier(2, timeout=15)
    encode = FormatConversionCodec.encode

    def stage_together(self, *args, **kwargs):
        both_started.wait()
        return encode(self, *args, **kwargs)

    monkeypatch.setattr(FormatConversionCodec, "encode", stage_together)
    with closing(AutomationService.open(paths)) as service:
        service.update_settings({"conversion_workers": 2})
        preview = service.invoke(
            "library.convert_formats.preview",
            {"request": {"scope": {"paths": [str(track) for track in tracks]}}},
        )
        run = service.invoke(
            "library.convert_formats.execute", {"confirmation_id": preview["confirmation_id"]}
        )
        assert [item["scope"] for item in run["result"]["items"]] == [str(p) for p in tracks]
        assert all(item["state"] == "COMMITTED" for item in run["result"]["items"])


def test_continue_reuses_the_bound_preview_and_keeps_completed_tracks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from threading import Event

    from beatneat.audio.format_conversion_codec import FormatConversionCodec

    if not FfmpegCodec().availability().available:
        pytest.skip("FFmpeg and FFprobe are required for synthetic conversion")
    paths, tracks = _conversion_batch(tmp_path, 3)
    started, release = Event(), Event()
    calls: list[Path] = []
    encode = FormatConversionCodec.encode

    def hold_first(self, recipe, *, input_path, **kwargs):
        calls.append(input_path)
        if len(calls) == 1:
            started.set()
            assert release.wait(timeout=20)
        return encode(self, recipe, input_path=input_path, **kwargs)

    monkeypatch.setattr(FormatConversionCodec, "encode", hold_first)
    with closing(AutomationService.open(paths)) as service:
        service.operation_runs.background = True
        service.update_settings({"conversion_workers": 1})
        preview = service.invoke(
            "library.convert_formats.preview",
            {"request": {"scope": {"paths": [str(track) for track in tracks]}}},
        )
        run = service.invoke(
            "library.convert_formats.execute", {"confirmation_id": preview["confirmation_id"]}
        )
        run_id = run["run_id"]
        try:
            assert started.wait(timeout=15)
            service.stop_operation_run(run_id)
        finally:
            release.set()
        stopped = service.get_operation_run(run_id, wait_seconds=25)
        assert stopped["result"]["stopped"] is True
        assert stopped["result"]["completed_count"] == 1
        assert tracks[0].with_suffix(".flac").exists()

        service.resume_operation_run(run_id)
        finished = service.get_operation_run(run_id, wait_seconds=25)
        assert finished["status"] == "completed"
        assert len(calls) == len(tracks)
        assert all(track.with_suffix(".flac").exists() for track in tracks)


def test_wav_target_joins_the_library_and_keeps_mapped_tags(tmp_path: Path) -> None:
    from beatneat.db.repositories import InventoryRepository

    if not FfmpegCodec().availability().available:
        pytest.skip("FFmpeg and FFprobe are required for synthetic conversion")
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-conversion")
    source = seeded.media_directory / "Synthetic.wav"
    write_wav(source, info={"INAM": "Synthetic title"})
    with closing(AutomationService.open(seeded.app_paths)) as service:
        first = service.invoke(
            "library.convert_formats.preview", {"request": {"scope": {"paths": [str(source)]}}}
        )
        service.invoke(
            "library.convert_formats.execute", {"confirmation_id": first["confirmation_id"]}
        )
        second = service.invoke(
            "library.convert_formats.preview",
            {
                "request": {
                    "scope": {"paths": [str(source.with_suffix(".flac"))]},
                    "target": "wav",
                    "location": "mirror_tree",
                    "output_root": str(seeded.media_directory / "PCM copies"),
                }
            },
        )
        run = service.invoke(
            "library.convert_formats.execute", {"confirmation_id": second["confirmation_id"]}
        )
        entry = run["result"]["items"][0]
        assert entry["state"] == "COMMITTED", entry["message"]
        target = Path(entry["started"]["target"])
        assert target.suffix == ".wav"
        with service.session_factory() as session:
            registered = InventoryRepository(session).get_by_path(target)
            assert registered is not None
            assert registered.title == "Synthetic title"


def test_conversion_scans_belong_to_the_write_and_undo(tmp_path: Path) -> None:
    from beatneat.application.activity_feed import _scan_entries

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-conversion")
    source = seeded.media_directory / "Air.wav"
    write_wav(source)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(selected_files=[source])
        scans = _scan_entries(service.session_factory)[0]
        assert scans
        args = {"request": {"scope": {"paths": [str(source)]}, "location": "replace"}}
        preview = service.invoke("library.convert_formats.preview", args)
        run = service.invoke(
            "library.convert_formats.execute", {"confirmation_id": preview["confirmation_id"]}
        )
        result = service.get_operation_run(run["run_id"], wait_seconds=30)
        item = result["result"]["items"][0]
        assert item["state"] == "COMMITTED"
        service.invoke("library.convert_formats.undo", {"operation_id": item["id"]})
        assert _scan_entries(service.session_factory)[0] == scans
        assert item["size_bytes"] == item["outcome"]["size"]


def test_matching_flac_quality_and_downsampling(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-conversion")
    source = seeded.media_directory / "Air.wav"
    write_wav(source)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        args = {"scope": {"paths": [str(source)]}, "location": "beside"}
        preview = service.invoke("library.convert_formats.preview", {"request": args})
        run = service.invoke(
            "library.convert_formats.execute", {"confirmation_id": preview["confirmation_id"]}
        )
        assert service.get_operation_run(run["run_id"], wait_seconds=30)["status"] == "completed"
        args = {"scope": {"paths": [str(source.with_suffix(".flac"))]}, "location": "replace"}

        def plan(**changes):
            return service.invoke(
                "library.convert_formats.preview", {"request": {**args, **changes}}
            )

        same = plan()
        assert same["ready_count"] == 0 and same["already_count"] == 1
        assert same["items"][0]["reason"] == "Already FLAC"
        assert plan(convert_matching=True)["ready_count"] == 1
        assert plan(sample_rate_cap_hz=16000)["ready_count"] == 1
