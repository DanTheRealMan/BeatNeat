"""The Programs choices shared by graphical, terminal and scripted setup."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from beatneat.ui import review_messages as words

_ROUTE_LABELS: Final = {
    "auto": (words.INSTALLER_AUTO, words.INSTALLER_AUTO_INFO),
    "package-manager-only": (words.INSTALLER_PACKAGE_ONLY, words.INSTALLER_PACKAGE_INFO),
    "link-only": (words.INSTALLER_LINK_ONLY, words.INSTALLER_LINK_INFO),
}
# Scripted choices and saved manifests use stable route keys in every language.
PROGRAM_ROUTES: Final = {
    key: (label.text, detail.text) for key, (label, detail) in _ROUTE_LABELS.items()
}
PROGRAM_ROUTE_INFO: Final = words.INSTALLER_ROUTE_INFO.text
DOWNLOAD_PAGES: Final = {
    "ffmpeg": "https://ffmpeg.org/download.html",
    "fpcalc": "https://acoustid.org/chromaprint",
    "ollama": "https://ollama.com/download",
    "plex": "https://www.plex.tv/media-server-downloads/",
    "claude": "https://code.claude.com/docs/en/setup",
    "musicbrainz": "https://musicbrainz.org/doc/MusicBrainz_Server/Setup",
}


def route_text(key: str) -> tuple[str, str]:
    title, description = _ROUTE_LABELS[key]
    return title(), description()


def route_choices() -> list[tuple[str, str, str]]:
    return [(key, *route_text(key)) for key in PROGRAM_ROUTES]


def recorded_program_route(options: Mapping[str, object]) -> str:
    value = options.get("program_route")
    return value if isinstance(value, str) and value in PROGRAM_ROUTES else "auto"


@dataclass(frozen=True, slots=True)
class ProgramArchive:
    distributor: str
    version: str
    license: str
    url: str
    size: int
    sha256: str
    signed_path: str = ""

    @property
    def description(self) -> str:
        return (
            f"{self.distributor} {self.version} · {self.license} · {self.size / (1024**2):.1f} MiB"
        )


# Digests and exact lengths are from the respective publisher's release assets.
# Linux uses FFmpeg-Builds' retained month-end release. Gyan's published SHA-256 and the
# FFmpeg-Builds checksum file agree with the asset metadata. These are builds linked by
# ffmpeg.org. AcoustID publishes the Chromaprint binaries itself.
_CHROMAPRINT_TAG = "https://github.com/acoustid/chromaprint/releases/download/v1.6.2/"
_LINUX_TAG = (
    "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/autobuild-2026-10-31-12-59/"
)


def _fpcalc(asset: str, size: int, digest: str, signed: str) -> ProgramArchive:
    return ProgramArchive(
        "AcoustID",
        "1.6.2",
        "LGPL-2.1-or-later",
        f"{_CHROMAPRINT_TAG}chromaprint-fpcalc-1.6.2-{asset}",
        size,
        digest,
        f"/github-production-release-asset/1625818/{signed}",
    )


def _linux_ffmpeg(architecture: str, size: int, digest: str, signed: str) -> ProgramArchive:
    return ProgramArchive(
        "FFmpeg-Builds",
        "n9.0.2-39-g7adfbe40dc",
        "GPL build",
        f"{_LINUX_TAG}ffmpeg-n9.0.2-39-g7adfbe40dc-{architecture}-gpl-9.0.tar.xz",
        size,
        digest,
        f"/github-production-release-asset/292087234/{signed}",
    )


_ARCHIVES: Final = {
    ("ffmpeg", "win32", "x86_64"): ProgramArchive(
        "Gyan.dev",
        "9.1",
        "GPLv3",
        "https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-9.1-essentials_build.zip",
        119_467_219,
        "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd",
    ),
    ("ffmpeg", "linux", "x86_64"): _linux_ffmpeg(
        "linux64",
        153_175_100,
        "73e29a56974ae5a651133a04584c7483b21afe941e17dc91d79814a758b608d3",
        "0b94b09f-dff9-4d55-8ad7-f57e21e26418",
    ),
    ("ffmpeg", "linux", "arm64"): _linux_ffmpeg(
        "linuxarm64",
        128_664_064,
        "6cad88ae5bcec356cfc5d7979a036cc4007128201928a0cf243df3db483276cc",
        "a5000b17-b74b-4ed8-842f-6327c631d67e",
    ),
    ("fpcalc", "win32", "x86_64"): _fpcalc(
        "windows-x86_64.zip",
        1_817_825,
        "b74369726676670af3ab0eadff45f960cf969fdf4a87a971ba37eaf8d530e874",
        "6ed83b7a-aee6-4cbe-81bf-3fe73c51effd",
    ),
    ("fpcalc", "linux", "x86_64"): _fpcalc(
        "linux-x86_64.tar.gz",
        2_398_043,
        "c968ad4a0821592a79b158fb2e1f46cbe0a22a0a1dbc0743c67d68e75d15d2bb",
        "640149e7-f501-4623-9d75-ada56f05e8bf",
    ),
    ("fpcalc", "linux", "arm64"): _fpcalc(
        "linux-arm64.tar.gz",
        1_408_792,
        "3aa1498126ed272d805bc9d081c77965c9e1e1a0891bb112c13b56ef2ad47bad",
        "3fee2547-ba36-4671-90c3-c180d29a2caf",
    ),
    ("fpcalc", "darwin", "x86_64"): _fpcalc(
        "macos-x86_64.tar.gz",
        1_376_075,
        "5f7b21964163e9e1719ca76d89e71873e2bdba87e9c01d1bcb06da67132da2bb",
        "19bff994-d59c-4120-8c69-99ecdb259a66",
    ),
    ("fpcalc", "darwin", "arm64"): _fpcalc(
        "macos-arm64.tar.gz",
        1_322_220,
        "f3bc56cb42d89a01237bb3f3629329e4ec75f7c1b0217acf6e9bf952ac47979b",
        "e370ac02-d400-4e71-943f-068dedd72606",
    ),
}


def program_archive(name: str, platform: str, machine: str) -> ProgramArchive | None:
    machine = machine.casefold()
    architecture = {"amd64": "x86_64", "aarch64": "arm64"}.get(machine, machine)
    return _ARCHIVES.get(
        (name, "linux" if platform.startswith("linux") else platform, architecture)
    )


def no_archive_message(platform: str) -> str:
    if platform == "darwin":
        return "No verified download for this system. Install with Homebrew or point at a copy."
    return "No verified download for this system. Use a package manager or point at a copy."
