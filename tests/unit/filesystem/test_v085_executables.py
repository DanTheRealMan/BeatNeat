"""External programs start from their real file, not a symbolic link or junction (0.8.5).

Windows leaks kernel memory (NTFS pool tag NtFC) for every program started through a link, and
Winget puts ffmpeg, ffprobe and fpcalc on PATH as symbolic links."""

from __future__ import annotations

import inspect
import shutil
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from beatneat.audio import fingerprint, lossless_codec, playback, quality_analysis, stereo_signal
from beatneat.filesystem import executables
from beatneat.filesystem.executables import find_executable, real_executable


@pytest.fixture(autouse=True)
def _fresh_cache() -> Iterator[None]:
    executables.clear_cache()
    yield
    executables.clear_cache()


def _exists(*paths: str) -> Callable[[str], bool]:
    present = set(paths)
    return lambda candidate: candidate in present


def test_off_windows_the_found_path_is_kept() -> None:
    assert (
        real_executable(
            "/usr/bin/ffmpeg",
            platform="linux",
            realpath=lambda _path: "/opt/ffmpeg/bin/ffmpeg",
            is_file=lambda _path: True,
        )
        == "/usr/bin/ffmpeg"
    )


def test_on_windows_a_link_resolves_to_its_target() -> None:
    link = r"C:\Users\me\AppData\Local\Microsoft\WinGet\Links\fpcalc.exe"
    target = r"C:\Users\me\AppData\Local\Microsoft\WinGet\Packages\Chromaprint\fpcalc.exe"
    assert (
        real_executable(link, platform="win32", realpath=lambda _p: target, is_file=_exists(target))
        == target
    )


def test_an_extended_length_prefix_is_removed() -> None:
    link = r"C:\Tools\ffmpeg.exe"
    target = r"C:\Apps\ffmpeg\bin\ffmpeg.exe"
    assert (
        real_executable(
            link,
            platform="win32",
            realpath=lambda _p: "\\\\?\\" + target,
            is_file=_exists(target),
        )
        == target
    )


def test_a_mapped_drive_is_never_turned_into_its_share() -> None:
    path = r"M:\Tools\ffmpeg.exe"
    assert (
        real_executable(
            path,
            platform="win32",
            realpath=lambda _p: r"\\nas\music\Tools\ffmpeg.exe",
            is_file=lambda _p: True,
        )
        == path
    )


def test_a_missing_target_or_a_failed_lookup_keeps_the_found_path() -> None:
    link = r"C:\Tools\fpcalc.exe"
    assert (
        real_executable(
            link,
            platform="win32",
            realpath=lambda _p: r"C:\Gone\fpcalc.exe",
            is_file=lambda _p: False,
        )
        == link
    )

    def broken(_path: str) -> str:
        raise OSError("access denied")

    assert real_executable(link, platform="win32", realpath=broken, is_file=lambda _p: True) == link


def test_a_resolved_target_is_reused_while_it_exists() -> None:
    link = r"C:\Tools\ffprobe.exe"
    target = r"C:\Apps\ffprobe.exe"
    calls: list[str] = []

    def counting(path: str) -> str:
        calls.append(path)
        return target

    for _ in range(3):
        assert (
            real_executable(link, platform="win32", realpath=counting, is_file=_exists(target))
            == target
        )
    assert calls == [link]


def test_find_executable_returns_none_when_the_program_is_absent() -> None:
    assert find_executable("mp3-cleaner-no-such-program-0805") is None


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are a Windows feature")
def test_a_program_behind_a_real_junction_starts_from_the_real_folder(tmp_path: Path) -> None:
    import _winapi

    real_folder = tmp_path / "real-1.0"
    real_folder.mkdir()
    program = real_folder / "tool.exe"
    shutil.copyfile(sys.executable, program)
    junction = tmp_path / "current"
    _winapi.CreateJunction(str(real_folder), str(junction))
    try:
        resolved = real_executable(str(junction / "tool.exe"))
        assert Path(resolved) == program
    finally:
        junction.rmdir()


def test_every_tool_lookup_uses_find_executable_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert fingerprint.ChromaprintAdapter()._which is find_executable
    assert lossless_codec.FfmpegCodec()._which is find_executable
    assert inspect.signature(playback.PlaybackEngine).parameters["which"].default is find_executable
    assert (
        inspect.signature(stereo_signal.side_to_mid_db).parameters["which"].default
        is find_executable
    )
    asked: list[str] = []

    def fake(name: str) -> str:
        asked.append(name)
        return r"C:\Appsfmpeg.exe"

    monkeypatch.setattr(quality_analysis, "find_executable", fake)
    assert quality_analysis.resolve_ffmpeg(" ") == r"C:\Appsfmpeg.exe"
    assert asked == ["ffmpeg"]
