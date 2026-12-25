"""A lossless file that BeatNeat made from a lossy one never beats a real better copy.

Real conversions of synthetic noise: the conversion journal says what a file was made from, and
Duplicates ranks the file as that source, also after a rename, a move and a rescan, with the
source still there or gone.
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from tests.unit.automation.test_v0761_duplicate_copies import _copies, _fingerprint, _scan

from beatneat.application.audio_origins import flac_stream_md5
from beatneat.application.audio_quality import clear_memo
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.audio_origin_repository import AudioOriginRepository

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in ("ffmpeg", "ffprobe", "fpcalc")),
    reason="FFmpeg, FFprobe and fpcalc are required for synthetic conversion.",
)

SONG = {"title": "Low Tide", "artist": "The Harbor Lamps", "album": "Breakwater"}
PER_CLASS, SINGLE = "per_format_class", "single_best"
MODES = [(model, keep) for model in ("detailed", "basic") for keep in (PER_CLASS, SINGLE)]


def make_audio(path: Path, *codec: str, source: Path | None = None) -> Path:
    """Sixteen seconds of rising tones and noise (or ``source`` again) with the song's tags."""

    path.parent.mkdir(parents=True, exist_ok=True)
    given = (
        ["-i", str(source)]
        if source is not None
        else [
            "-f",
            "lavfi",
            "-i",
            "aevalsrc='0.3*sin(300*t*(1+t/9))+0.2*sin(900*t*(1+t/30))+0.05*(random(0)*2-1)"
            "|0.3*sin(300*t*(1+t/9))+0.05*(random(1)*2-1)':d=16:s=44100",
        ]
    )
    tags = [part for key, value in SONG.items() for part in ("-metadata", f"{key}={value}")]
    subprocess.run(
        [str(FFMPEG), "-v", "error", "-y", *given, *codec, *tags, str(path)],
        check=True,
        capture_output=True,
    )
    return path


def cd_copy(folder: Path) -> Path:
    return make_audio(folder / "Low Tide.flac", "-c:a", "flac", "-sample_fmt", "s16")


def lossy_copy(folder: Path, cd: Path, kind: str) -> Path:
    suffix, codec = {
        "mp3_128": (".mp3", ("-c:a", "libmp3lame", "-b:a", "128k")),
        "mp3_320": (".mp3", ("-c:a", "libmp3lame", "-b:a", "320k")),
        "aac_256": (".m4a", ("-c:a", "aac", "-b:a", "256k")),
    }[kind]
    return make_audio(folder / f"Low Tide{suffix}", *codec, source=cd)


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, Path]]:
    clear_memo()
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    music.mkdir()
    service.update_settings({"backup_directory": str(tmp_path / "backups")})
    service.add_root(music)
    try:
        yield service, music
    finally:
        service.close()
        clear_memo()


def convert(service: AutomationService, source: Path, **request: Any) -> dict[str, Any]:
    preview = service.invoke(
        "library.convert_formats.preview",
        {"request": {"scope": {"paths": [str(source)]}, "target": "flac"} | request},
    )
    assert preview["ready_count"] == 1, preview["items"]
    run = service.invoke(
        "library.convert_formats.execute", {"confirmation_id": preview["confirmation_id"]}
    )
    result = service.get_operation_run(run["run_id"], wait_seconds=60)["result"]
    (item,) = result["items"]
    assert item["state"] == "COMMITTED", item["message"]
    return dict(item)


def group_of(
    service: AutomationService, copies: list[Path], *, model: str = "detailed", keep: str = SINGLE
) -> dict[str, Any]:
    service.update_settings(
        {
            "duplicate_copies_quality_model": model,
            "duplicate_copies_keep_per_format_class": keep,
        }
    )
    # One acoustic match per comparison: the stored digest is unique.
    _fingerprint(service, copies, uuid4().hex * 2)
    result = service.audit_duplicate_copies(statuses=["copies"])
    (group,) = _copies(list(result["items"]))
    return dict(group)


@pytest.mark.parametrize("kind", ["mp3_128", "mp3_320", "aac_256"])
def test_a_flac_made_from_a_lossy_file_never_beats_the_real_cd_copy(
    library: tuple[AutomationService, Path], kind: str
) -> None:
    service, music = library
    cd = cd_copy(music / "Shelf")
    source = lossy_copy(music / "A", cd, kind)
    _scan(service, music)
    convert(service, source)
    made = source.with_suffix(".flac")
    source.unlink()
    _scan(service, music)
    # The folder order prefers the made file, so only what it was made from can decide.
    service.update_settings(
        {"duplicate_copies_location_priority": [str(music / "A"), "*", str(music / "Shelf")]}
    )
    for model, keep in MODES:
        group = group_of(service, [cd, made], model=model, keep=keep)
        assert group["kept_path"] == str(cd), (model, keep)


def test_a_flac_made_from_an_mp3_never_beats_its_own_source(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    cd = cd_copy(music.parent / "Not in the library")
    source = lossy_copy(music / "Shelf", cd, "mp3_320")
    _scan(service, music)
    convert(service, source)
    made = source.with_suffix(".flac")
    for model, keep in MODES:
        group = group_of(service, [source, made], model=model, keep=keep)
        assert group["kept_paths"] == [str(source)], (model, keep)
        assert group["remove_paths"] == [str(made)]


def test_a_flac_made_from_a_low_rate_mp3_never_beats_a_better_mp3(
    library: tuple[AutomationService, Path],
) -> None:
    """The FLAC file's own bit rate is several times higher; only its source's counts."""

    service, music = library
    cd = cd_copy(music.parent / "Not in the library")
    source = lossy_copy(music / "A", cd, "mp3_128")
    better = lossy_copy(music / "Shelf", cd, "mp3_320")
    _scan(service, music)
    convert(service, source)
    made = source.with_suffix(".flac")
    source.unlink()
    _scan(service, music)
    service.update_settings(
        {"duplicate_copies_location_priority": [str(music / "A"), "*", str(music / "Shelf")]}
    )
    for model, keep in MODES:
        group = group_of(service, [better, made], model=model, keep=keep)
        assert group["kept_paths"] == [str(better)], (model, keep)
        assert group["remove_paths"] == [str(made)] and group["removable"], (model, keep)


# -- the mark lasts ----------------------------------------------------------------------------


@pytest.fixture
def made_and_real(library: tuple[AutomationService, Path]) -> Iterator[tuple[Any, Path, Path]]:
    """The service, a real CD copy, and a FLAC file made from an MP3 file that is gone since."""

    service, music = library
    cd = cd_copy(music / "Shelf")
    source = lossy_copy(music / "A", cd, "mp3_320")
    _scan(service, music)
    convert(service, source)
    source.unlink()
    _scan(service, music)
    service.update_settings(
        {"duplicate_copies_location_priority": [str(music / "A"), "*", str(music / "Shelf")]}
    )
    yield service, cd, source.with_suffix(".flac")


def set_genre(service: AutomationService, path: Path, genre: str) -> None:
    service.update_settings({"tag_editor_enabled": True})
    track = {
        "inventory_id": service.get_inventory(path)["id"],
        "path": str(path),
        "actions": [{"action": "set", "field": "genre", "value": genre}],
    }
    preview = service.invoke("library.tags.preview", {"tracks": [track]})
    service.invoke("library.tags.apply", {"confirmation_id": preview["confirmation_id"]})


def retag_elsewhere(path: Path) -> None:
    """Another program writes other tags: the same audio in a file BeatNeat doesn't know."""

    from mutagen.flac import FLAC

    opened: Any = FLAC(str(path))  # type: ignore[no-untyped-call]
    opened["comment"] = "Written by another program. " * 40
    opened.save(padding=lambda _info: 17)


def forget_marks(monkeypatch: pytest.MonkeyPatch) -> None:
    """The conversions as BeatNeat 0.9.8 recorded them: without the marks of their sources."""

    known = AudioOriginRepository.made_files
    monkeypatch.setattr(
        AudioOriginRepository,
        "made_files",
        lambda self: [replace(made, mark={}, stream_md5=None) for made in known(self)],
    )


def member_of(group: dict[str, Any], path: Path) -> dict[str, Any]:
    return next(member for member in group["members"] if member["path"] == str(path))


def test_the_origin_is_known_after_tags_a_rename_a_move_and_another_programs_tags(
    made_and_real: tuple[Any, Path, Path],
) -> None:
    service, cd, made = made_and_real
    music = cd.parents[1]

    def check(step: str) -> None:
        group = group_of(service, [cd, made])
        assert group["kept_path"] == str(cd), step
        assert group["remove_paths"] == [str(made)] and group["removable"], step
        origin = member_of(group, made)["made_from"]
        assert origin["codec"] == "mp3" and round(origin["bitrate_kbps"]) == 320, step
        assert "made from an MP3 file, 320 kbps" in group["kept_because"], step

    check("converted")
    set_genre(service, made, "Folk")
    check("tagged by BeatNeat")

    service.update_settings(
        {
            "path_update_mode": "standardized",
            "naming_template": "{album_artist}/{album}/{title} again.mp3",
        }
    )
    preview = service.preview_filename_rename([made])
    assert preview["renamed_count"] == 1, preview
    service.execute_filename_rename([made], confirmation_id=preview["confirmation_id"])
    (made,) = [path for path in music.rglob("*.flac") if path != cd]
    assert "again" in made.name
    check("renamed by BeatNeat")

    moved = music / "Elsewhere" / "Low Tide (moved).flac"
    moved.parent.mkdir()
    made.rename(moved)
    made = moved
    _scan(service, music)
    check("moved by another program and scanned again")

    retag_elsewhere(made)
    _scan(service, music)
    check("tagged by another program")


def test_a_file_changed_elsewhere_without_a_mark_waits_for_the_person(
    made_and_real: tuple[Any, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, cd, made = made_and_real
    forget_marks(monkeypatch)
    # The journal alone still knows the file itself, also after BeatNeat's own writes.
    assert group_of(service, [cd, made])["kept_path"] == str(cd)
    set_genre(service, made, "Folk")
    assert group_of(service, [cd, made])["kept_path"] == str(cd)

    retag_elsewhere(made)
    _scan(service, cd.parents[1])
    for model, keep in MODES:
        group = group_of(service, [cd, made], model=model, keep=keep)
        assert group["kept_path"] == str(made) and not group["removable"], (model, keep)
        assert group["not_removable"] == ["kept_copy_origin_unclear"], (model, keep)
        plan = service.preview_duplicate_copies_removal(paths=[cd, made])
        assert plan["files_removed"] == 0


def test_the_files_made_from_a_made_file_count_as_the_first_source(
    made_and_real: tuple[Any, Path, Path],
) -> None:
    service, cd, made = made_and_real
    convert(service, made, target="wav")
    _scan(service, cd.parents[1])
    wav = made.with_suffix(".wav")
    group = group_of(service, [cd, made, wav])
    assert group["kept_paths"] == [str(cd)]
    assert member_of(group, wav)["made_from"]["codec"] == "mp3"
    assert member_of(group, wav)["format_class"] == "lossy"


def test_the_conversion_writes_the_mark_of_its_source(
    made_and_real: tuple[Any, Path, Path],
) -> None:
    service, _cd, made = made_and_real
    with service.session_factory() as session:
        (mark,) = AudioOriginRepository(session).made_files()
    assert mark.from_lossy and mark.source_path.casefold().endswith("low tide.mp3")
    assert mark.mark == {
        "codec": "mp3",
        "bitrate_kbps": 320.0,
        "bitrate_mode": "cbr",
        "sample_rate": 44_100,
    }
    assert mark.stream_md5 == flac_stream_md5(made)


def test_an_automatic_plan_and_look_alikes_keep_the_real_copy(
    made_and_real: tuple[Any, Path, Path],
) -> None:
    service, cd, made = made_and_real
    _fingerprint(service, [cd, made], uuid4().hex * 2)
    plan = service.preview_auto_deduplicate()
    (group,) = plan["plan"]["groups"]
    assert group["keep_path"] == str(cd) and group["remove_paths"] == [str(made)], group


def test_a_group_of_the_source_and_its_flac_is_told_in_plain_words(
    made_and_real: tuple[Any, Path, Path],
) -> None:
    service, cd, made = made_and_real
    group = group_of(service, [cd, made], model="basic")
    assert group["kept_because"].endswith(
        f"{made.name} was made from an MP3 file, 320 kbps, so it counts as that file."
    )


# -- a higher bit depth or sample rate ---------------------------------------------------------


def test_a_higher_resolution_nobody_measured_waits_for_the_person_or_the_analysis(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    cd = cd_copy(music / "Shelf")
    padded = make_audio(
        music / "Padded" / "Low Tide.flac", "-c:a", "flac", "-sample_fmt", "s32", source=cd
    )
    _scan(service, music)
    group = group_of(service, [cd, padded])
    assert group["kept_path"] == str(padded)
    assert group["remove_paths"] == [str(cd)] and not group["removable"]
    assert group["not_removable"] == ["kept_copy_detail_unproven"]
    assert service.preview_duplicate_copies_removal(paths=[cd, padded])["files_removed"] == 0
    (automatic,) = service.preview_auto_deduplicate()["plan"]["groups"]
    assert automatic["remove_paths"] == []
    assert automatic["refused"][0]["reason"] == "kept_copy_detail_unproven"

    # Analysed, the empty bits show: the genuine CD copy stays.
    service.invoke("library.audio_quality.analyze", {"paths": [str(cd), str(padded)]})
    group = group_of(service, [cd, padded])
    assert group["kept_path"] == str(cd) and group["removable"]
    assert group["remove_paths"] == [str(padded)]


def test_a_genuine_24_bit_copy_keeps_winning_once_analysed(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    studio = music / "Studio" / "Low Tide.flac"
    studio.parent.mkdir()
    subprocess.run(
        [
            *(str(FFMPEG), "-v", "error", "-f", "lavfi", "-i"),
            "aevalsrc='0.3*sin(300*t*(1+t/9))+0.1*(random(0)*2-1)|0.3*sin(300*t*(1+t/9))"
            "+0.1*(random(1)*2-1)':d=16:s=96000",
            *("-c:a", "flac", "-sample_fmt", "s32"),
            *(part for key, value in SONG.items() for part in ("-metadata", f"{key}={value}")),
            str(studio),
        ],
        check=True,
        capture_output=True,
    )
    cd = make_audio(
        music / "Shelf" / "Low Tide.flac",
        *("-c:a", "flac", "-sample_fmt", "s16", "-ar", "44100"),
        source=studio,
    )
    _scan(service, music)
    held = group_of(service, [cd, studio])
    assert held["kept_path"] == str(studio)
    assert held["not_removable"] == ["kept_copy_detail_unproven"]

    service.invoke("library.audio_quality.analyze", {"paths": [str(cd), str(studio)]})
    group = group_of(service, [cd, studio])
    assert group["kept_path"] == str(studio) and group["removable"]
    assert group["remove_paths"] == [str(cd)]
