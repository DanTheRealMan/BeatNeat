"""Exact local playlist authority for format conversion."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.application.lossless_conversion_support import write_wav

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.automation.service import AutomationService


def _preview(service: AutomationService, *sources: Path, location: str = "replace") -> dict:
    return service.invoke(
        "library.convert_formats.preview",
        {"request": {"scope": {"paths": list(map(str, sources))}, "location": location}},
    )


def _execute(service: AutomationService, preview: dict) -> list[dict]:
    arguments = {"confirmation_id": preview["confirmation_id"]}
    if permission := preview.get("playlist_exception_confirmation_id"):
        arguments["playlist_exception_confirmation_id"] = permission
    run = service.invoke("library.convert_formats.execute", arguments)
    if run["status"] != "completed":
        run = service.get_operation_run(run["run_id"], wait_seconds=30)
    return run["result"]["items"]


@pytest.fixture
def conversion_library(tmp_path: Path):
    if not FfmpegCodec().availability().available:
        pytest.skip("FFmpeg and FFprobe are required for synthetic conversion.")
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-conversion-playlists")


def test_replacement_repoints_shared_playlist_and_undo_restores_each_exact_version(
    conversion_library,
) -> None:
    first = conversion_library.media_directory / "First.wav"
    second = conversion_library.media_directory / "Second.wav"
    for source in (first, second):
        write_wav(source)
    original_audio = {source: source.read_bytes() for source in (first, second)}
    playlist = first.with_name("Order.m3u8")
    before = b"\xef\xbb\xbf#EXTM3U\r\nFirst.wav\r\nSecond.wav\r\nFirst.wav\r\n"
    playlist.write_bytes(before)
    with closing(AutomationService.open(conversion_library.app_paths)) as service:
        preview = _preview(service, first, second)
        (edit,) = preview["playlist_edits"]
        assert [(entry["line"], entry["after"]) for entry in edit["entries"]] == [
            (2, "First.flac"),
            (3, "Second.flac"),
            (4, "First.flac"),
        ]
        assert playlist.read_bytes() == before
        first_result, second_result = _execute(service, preview)
        assert [first_result["state"], second_result["state"]] == ["COMMITTED", "COMMITTED"]
        final = before.replace(b".wav", b".flac")
        assert playlist.read_bytes() == final
        assert not first.exists() and not second.exists()
        with pytest.raises(ValueError, match="playlist"):
            service.invoke("library.convert_formats.undo", {"operation_id": first_result["id"]})
        assert playlist.read_bytes() == final
        assert not first.exists() and not second.exists()
        for result in (second_result, first_result):
            undo = service.invoke("library.convert_formats.undo", {"operation_id": result["id"]})
            assert undo["state"] == "UNDONE", undo
        assert playlist.read_bytes() == before
        assert all(path.read_bytes() == data for path, data in original_audio.items())


def test_playlist_changed_during_conversion_preview_never_retires_the_source(
    conversion_library,
) -> None:
    source = conversion_library.media_directory / "Track.wav"
    write_wav(source)
    audio = source.read_bytes()
    playlist = source.with_name("Order.m3u")
    playlist.write_bytes(b"Track.wav\n")
    with closing(AutomationService.open(conversion_library.app_paths)) as service:
        preview = _preview(service, source)
        playlist.write_bytes(b"Track.wav\n# edited after preview\n")
        (result,) = _execute(service, preview)
        assert result["state"] == "FAILED", result
        assert "playlist" in result["message"]
    assert source.read_bytes() == audio
    assert not source.with_suffix(".flac").exists()
    assert playlist.read_bytes() == b"Track.wav\n# edited after preview\n"


@pytest.mark.parametrize("lossless_preset", [False, True], ids=["formats", "wav-shorten"])
def test_conversion_leaves_only_the_playlist_that_could_not_be_read(
    conversion_library, monkeypatch: pytest.MonkeyPatch, lossless_preset: bool
) -> None:
    from beatneat.application import playlist_file_updates

    source = conversion_library.media_directory / "Track.wav"
    write_wav(source)
    audio = source.read_bytes()
    ready = source.with_name("Ready.m3u8")
    ready.write_bytes(b"Track.wav\n")
    blocked = source.with_name("Too large.m3u8")
    original_blocked = b"#" + b" " * 40 + b"\nTrack.wav\n"
    blocked.write_bytes(original_blocked)
    monkeypatch.setattr(playlist_file_updates, "MAX_PLAYLIST_BYTES", 32)
    with closing(AutomationService.open(conversion_library.app_paths)) as service:
        if lossless_preset:
            service.update_settings(
                {"lossless_conversion_enabled": True, "lossless_conversion_replace_originals": True}
            )
            preview = service.preview_lossless_conversion([source])
        else:
            preview = _preview(service, source)
        (problem,) = preview["playlist_problems"]
        assert problem["path"] == str(blocked) and "read" in problem["reason"]
        (edit,) = preview["playlist_edits"]
        assert edit["original"]["identity"]["path"] == str(ready)
        with pytest.raises(ValueError, match="Leave these playlists unchanged"):
            if lossless_preset:
                service.execute_lossless_conversion(
                    [source], confirmation_id=preview["confirmation_id"]
                )
            else:
                service.invoke(
                    "library.convert_formats.execute",
                    {"confirmation_id": preview["confirmation_id"]},
                )
        assert source.read_bytes() == audio
        assert ready.read_bytes() == b"Track.wav\n"
        if lossless_preset:
            conversion = service.execute_lossless_conversion(
                [source],
                confirmation_id=preview["confirmation_id"],
                playlist_exception_confirmation_id=preview["playlist_exception_confirmation_id"],
            )
            (item,) = conversion["items"]
            assert item["original_replaced"]
            service.undo_lossless_conversion(item["operation_id"])
        else:
            (item,) = _execute(service, preview)
            assert item["state"] == "COMMITTED", item
            service.invoke("library.convert_formats.undo", {"operation_id": item["id"]})
        assert ready.read_bytes() == b"Track.wav\n"
        assert blocked.read_bytes() == original_blocked
        assert source.read_bytes() == audio


@pytest.mark.parametrize("undo", [False, True], ids=["conversion", "undo"])
@pytest.mark.parametrize("step", ["_publish_without_replace", "_settle_conversion_playlists"])
def test_a_later_start_settles_the_song_and_its_playlist_together(
    conversion_library, monkeypatch: pytest.MonkeyPatch, step: str, undo: bool
) -> None:
    """0.9.9: the last step fails, and so does each try to settle it. Later it works again."""
    from beatneat.application import format_conversion_transactions as conversions

    def refuse(*_arguments: object, **_options: object) -> None:
        raise ValueError("The drive can't do that now.")

    source = conversion_library.media_directory / "Track.wav"
    write_wav(source)
    audio, playlist = source.read_bytes(), source.with_name("Order.m3u")
    playlist.write_bytes(b"Track.wav\n")
    with closing(AutomationService.open(conversion_library.app_paths)) as service:
        preview = _preview(service, source)
        transactions = conversions.FormatConversionTransactions(service.session_factory)
        with monkeypatch.context() as fails:
            if not undo:
                fails.setattr(conversions, step, refuse)
            (result,) = _execute(service, preview)
            if undo:
                fails.setattr(conversions, step, refuse)
                result = service.invoke(
                    "library.convert_formats.undo", {"operation_id": result["id"]}
                )
            held = transactions.journal.entry(result["id"])
            assert held is not None
            assert held.state == ("UNDO_FAILED" if undo else "RECOVERY_REQUIRED"), result
            transactions.recover_pending()
            assert transactions.journal.entry(result["id"]) == held
        assert transactions.recover_pending() == 1
        settled = transactions.journal.entry(result["id"])
        assert settled is not None
        converted = not undo and step == "_settle_conversion_playlists"
        assert settled.state == ("COMMITTED" if converted else "UNDONE" if undo else "FAILED")
        assert source.exists() is not converted
        assert source.with_suffix(".flac").exists() is converted
        assert playlist.read_bytes() == (b"Track.flac\n" if converted else b"Track.wav\n")
        if converted:
            service.invoke("library.convert_formats.undo", {"operation_id": result["id"]})
        assert source.read_bytes() == audio
        assert playlist.read_bytes() == b"Track.wav\n"
    assert not list(source.parent.glob(".*"))
