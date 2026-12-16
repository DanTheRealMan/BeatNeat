"""v0.7.60: the filename renderer's limits are explicit in characters and UTF-8 bytes.

The renderer capped a rendered name at 180 characters only. Production's medley title rendered
a 176-character name of 190 UTF-8 bytes (three-byte look-alikes), valid; a name of three-byte
characters can reach 540 bytes under the same character cap, which the NAS (255 bytes) refuses.
"""

from __future__ import annotations

from pathlib import PureWindowsPath

import pytest

from beatneat.domain.naming import (
    DEFAULT_FILENAME_LIMITS,
    FilenameLimits,
    NamingError,
    NamingMetadata,
    place_rendered_mp3_path,
    render_relative_media_path,
)
from beatneat.domain.path_limits import WINDOWS_MAX_PATH, utf8_length, utf16_length


def _metadata(title: str, artist: str = "Artist") -> NamingMetadata:
    return NamingMetadata(
        album_artist=artist,
        album="Album",
        title=title,
        disc_number=None,
        disc_total=None,
        track_number=1,
        track_total=9,
        artist=artist,
    )


def _render(title: str, *, limits: FilenameLimits = DEFAULT_FILENAME_LIMITS) -> PureWindowsPath:
    return render_relative_media_path(
        "{artist} - {title}.mp3", _metadata(title), source_suffix=".mp3", limits=limits
    )


def test_the_default_limits_are_180_characters_and_255_bytes() -> None:
    assert (
        DEFAULT_FILENAME_LIMITS.filename_characters,
        DEFAULT_FILENAME_LIMITS.filename_utf8_bytes,
        DEFAULT_FILENAME_LIMITS.relative_path_characters,
    ) == (180, 255, 240)


def test_a_name_of_three_byte_characters_is_bounded_in_bytes() -> None:
    rendered = _render("\u2044" * 170)  # 170 characters, 510 UTF-8 bytes

    assert utf8_length(rendered.name) <= 255
    assert rendered.name.startswith("Artist - ") and rendered.suffix == ".mp3"


def test_an_ascii_name_is_bounded_in_characters_exactly_as_before() -> None:
    rendered = _render(("word " * 60).strip())

    assert len(rendered.name) <= 180 and rendered.name.endswith(".mp3")


def test_the_production_medley_name_is_unchanged() -> None:
    title = (
        "Brother\u2019s Gonna Work It Out \u2044 Not Another Drugstore (Planet Nine Mix) \u2044 "
        "Block Rockin\u2019 Beats (The Micronauts Mix) \u2044 Ride The Rhythm \u2044 It\u2019s"
    )
    rendered = render_relative_media_path(
        "{artist} - {title}.mp3",
        _metadata(title, artist="Willie Hutch _ Chemical Brothers"),
        source_suffix=".mp3",
    )

    assert (len(rendered.name), utf8_length(rendered.name)) == (176, 190)


def test_lower_limits_shorten_further_and_invalid_limits_are_refused() -> None:
    limits = FilenameLimits(filename_characters=40, filename_utf8_bytes=64)
    rendered = _render("\u00e9" * 80, limits=limits)

    assert len(rendered.name) <= 40 and utf8_length(rendered.name) <= 64
    with pytest.raises(NamingError):
        FilenameLimits(filename_utf8_bytes=300)
    with pytest.raises(NamingError):
        FilenameLimits(filename_characters=10)


def test_a_kept_current_name_is_never_shortened_by_the_byte_limit() -> None:
    kept = "\u2019" * 120 + ".mp3"  # 364 UTF-8 bytes: a name only NTFS can hold

    rendered = render_relative_media_path(
        "{artist} - {title}.mp3", _metadata("Song"), source_suffix=".mp3", kept_filename=kept
    )

    assert rendered.name == kept


def test_a_rendered_folder_is_within_both_name_limits() -> None:
    rendered = render_relative_media_path(
        "{album_artist}/{title}.mp3",
        _metadata("Song", artist="\u2044" * 120),
        source_suffix=".mp3",
    )

    assert utf8_length(rendered.parts[0]) <= 255


def test_a_platform_path_limit_bounds_the_path_below_a_deep_root() -> None:
    root = PureWindowsPath("C:\\" + "r" * 150)
    limits = DEFAULT_FILENAME_LIMITS.for_library_root(root, WINDOWS_MAX_PATH)
    assert limits.relative_path_characters == WINDOWS_MAX_PATH - 154
    assert DEFAULT_FILENAME_LIMITS.for_library_root(root, None) is DEFAULT_FILENAME_LIMITS

    rendered = _render(("word " * 40).strip(), limits=limits)
    placed = place_rendered_mp3_path(
        current_relative_path=PureWindowsPath("Folder") / "old.mp3",
        rendered_path=rendered,
        limits=limits,
    )

    assert utf16_length(str(root / placed)) <= WINDOWS_MAX_PATH


def test_placing_counts_utf16_units_for_characters_outside_the_bmp() -> None:
    limits = FilenameLimits(relative_path_characters=60)
    rendered = PureWindowsPath("\N{GUITAR}" * 40 + ".mp3")

    placed = place_rendered_mp3_path(
        current_relative_path=PureWindowsPath("Some Folder") / "old.mp3",
        rendered_path=rendered,
        limits=limits,
    )

    assert utf16_length(str(placed)) <= 60 and placed.suffix == ".mp3"
