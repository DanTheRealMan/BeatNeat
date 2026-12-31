"""Repair files: the four audio repairs behind one preview, one confirmation and one Undo."""

from __future__ import annotations

import asyncio
import json
import os
import stat
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from sqlalchemy.exc import OperationalError
from tests.unit.audio import duration_header_fixtures as fx
from tests.unit.automation.test_v08xd_audio_repairs import _service
from tests.unit.automation.test_v0863_audit_false_positives import _aac_m4a, _stale_media_size

from beatneat.application.activity_feed import read_activity
from beatneat.audio import mpeg_header_repair as mhr
from beatneat.automation import repair_files
from beatneat.automation import service as service_module
from beatneat.automation.api import create_api_app
from beatneat.automation.audio_repair_operations import AudioRepairOperations
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.audio_repair_repository import AudioRepairRepository
from beatneat.domain.apply_damage import REPAIR_ORDER

pytestmark = pytest.mark.skipif(not fx.has_ffmpeg(), reason="ffmpeg is not installed")
needs_lame = pytest.mark.skipif(not fx.has_lame(), reason="ffmpeg with libmp3lame is not installed")

_PREVIEW = "audio.repair_files.preview"
_EXECUTE = "audio.repair_files.execute"
_UNDO = "audio.repair_files.undo"
_PARTIAL = 150


def _both(path: Path) -> Path:
    """An MP3 that needs two repairs: a cut-short last frame and one wrong frame checksum."""

    _healthy, damaged = fx.protected_cbr()
    return fx.write(path, fx.tag_bytes() + damaged + damaged[:_PARTIAL] + fx.id3v1())


def _checksum(path: Path) -> Path:
    _healthy, damaged = fx.protected_cbr()
    return fx.write(path, fx.tag_bytes() + damaged + fx.id3v1())


def _healthy(path: Path) -> Path:
    healthy, _damaged = fx.protected_cbr()
    return fx.write(path, fx.tag_bytes() + healthy + fx.id3v1())


def _cut_flac(path: Path) -> Path:
    """A FLAC whose end is missing: encoding it again loses the samples that do not decode."""

    data = fx.flac_with_tags()
    return fx.write(path, data[: len(data) * 4 // 5])


def _other_checksum(path: Path, checksum: bytes | None) -> Path:
    """A FLAC to encode again whose samples all decode, with another checksum of its audio (or
    none), as a file has whose decoder gives other samples than the ones it was made from."""

    data = bytearray(fx.junk_flac(path).read_bytes())
    if checksum is not None:
        # fLaC, the block's header, then STREAMINFO: 34 bytes that end with the MD5.
        data[8 + 18 : 8 + 34] = checksum
    return fx.write(path, bytes(data))


@pytest.fixture
def opened(tmp_path: Path) -> Iterator[Callable[..., AutomationService]]:
    """Open the service once the songs are written; it scans them."""

    services: list[AutomationService] = []

    def make(**settings: Any) -> AutomationService:
        services.append(_service(tmp_path, **settings))
        return services[-1]

    yield make
    for service in services:
        service.close()


def _args(*paths: Path, **more: Any) -> dict[str, Any]:
    return {"paths": [str(path) for path in paths], **more}


def _confirmed(service: AutomationService, *paths: Path, **more: Any) -> dict[str, Any]:
    args = _args(*paths, **more)
    preview = service.invoke(_PREVIEW, args)
    assert preview["executable"], preview
    return {**args, "confirmation_id": preview["confirmation_id"]}


def _kinds(file: dict[str, Any], status: str = "ready") -> list[str]:
    return [step["kind"] for step in file["repairs"] if step["status"] == status]


def _library_state(service: AutomationService, path: Path) -> str:
    from beatneat.db.repositories import InventoryRepository

    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
        assert record is not None
        there = path.stat()
        assert (record.size_bytes, record.modified_time_ns) == (there.st_size, there.st_mtime_ns)
        return str(record.audio_integrity_state)


# ---- the preview --------------------------------------------------------------------------------


def test_the_repairs_run_in_the_order_apply_uses() -> None:
    assert repair_files.KINDS == (
        "final_frames",
        "duration_header",
        "flac_rebuild",
        "mp4_container",
    )
    assert [kind for kind in REPAIR_ORDER if kind in repair_files.KINDS] == list(repair_files.KINDS)


def test_one_preview_lists_the_repairs_of_every_format_and_changes_nothing(
    tmp_path: Path, opened
) -> None:
    music = tmp_path / "Music"
    both, fine = _both(music / "both.mp3"), _healthy(music / "fine.mp3")
    flac = fx.stray_padding_flac(music / "padding.flac")
    video = _aac_m4a(music / "size.m4a")
    _stale_media_size(video)
    other = fx.write(music / "other.ogg", b"OggS" + bytes(200))
    songs = (both, fine, flac, video, other)
    before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in songs}
    service = opened()

    preview = service.invoke(_PREVIEW, _args(*songs))

    files = {Path(item["path"]).name: item for item in preview["items"]}
    assert files["both.mp3"]["status"] == "ready"
    assert _kinds(files["both.mp3"]) == ["final_frames", "duration_header"]
    trim, header = files["both.mp3"]["repairs"]
    assert trim["plan"]["removed_bytes"] == _PARTIAL
    # The second repair is planned for the file as the first one leaves it.
    assert header["plan"]["mpeg_checksums_repaired"] == 1
    assert header["after_repair"] == "final_frames"
    assert files["fine.mp3"]["status"] == "not_needed"
    assert _kinds(files["fine.mp3"], "not_needed") == ["final_frames", "duration_header"]
    assert _kinds(files["padding.flac"]) == ["flac_rebuild"]
    assert _kinds(files["size.m4a"]) == ["mp4_container"]
    assert (files["other.ogg"]["status"], files["other.ogg"]["repairs"]) == ("skipped", [])
    assert (preview["count"], preview["ready_count"], preview["repair_count"]) == (5, 3, 4)
    assert preview["recovery_capacity"]["allowed"] is True
    assert preview["media_changed"] is False
    assert {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in songs} == before
    assert "repair-preview" not in json.dumps(preview)  # no temporary name reaches a person
    assert not list(service.paths.cache_dir.glob("repair-preview-*"))
    # Asking again without a change gives the same confirmation.
    again = service.invoke(_PREVIEW, _args(*songs))
    assert again["confirmation_id"] == preview["confirmation_id"]


def test_only_the_chosen_repairs_are_offered(tmp_path: Path, opened) -> None:
    song = _both(tmp_path / "Music" / "both.mp3")
    flac = fx.stray_padding_flac(tmp_path / "Music" / "padding.flac")
    service = opened()
    preview = service.invoke(_PREVIEW, _args(song, flac, repairs=["final_frames"]))
    first, second = preview["items"]
    assert _kinds(first) == ["final_frames"] and len(first["repairs"]) == 1
    assert (second["status"], second["reason"]) == ("skipped", "repair_not_chosen")
    with pytest.raises(ValueError, match="Choose repairs from"):
        service.invoke(_PREVIEW, _args(song, repairs=["mp2_conversion"]))
    with pytest.raises(ValueError, match="Choose repairs from"):
        service.invoke(_PREVIEW, _args(song, repairs=[]))
    confirmed = {**_args(song, flac), "confirmation_id": preview["confirmation_id"]}
    with pytest.raises(ValueError, match="Check them again"):
        service.invoke(_EXECUTE, confirmed)  # not the repairs that were confirmed
    result = service.invoke(_EXECUTE, {**confirmed, "repairs": ["final_frames"]})
    assert result["repaired_count"] == 1
    assert _kinds(service.invoke(_PREVIEW, _args(song))["items"][0]) == ["duration_header"]


def test_a_protected_song_and_a_missing_backup_folder_are_named_before_anything_runs(
    tmp_path: Path, opened
) -> None:
    song = _both(tmp_path / "Music" / "both.mp3")
    service = opened()
    song.chmod(stat.S_IREAD)
    try:
        (item,) = service.invoke(_PREVIEW, _args(song))["items"]
        assert (item["status"], item["reason"]) == ("refused", "write_protected")
        assert "Remove the protection" in item["error"]
    finally:
        song.chmod(stat.S_IREAD | stat.S_IWRITE)
    service.update_settings({"backup_directory": None})
    preview = service.invoke(_PREVIEW, _args(song))
    (item,) = preview["items"]
    assert (item["status"], item["reason"]) == ("refused", "no_backup_directory")
    assert preview["confirmation_id"] is None and preview["executable"] is False


# ---- the repair ---------------------------------------------------------------------------------


@pytest.mark.parametrize("strategy", ["database_history", "full_file"])
def test_each_repair_keeps_its_own_backup_and_undo_gives_back_the_exact_file(
    tmp_path: Path, opened, strategy: str
) -> None:
    music = tmp_path / "Music"
    both = _both(music / "both.mp3")
    flac = fx.stray_padding_flac(music / "padding.flac")
    video = _aac_m4a(music / "size.m4a")
    _stale_media_size(video)
    fine = _healthy(music / "fine.mp3")
    songs = (both, flac, video, fine)
    originals = {path: path.read_bytes() for path in songs}
    service = opened(backup_strategy=strategy)

    result = service.invoke(_EXECUTE, _confirmed(service, *songs))

    assert result["repaired_count"] == 3 and result["failed_count"] == 0, result
    assert [file["state"] for file in result["results"]] == ["repaired"] * 3
    assert [Path(item["path"]).name for item in result["not_ready"]] == ["fine.mp3"]
    trim, header = result["results"][0]["repairs"]
    assert (trim["kind"], header["kind"]) == ("final_frames", "duration_header")
    # The second repair began with exactly what the first one left, and kept a copy of that.
    trimmed = originals[both].replace(fx.protected_cbr()[1][:_PARTIAL] + fx.id3v1(), fx.id3v1())
    assert trim["after_sha256"] == header["before_sha256"]
    assert Path(header["recovery_path"]).read_bytes() == trimmed
    assert both.read_bytes() == fx.tag_bytes() + fx.protected_cbr()[0] + fx.id3v1()
    with service.session_factory() as session:
        receipt = AudioRepairRepository(session).get(trim["operation_id"])
    assert receipt is not None and receipt.undoable
    if strategy == "full_file":
        assert receipt.backup_path is not None
        assert receipt.backup_path.read_bytes() == originals[both]
    for path in songs[:3]:
        assert _library_state(service, path) in {"pass", "attention"}, path
    assert service.invoke(_PREVIEW, _args(*songs))["ready_count"] == 0

    # Undo is the list of the receipts, newest first.
    undo = result["undo"]
    assert undo["operation"] == _UNDO
    ids = [step["operation_id"] for file in result["results"] for step in file["repairs"]]
    assert undo["arguments"] == {"operation_ids": ids[::-1]}
    undone = service.invoke(_UNDO, undo["arguments"])
    assert (undone["undone_count"], undone["status"]) == (4, "completed"), undone
    assert [item["operation_id"] for item in undone["results"]] == ids[::-1]
    assert {path: path.read_bytes() for path in songs} == originals
    # Asked again, nothing is done twice.
    again = service.invoke(_UNDO, undo["arguments"])
    assert (again["undone_count"], again["already_undone_count"]) == (0, 4)
    assert again["media_changed"] is False


def test_the_older_undo_operations_and_activity_know_every_receipt(tmp_path: Path, opened) -> None:
    song = _both(tmp_path / "Music" / "both.mp3")
    original = song.read_bytes()
    service = opened()
    result = service.invoke(_EXECUTE, _confirmed(service, song))
    trim, header = result["results"][0]["repairs"]
    rows = read_activity(service.session_factory).entries
    shown = {operation_id for row in rows for operation_id in row.operation_ids}
    assert {trim["operation_id"], header["operation_id"]} <= shown
    assert header["undo_operation"] == "audio.lossless_repairs.undo"
    assert trim["undo_operation"] == "audio.repair.undo"
    undone = service.invoke(header["undo_operation"], {"repair_ids": [header["operation_id"]]})
    assert undone["undone_count"] == 1
    service.invoke(trim["undo_operation"], {"operation_id": trim["operation_id"]})
    assert song.read_bytes() == original
    assert service.invoke(_UNDO, result["undo"]["arguments"])["already_undone_count"] == 2


def test_a_confirmation_works_once_and_is_refused_after_any_change(tmp_path: Path, opened) -> None:
    song = _both(tmp_path / "Music" / "both.mp3")
    other = _checksum(tmp_path / "Music" / "checksum.mp3")
    original = song.read_bytes()
    service = opened()
    confirmed = _confirmed(service, song, other)
    refused = pytest.raises(ValueError, match="Check them again")
    with refused:
        service.invoke(_EXECUTE, {**confirmed, "paths": [str(song)]})  # fewer songs
    with refused:
        service.invoke(_EXECUTE, {**confirmed, "confirmation_id": "0" * 32})
    there = other.stat()
    os.utime(other, ns=(there.st_atime_ns, there.st_mtime_ns + 5_000_000_000))
    with refused:
        service.invoke(_EXECUTE, confirmed)  # the file changed
    os.utime(other, ns=(there.st_atime_ns, there.st_mtime_ns))
    (tmp_path / "elsewhere").mkdir()
    service.update_settings({"backup_directory": str(tmp_path / "elsewhere")})
    with refused:
        service.invoke(_EXECUTE, confirmed)  # the backup folder changed
    service.update_settings({"backup_directory": str(tmp_path / "backups")})
    assert song.read_bytes() == original
    result = service.invoke(_EXECUTE, confirmed)
    assert result["repaired_count"] == 2
    service.invoke(_UNDO, result["undo"]["arguments"])
    assert song.read_bytes() == original
    os.utime(other, ns=(there.st_atime_ns, there.st_mtime_ns))
    with refused:
        service.invoke(_EXECUTE, confirmed)  # used, although every file is as it was
    assert song.read_bytes() == original


# ---- repairs that may lose audio ----------------------------------------------------------------


def test_a_flac_that_would_lose_audio_waits_for_a_choice_of_its_own(tmp_path: Path, opened) -> None:
    cut = _cut_flac(tmp_path / "Music" / "cut.flac")
    second = _cut_flac(tmp_path / "Music" / "second.flac")
    fine = fx.stray_padding_flac(tmp_path / "Music" / "padding.flac")
    originals = {path: path.read_bytes() for path in (cut, second)}
    service = opened()
    preview = service.invoke(_PREVIEW, _args(cut, second, fine))
    waiting = preview["items"][0]
    assert (waiting["status"], waiting["reason"]) == ("needs_choice", "may_lose_audio")
    assert waiting["repairs"][0]["plan"]["dropped_samples"] > 0
    assert (preview["ready_count"], preview["needs_choice_count"]) == (1, 2)
    # One choice covers one song; a song without it stays as it is.
    confirmed = _confirmed(service, cut, second, fine, accept_possible_loss=[str(cut)])
    result = service.invoke(_EXECUTE, confirmed)
    assert result["repaired_count"] == 2
    assert [item["status"] for item in result["not_ready"]] == ["needs_choice"]
    assert cut.read_bytes() != originals[cut] and second.read_bytes() == originals[second]
    service.invoke(_UNDO, result["undo"]["arguments"])
    assert cut.read_bytes() == originals[cut]


@pytest.mark.parametrize(
    ("checksum", "told"),
    [(b"\x5a" * 16, "does not match the file's own checksum"), (bytes(16), "no checksum")],
    ids=["another checksum", "no checksum"],
)
def test_a_flac_whose_audio_nobody_can_vouch_for_waits_for_a_choice(
    tmp_path: Path, opened, checksum: bytes, told: str
) -> None:
    """The new file gets a new checksum, so encoding it again would hide the damage for good."""

    music = tmp_path / "Music"
    song = _other_checksum(music / "wrong.flac", checksum)
    proven = _other_checksum(music / "proven.flac", None)
    original = song.read_bytes()
    service = opened()
    preview = service.invoke(_PREVIEW, _args(song, proven))
    waiting, fine = preview["items"]
    plan = waiting["repairs"][0]["plan"]
    assert (plan["method"], plan["dropped_samples"]) == ("re_encode", 0)
    assert (waiting["status"], waiting["reason"]) == ("needs_choice", "may_lose_audio")
    assert told in plan["message"]
    assert fine["status"] == "ready"
    assert "own checksum" in fine["repairs"][0]["plan"]["message"]
    left = service.invoke(_EXECUTE, _confirmed(service, song, proven))
    assert [item["path"] for item in left["not_ready"]] == [str(song)]
    assert song.read_bytes() == original

    confirmed = _confirmed(service, song, accept_possible_loss=[str(song)])
    result = service.invoke(_EXECUTE, confirmed)
    assert result["repaired_count"] == 1
    service.invoke(_UNDO, result["undo"]["arguments"])
    assert song.read_bytes() == original


def test_no_flac_that_decodes_to_other_audio_is_repaired_without_asking(
    tmp_path: Path, opened
) -> None:
    """Changed bytes in many places: ffmpeg fills in what it cannot read, often with the full
    number of samples and mostly without a word. No such file is called complete."""

    whole = fx.flac_with_tags()
    right, _errors = fx.decode(fx.write(tmp_path / "whole.flac", whole))
    songs = []
    for number in range(24):
        damaged = bytearray(whole)
        at = len(whole) // 4 + number * len(whole) // 40
        length = (1, 4, 64)[number % 3]
        damaged[at : at + length] = bytes(byte ^ 0x5A for byte in damaged[at : at + length])
        songs.append(fx.write(tmp_path / "Music" / f"{number:02}.flac", bytes(damaged)))
    preview = opened().invoke(_PREVIEW, _args(*songs))
    left_out = 0
    for song, item in zip(songs, preview["items"], strict=True):
        if item["status"] == "ready":
            (repair,) = item["repairs"]
            assert (
                repair["plan"]["method"] == "metadata_block_repair" or fx.decode(song)[0] == right
            )
        assert item["status"] != "not_needed" or fx.decode(song)[0] == right
        # Which of the two depends on what this ffmpeg reports of the damage.
        left_out += item["status"] in {"needs_choice", "refused"}
    assert left_out


@needs_lame
def test_an_mp3_with_an_uncertain_gap_is_left_out_whole_until_it_is_chosen(
    tmp_path: Path, opened
) -> None:
    # The gap is far from the end, where the last frame is looked for.
    frames = fx._encoded_frames(60, ("-b:a", "128k"))
    layout = mhr.read_layout(frames)
    assert layout is not None
    at = layout.frame_offsets[50]
    song = fx.write(
        tmp_path / "Music" / "gap.mp3",
        fx.tag_bytes() + frames[:at] + bytes(100) + frames[at:] + frames[:_PARTIAL],
    )
    original = song.read_bytes()
    service = opened()
    (item,) = service.invoke(_PREVIEW, _args(song))["items"]
    # The harmless repair of the same song waits, too: a song is confirmed as a whole.
    assert item["status"] == "needs_choice"
    assert [step["status"] for step in item["repairs"]] == ["ready", "needs_choice"]
    result = service.invoke(_EXECUTE, _confirmed(service, song, accept_possible_loss=[str(song)]))
    assert result["repaired_count"] == 1, result
    assert len(result["undo"]["arguments"]["operation_ids"]) == 2
    service.invoke(_UNDO, result["undo"]["arguments"])
    assert song.read_bytes() == original


def test_choices_that_do_not_fit_the_songs_are_refused(tmp_path: Path, opened) -> None:
    cut = _cut_flac(tmp_path / "Music" / "cut.flac")
    ready = _checksum(tmp_path / "Music" / "checksum.mp3")
    fine = _healthy(tmp_path / "Music" / "fine.mp3")
    service = opened()
    for chosen in ([ready], [cut, cut], [fine, ready], [tmp_path / "Music" / "unknown.mp3"]):
        accepted = [str(path) for path in chosen]
        with pytest.raises(ValueError, match="possible audio loss"):
            service.invoke(_PREVIEW, _args(cut, ready, fine, accept_possible_loss=accepted))
    # A song that needs nothing any more is no reason to refuse: Continue sends its choices again.
    accepted = [str(cut), str(fine)]
    preview = service.invoke(_PREVIEW, _args(cut, ready, fine, accept_possible_loss=accepted))
    assert preview["ready_count"] == 2


# ---- a stop, and a repair that fails -------------------------------------------------------------


def test_a_stop_between_two_repairs_of_a_song_is_safe(tmp_path: Path, opened) -> None:
    song = _both(tmp_path / "Music" / "both.mp3")
    later = _checksum(tmp_path / "Music" / "later.mp3")
    originals = {path: path.read_bytes() for path in (song, later)}
    service = opened()
    confirmed = _confirmed(service, song, later)

    def cancelled() -> bool:  # as soon as the first repair of the first song is done
        return song.read_bytes() != originals[song]

    result = service.execute_repair_files(
        [song, later], confirmation_id=confirmed["confirmation_id"], is_cancelled=cancelled
    )

    first, second = result["results"]
    assert (first["state"], second["state"]) == ("stopped", "not_started")
    trim, header = first["repairs"]
    assert (trim["state"], header["state"]) == ("repaired", "not_started")
    assert later.read_bytes() == originals[later]
    # The song is whole: it plays, the Library follows it, and what is left can be done later.
    _healthy_frames, damaged = fx.protected_cbr()
    assert song.read_bytes() == fx.tag_bytes() + damaged + fx.id3v1()
    _library_state(service, song)
    assert result["undo"]["arguments"] == {"operation_ids": [trim["operation_id"]]}
    rest = service.invoke(_EXECUTE, _confirmed(service, song, later))
    assert rest["repaired_count"] == 2
    assert [step["kind"] for step in rest["results"][0]["repairs"]] == ["duration_header"]
    # Both runs' receipts undo together, whatever order they are named in.
    ids = [
        *result["undo"]["arguments"]["operation_ids"],
        *rest["undo"]["arguments"]["operation_ids"],
    ]
    assert service.invoke(_UNDO, {"operation_ids": ids})["undone_count"] == 3
    assert {path: path.read_bytes() for path in originals} == originals


def test_a_program_that_ends_between_two_repairs_leaves_a_whole_song_with_its_undo(
    tmp_path: Path, opened, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _both(tmp_path / "Music" / "both.mp3")
    original = song.read_bytes()
    service = opened()
    confirmed = _confirmed(service, song)

    def ended(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise KeyboardInterrupt

    with monkeypatch.context() as patched:
        patched.setattr(AudioRepairOperations, "repair_one", ended)
        with pytest.raises(KeyboardInterrupt):
            service.invoke(_EXECUTE, confirmed)
    service.close()
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as next_start:
        _healthy_frames, damaged = fx.protected_cbr()
        assert song.read_bytes() == fx.tag_bytes() + damaged + fx.id3v1()
        _library_state(next_start, song)
        assert _kinds(next_start.invoke(_PREVIEW, _args(song))["items"][0]) == ["duration_header"]
        with next_start.session_factory() as session:
            (trim,) = AudioRepairRepository(session).list_for_path(song)
        rows = read_activity(next_start.session_factory).entries
        assert any(trim.operation_id in row.operation_ids for row in rows)
        undone = next_start.invoke(_UNDO, {"operation_ids": [trim.operation_id]})
        assert undone["undone_count"] == 1
        assert song.read_bytes() == original


def test_a_second_repair_that_fails_keeps_the_first_and_the_other_songs_go_on(
    tmp_path: Path, opened, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _both(tmp_path / "Music" / "both.mp3")
    later = fx.stray_padding_flac(tmp_path / "Music" / "padding.flac")
    originals = {path: path.read_bytes() for path in (song, later)}
    service = opened()
    confirmed = _confirmed(service, song, later)

    def refuse(*_args: Any) -> dict[str, Any]:
        raise OSError("the disk said no")

    monkeypatch.setattr(AudioRepairOperations, "_stage_duration_header", refuse)
    result = service.invoke(_EXECUTE, confirmed)
    first, second = result["results"]
    assert (first["state"], second["state"]) == ("partly_repaired", "repaired")
    assert [step["state"] for step in first["repairs"]] == ["repaired", "failed"]
    assert "the disk said no" in first["error"]
    assert (result["repaired_count"], result["partly_repaired_count"]) == (1, 1)
    # Undo covers what was repaired, and only that.
    trim = first["repairs"][0]["operation_id"]
    assert result["undo"]["arguments"]["operation_ids"][-1] == trim
    assert len(result["undo"]["arguments"]["operation_ids"]) == 2
    service.invoke(_UNDO, result["undo"]["arguments"])
    assert {path: path.read_bytes() for path in originals} == originals


def test_a_song_that_changes_between_its_two_repairs_is_left_as_it_is(
    tmp_path: Path, opened, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _both(tmp_path / "Music" / "both.mp3")
    service = opened()
    confirmed = _confirmed(service, song)
    trim = service._repair_truncated_frame_with_result

    def trim_then_somebody_writes(path: Path, **known: Any) -> Any:
        done = trim(path, **known)
        path.write_bytes(path.read_bytes() + b"changed by somebody")
        return done

    monkeypatch.setattr(service, "_repair_truncated_frame_with_result", trim_then_somebody_writes)
    result = service.invoke(_EXECUTE, confirmed)
    (file,) = result["results"]
    assert file["state"] == "partly_repaired"
    assert "changed after its first repair" in file["error"]
    assert song.read_bytes().endswith(b"changed by somebody")


def test_the_second_repair_waits_when_the_library_could_not_follow_the_first(
    tmp_path: Path, opened, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _both(tmp_path / "Music" / "both.mp3")
    service = opened()
    confirmed = _confirmed(service, song)
    monkeypatch.setattr(service, "_project_repaired_source", lambda _operation: False)
    result = service.invoke(_EXECUTE, confirmed)
    (file,) = result["results"]
    assert [step["state"] for step in file["repairs"]] == ["repaired", "not_started"]
    assert "Library" in file["error"]
    assert len(result["undo"]["arguments"]["operation_ids"]) == 1


def test_the_next_run_lets_the_library_follow_the_trim_before_the_header_repair(
    tmp_path: Path, opened, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Otherwise the song would be scanned as a new file, without its approval and research."""

    song = _both(tmp_path / "Music" / "both.mp3")
    service = opened()
    with monkeypatch.context() as patched:
        patched.setattr(service, "_project_repaired_source", lambda _operation: False)
        service.invoke(_EXECUTE, _confirmed(service, song))
    trimmed = song.read_bytes()

    with monkeypatch.context() as patched:
        patched.setattr(service_module, "complete_receipt", lambda *_args: False)
        (owed,) = service.invoke(_EXECUTE, _confirmed(service, song))["results"]
    assert owed["state"] == "failed"
    assert "earlier repair of this file is not finished" in owed["error"]
    assert song.read_bytes() == trimmed

    (done,) = service.invoke(_EXECUTE, _confirmed(service, song))["results"]
    assert done["state"] == "repaired"
    assert done["repairs"][0]["registration"]["inventory"] == "projected"
    _library_state(service, song)


@pytest.mark.parametrize("readable", [True, False], ids=["receipt", "no receipt to read"])
def test_a_trim_that_could_not_be_recorded_as_done_is_reported_with_its_undo(
    tmp_path: Path, opened, monkeypatch: pytest.MonkeyPatch, readable: bool
) -> None:
    song = _both(tmp_path / "Music" / "both.mp3")
    later = _checksum(tmp_path / "Music" / "later.mp3")
    original = song.read_bytes()
    service = opened()
    confirmed = _confirmed(service, song, later)

    def locked(*_args: Any) -> bool:
        raise OperationalError("UPDATE", {}, Exception("database is locked"))

    with monkeypatch.context() as patched:
        patched.setattr(AudioRepairRepository, "finish", locked)
        if not readable:
            patched.setattr(AudioRepairRepository, "get", locked)
        result = service.invoke(_EXECUTE, confirmed)

    assert song.read_bytes() != original  # the trim has happened
    file, other = result["results"]
    trim, header = file["repairs"]
    assert (file["state"], other["state"]) == ("unfinished", "repaired")
    assert (trim["state"], header["state"]) == ("unfinished", "not_started")
    assert trim["undo_operation"] == "audio.repair.undo"
    assert result["unfinished_count"] == 1 and result["media_changed"] is True
    assert str(song) in result["next_step"]["arguments"]["paths"]
    ids = result["undo"]["arguments"]["operation_ids"]
    assert ids[-1] == trim["operation_id"] and len(ids) == 2
    undone = service.invoke(_UNDO, {"operation_ids": ids})
    assert undone["undone_count"] == 2
    assert song.read_bytes() == original
    _library_state(service, song)


def test_an_error_before_the_trim_leaves_the_song_as_it_was(
    tmp_path: Path, opened, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _both(tmp_path / "Music" / "both.mp3")
    original = song.read_bytes()
    service = opened()
    confirmed = _confirmed(service, song)

    def fails(*_args: Any, **_known: Any) -> Any:
        raise RuntimeError("the worker is gone")

    monkeypatch.setattr(service_module, "repair_truncated_final_frame", fails)
    result = service.invoke(_EXECUTE, confirmed)
    assert result["results"][0]["state"] == "failed"
    assert (result["undo"], result["media_changed"]) == (None, False)
    assert song.read_bytes() == original


# ---- Undo ---------------------------------------------------------------------------------------


def test_undo_keeps_the_older_repair_of_a_song_when_the_newer_one_cannot_go_back(
    tmp_path: Path, opened
) -> None:
    song = _both(tmp_path / "Music" / "both.mp3")
    later = _checksum(tmp_path / "Music" / "later.mp3")
    original = later.read_bytes()
    service = opened()
    result = service.invoke(_EXECUTE, _confirmed(service, song, later))
    song.write_bytes(song.read_bytes() + b"edited since")
    undone = service.invoke(_UNDO, result["undo"]["arguments"])
    assert (undone["undone_count"], undone["failed_count"]) == (1, 2)
    assert undone["status"] == "partial"
    assert later.read_bytes() == original
    header, trim = undone["results"][1:]
    assert "changed" in header["error"]
    assert "newer repair of this song" in trim["error"]
    assert song.read_bytes().endswith(b"edited since")


def test_undo_refuses_anything_but_these_repairs_before_it_starts(tmp_path: Path, opened) -> None:
    song = _checksum(tmp_path / "Music" / "checksum.mp3")
    service = opened()
    result = service.invoke(_EXECUTE, _confirmed(service, song))
    repaired = song.read_bytes()
    (known,) = result["undo"]["arguments"]["operation_ids"]
    with pytest.raises(ValueError, match="only repairs"):
        service.invoke(_UNDO, {"operation_ids": [known, "0" * 32]})
    with pytest.raises(ValueError, match="only once"):
        service.invoke(_UNDO, {"operation_ids": [known, known]})
    with pytest.raises(ValueError, match="at least one repair"):
        service.invoke(_UNDO, {"operation_ids": []})
    assert song.read_bytes() == repaired


def test_a_stopped_undo_leaves_the_rest_for_the_next_one(tmp_path: Path, opened) -> None:
    song = _both(tmp_path / "Music" / "both.mp3")
    original = song.read_bytes()
    service = opened()
    result = service.invoke(_EXECUTE, _confirmed(service, song))
    repaired = song.read_bytes()
    ids = result["undo"]["arguments"]["operation_ids"]
    undone = service.undo_repair_files(ids, is_cancelled=lambda: song.read_bytes() != repaired)
    assert (undone["status"], undone["undone_count"], undone["not_started_count"]) == (
        "stopped",
        1,
        1,
    )
    rest = service.invoke(_UNDO, {"operation_ids": ids})
    assert (rest["undone_count"], rest["already_undone_count"]) == (1, 1)
    assert song.read_bytes() == original


# ---- as a run, and across the interfaces ---------------------------------------------------------


def test_a_paused_run_says_which_songs_are_left_and_continues_with_a_new_preview(
    tmp_path: Path, opened, monkeypatch: pytest.MonkeyPatch
) -> None:
    music = tmp_path / "Music"
    song, later, fine = (
        _both(music / "both.mp3"),
        _checksum(music / "later.mp3"),
        _healthy(music / "fine.mp3"),
    )
    originals = {path: path.read_bytes() for path in (song, later, fine)}
    service = opened()
    confirmed = _confirmed(service, song, later, fine)
    trim = service._repair_truncated_frame_with_result
    trimmed, release = Event(), Event()

    def trim_and_wait(path: Path, **known: Any) -> Any:
        done = trim(path, **known)
        trimmed.set()
        assert release.wait(20)
        return done

    monkeypatch.setattr(service, "_repair_truncated_frame_with_result", trim_and_wait)
    service.operation_runs.background = True
    run_id = service.submit_operation_run(_EXECUTE, confirmed)["run_id"]
    try:
        assert trimmed.wait(20)
        service.pause_operation_run(run_id)
    finally:
        release.set()
    paused = service.get_operation_run(run_id, wait_seconds=30)
    assert paused["status"] == "paused", paused
    states = {Path(item["item"]).name: item["state"] for item in paused["items"]}
    assert states == {"both.mp3": "pending", "later.mp3": "pending", "fine.mp3": "completed"}
    service.operation_runs.background = False
    again = _confirmed(service, song, later, fine)
    service.resume_operation_run(run_id, arguments={"confirmation_id": again["confirmation_id"]})
    completed = service.get_operation_run(run_id, wait_seconds=30)
    assert completed["status"] == "completed", completed
    assert {item["state"] for item in completed["items"]} == {"completed"}
    ids = [
        *completed["result"]["undo"]["arguments"]["operation_ids"],
        *paused["result"]["undo"]["arguments"]["operation_ids"],
    ]
    undo = service.submit_operation_run(_UNDO, {"operation_ids": ids})
    undone = service.get_operation_run(undo["run_id"], wait_seconds=30)
    assert undone["result"]["undone_count"] == 3, undone
    assert {path: path.read_bytes() for path in originals} == originals


def test_a_run_reports_left_out_and_partly_repaired_songs(
    tmp_path: Path, opened, monkeypatch: pytest.MonkeyPatch
) -> None:
    music = tmp_path / "Music"
    song, cut = _both(music / "both.mp3"), _cut_flac(music / "cut.flac")
    other = fx.write(music / "other.ogg", b"OggS" + bytes(200))
    service = opened()
    confirmed = _confirmed(service, song, cut, other)

    def refuse(*_args: Any) -> dict[str, Any]:
        raise OSError("the disk said no")

    monkeypatch.setattr(AudioRepairOperations, "_stage_duration_header", refuse)
    run_id = service.submit_operation_run(_EXECUTE, confirmed)["run_id"]
    run = service.get_operation_run(run_id, wait_seconds=30)
    assert run["status"] == "completed", run
    states = {Path(item["item"]).name: item["state"] for item in run["items"]}
    assert states == {"both.mp3": "failed", "cut.flac": "skipped", "other.ogg": "skipped"}


@pytest.mark.allow_loopback
def test_repair_files_crosses_http_mcp_and_the_command_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    song = _both(tmp_path / "Music" / "both.mp3")
    cut = _cut_flac(tmp_path / "Music" / "cut.flac")
    originals = {path: path.read_bytes() for path in (song, cut)}
    args = _args(song, cut, accept_possible_loss=[str(cut)])
    headers = {"Authorization": "Bearer fixture-repair-files"}
    url = "/v1/audio/repair-files/"
    with closing(_service(tmp_path)) as service:
        direct = service.invoke(_PREVIEW, args)
        with TestClient(create_api_app(service, api_token="fixture-repair-files")) as client:
            reply = client.post(url + "preview", json=args, headers=headers)
            assert reply.status_code == 200, reply.text
            assert reply.json()["confirmation_id"] == direct["confirmation_id"]
            confirmed = {**args, "confirmation_id": direct["confirmation_id"]}
            done = client.post(url + "execute", json=confirmed, headers=headers)
            assert done.status_code == 200 and done.json()["repaired_count"] == 2, done.text
            used = client.post(url + "execute", json=confirmed, headers=headers)
            assert used.status_code == 400 and "Check them again" in used.text
            undone = client.post(
                url + "undo", json=done.json()["undo"]["arguments"], headers=headers
            )
            assert undone.status_code == 200 and undone.json()["undone_count"] == 3, undone.text
        assert {path: path.read_bytes() for path in originals} == originals

        async def typed() -> dict[str, Any]:
            async with Client(create_mcp_server(service)) as client:

                async def call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
                    answer = await client.call_tool(f"audio_repair_files_{name}", arguments)
                    assert answer.is_error is False, answer
                    return dict(answer.structured_content or {})

                preview = await call("preview", args)
                confirmed = {**args, "confirmation_id": preview["confirmation_id"]}
                result = await call("execute", confirmed)
                assert result["repaired_count"] == 2
                return await call("undo", result["undo"]["arguments"])

        assert asyncio.run(typed())["undone_count"] == 3
    assert {path: path.read_bytes() for path in originals} == originals
    app = AppPaths.from_base(tmp_path / "app")
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: app))
    capsys.readouterr()
    assert main(["automation", "call", _PREVIEW, "--input", json.dumps(args)]) == 0
    assert json.loads(capsys.readouterr().out)["ready_count"] == 2


# ---- a long preview (0.9.10) --------------------------------------------------------------------


def test_the_preview_names_each_song_as_it_reads_and_stops_between_two(
    tmp_path: Path, opened: Callable[..., AutomationService]
) -> None:
    music = tmp_path / "Music"
    songs = [_checksum(music / f"{name}.mp3") for name in ("a", "b", "c")]
    service = opened()
    said: list[tuple[int, int, str]] = []
    service.preview_repair_files(songs, progress=lambda *step: said.append(step))
    assert said == [(0, 3, "a.mp3"), (1, 3, "b.mp3"), (2, 3, "c.mp3"), (3, 3, "done")]

    said.clear()
    stopped = service.preview_repair_files(
        songs, progress=lambda *step: said.append(step), is_cancelled=lambda: len(said) == 2
    )
    assert stopped["cancelled"] is True and stopped["confirmation_id"] is None
    assert said == [(0, 3, "a.mp3"), (1, 3, "b.mp3")]


def test_the_preview_can_be_a_run_that_changes_nothing(
    tmp_path: Path, opened: Callable[..., AutomationService]
) -> None:
    from beatneat.application.run_names import RUN_KINDS
    from beatneat.automation.runs import RUN_SPECS

    song = _checksum(tmp_path / "Music" / "song.mp3")
    before = song.read_bytes()
    service = opened()
    spec = RUN_SPECS[_PREVIEW]
    assert (spec.hooks, spec.stop, spec.resume) == ("items", "between_items", "all")
    assert RUN_KINDS[_PREVIEW].name == "Looking at songs to repair"
    run = service.submit_operation_run(_PREVIEW, _args(song))
    done = service.get_operation_run(run["run_id"], wait_seconds=30.0)
    assert done["status"] == "completed" and done["result"]["executable"] is True
    assert song.read_bytes() == before
