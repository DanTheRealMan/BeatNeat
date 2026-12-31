"""0.9.10: Format conversion says how many files of each kind a choice holds, and its plan shows how
far it is and stops between two files. Generated audio only."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.unit.application.lossless_conversion_support import write_wav
from tests.unit.audio.test_v0910_conversion_proof import _tune, _wav

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.automation import format_conversion_operations as operations
from beatneat.automation.service import AutomationService
from beatneat.db.models import InventoryRecordModel
from beatneat.ui.album_picture_undo import PictureControls
from beatneat.ui.tool_server_service import ToolServerService

PLAN = "library.convert_formats.plan"
PREVIEW = "library.convert_formats.preview"


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, Path]]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-counts")
    service = AutomationService.open(seeded.app_paths)
    try:
        yield service, seeded.media_directory
    finally:
        service.close()


def test_a_plan_counts_each_kind_of_file(library: tuple[AutomationService, Path]) -> None:
    service, music = library
    folder = music / "Tapes"
    folder.mkdir()
    for name in ("One.wav", "Two.WAV", "Three.shn", "Four.flac", "Notes.txt", "._One.wav"):
        (folder / name).write_bytes(b"")
    plan = service.invoke(PLAN, {"request": {"scope": {"folder": str(folder)}}})
    assert plan["extensions"] == {".flac": 1, ".shn": 1, ".wav": 2}
    assert (plan["total"], plan["same_extension_count"], plan["potential_count"]) == (4, 1, 3)
    chosen = {"scope": {"folder": str(folder), "suffixes": ["wav"]}}
    assert service.invoke(PLAN, {"request": chosen})["extensions"] == {".wav": 2}


def test_the_whole_library_is_counted_from_its_names(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music = library
    with service.session_factory() as session:
        stored = session.scalars(
            select(InventoryRecordModel.path).where(InventoryRecordModel.status != "unavailable")
        )
        names = [Path(path).suffix.casefold() for path in stored]

    def no_paths(*_args: object, **_options: object) -> Any:
        raise AssertionError("the count needs only the names of the last scan")

    monkeypatch.setattr(operations.FormatConversionOperations, "_candidates", no_paths)
    plan = service.invoke(PLAN, {"request": {"scope": {"library": True}, "target": "opus"}})
    assert names and sum(plan["extensions"].values()) == plan["total"] == len(names)
    assert plan["extensions"] == {name: names.count(name) for name in sorted(set(names))}
    assert plan["same_extension_count"] == 0
    only = {"scope": {"library": True, "suffixes": ["mp3"]}, "target": "flac"}
    assert service.invoke(PLAN, {"request": only})["total"] == names.count(".mp3")


def test_a_count_and_a_plan_can_be_stopped(library: tuple[AutomationService, Path]) -> None:
    if not FfmpegCodec().availability().available:
        pytest.skip("ffmpeg and ffprobe are required for synthetic conversion")
    service, music = library
    folder = music / "Tapes"
    folder.mkdir()
    sources = [folder / name for name in ("One.wav", "Two.wav")]
    for source in sources:
        write_wav(source)
    seen: list[tuple[int, int, str]] = []

    def progress(done: int, total: int, text: str) -> None:
        seen.append((done, total, text))

    arguments = {"request": {"scope": {"folder": str(folder)}}}
    whole = service.invoke(PREVIEW, arguments, controls=PictureControls(progress))
    assert whole["ready_count"] == 2 and "cancelled" not in whole
    assert seen == [(0, 2, "One.wav"), (1, 2, "Two.wav"), (2, 2, "")]

    seen.clear()
    stopped = service.invoke(
        PREVIEW, arguments, controls=PictureControls(progress, lambda: len(seen) > 0)
    )
    assert stopped["cancelled"] is True and stopped["confirmation_id"] is None
    assert stopped["ready_count"] == 0 and stopped["items"] == []
    assert seen == [(0, 2, "One.wav")]

    count = service.invoke(PLAN, arguments, controls=PictureControls(progress, lambda: True))
    assert count["cancelled"] is True and count["total"] == 0


def test_the_plan_is_a_run_with_progress(library: tuple[AutomationService, Path]) -> None:
    if not FfmpegCodec().availability().available:
        pytest.skip("ffmpeg and ffprobe are required for synthetic conversion")
    service, music = library
    folder = music / "Tapes"
    folder.mkdir()
    source = folder / "Tape.wav"
    write_wav(source)
    source.with_suffix(".cue").write_text("", encoding="utf-8")
    submitted = service.submit_operation_run(
        PREVIEW, {"request": {"scope": {"paths": [str(source)]}}}
    )
    run = service.get_operation_run(submitted["run_id"], wait_seconds=30)
    assert run["status"] == "completed", run
    assert (run["progress"]["done"], run["progress"]["total"]) == (1, 1)
    assert run["result"]["ready_count"] == 1 and run["result"]["confirmation_id"]
    # The files that stay beside a WAV or SHN file are named.
    assert run["result"]["items"][0]["sidecars"] == ["Tape.cue"]


def test_a_song_of_a_second_is_ready_without_a_fingerprint(
    library: tuple[AutomationService, Path],
) -> None:
    if not (
        FfmpegCodec().availability().available and ChromaprintAdapter().availability().available
    ):
        pytest.skip("FFmpeg, FFprobe and fpcalc are required for synthetic conversion.")
    service, music = library
    song = _wav(music / "Jingle.wav", _tune(seconds=1))
    request = {"scope": {"paths": [str(song)]}, "target": "mp3"}
    (item,) = service.invoke(PREVIEW, {"request": request})["items"]
    assert (item["status"], item["reason"]) == ("ready", None)


class _Server:
    def __init__(self) -> None:
        self.asked: list[tuple[str, str, object]] = []

    def call(self, operation: str, _arguments: object, **options: Any) -> dict[str, Any]:
        self.asked.append(("call", operation, options.get("timeout")))
        return {}

    def run_operation(
        self, operation: str, _arguments: object, *, progress: Any, control: Any
    ) -> dict[str, Any]:
        progress(1, 2, "Two.wav")
        self.asked.append(("run", operation, control()))
        return {}


def test_the_server_plans_as_a_run_and_this_window_counts() -> None:
    server = _Server()
    counted: list[str] = []

    class Local:
        def invoke(self, operation: str, _arguments: object, *, controls: Any) -> dict[str, Any]:
            counted.append(operation)
            return {"total": 2}

    seen: list[tuple[int, int, str]] = []
    controls = PictureControls(lambda done, total, text: seen.append((done, total, text)))
    tools = ToolServerService(Local(), server)  # type: ignore[arg-type]
    # A count only reads: this window makes it, however long a folder on a share takes.
    assert tools.invoke(PLAN, {}, controls=controls) == {"total": 2}
    assert counted == [PLAN] and server.asked == []
    tools.invoke(PREVIEW, {}, controls=controls)
    assert server.asked == [("run", PREVIEW, None)] and seen == [(1, 2, "Two.wav")]
    tools.invoke(PREVIEW, {})
    tools.invoke("library.convert_formats.undo", {"operation_id": "a"})
    assert [item[2] for item in server.asked[1:]] == [900.0, 900.0]


@pytest.mark.parametrize("location", ["replace", "beside"])
def test_the_plan_says_what_is_lost_and_which_lists_go_on_naming_the_old_file(
    library: tuple[AutomationService, Path], location: str, preview_fpcalc: None
) -> None:
    if not FfmpegCodec().availability().available:
        pytest.skip("FFmpeg and FFprobe are required for synthetic conversion.")
    service, music = library
    song = _wav(music / "Song.wav", _tune())
    (song.parent / "Album.cue").write_text('FILE "Song.wav" WAVE\n', encoding="utf-8")
    (song.parent / "Other.md5").write_text(f"{'0' * 32} *Another.wav\n", encoding="utf-8")
    for target, loss in (("mp3", "lossy"), ("flac", "")):
        request = {"scope": {"paths": [str(song)]}, "target": target, "location": location}
        (item,) = service.invoke(PREVIEW, {"request": request})["items"]
        assert item["status"] == "ready", item
        assert item["quality_loss"] == loss
        assert ("lost for good" in item["quality_note"]) is bool(loss)
        # A song that stays where it is goes on being found by its lists.
        assert item.get("named_in") == (["Album.cue"] if location == "replace" else None)
