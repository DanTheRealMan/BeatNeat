"""Paths too long to write (0.8.x, unreleased; part T): the naming rules.

A current path is judged on its structure, never its length, so a path that is already too long
can be renamed to a shorter one; a kept path is judged on safety, never on the renderer's
spelling; lengths are UTF-16 units (Windows' count).
"""

from __future__ import annotations

from pathlib import Path, PureWindowsPath

import pytest

from beatneat.application.mutation_plan import SourceIdentity, build_mutation_manifest
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.domain.naming import (
    MIN_FITTED_STEM,
    FilenameLimits,
    NamingError,
    check_kept_path,
    fit_name_in_folders,
    numbered_fitting_name,
    place_rendered_mp3_path,
    windows_media_paths_equivalent,
    windows_segment_is_safe,
)

DONEGAN = PureWindowsPath(
    "MainMusic\\Various Artists\\Dr. Demento 20th Anniversary Collection; The Greatest Novelty "
    "Records of All Time, Disc 1\\05 Lonnie Donegan & His Skiffle Group & Lonnie Donegan - Does "
    "Your Chewing Gum Lose Its Flavour (on the Bedpost Overnight).mp3"
)
STANDARD = (
    "Lonnie Donegan & His Skiffle Group - Does Your Chewing Gum Lose Its Flavour (On The Bedpost "
    "Overnight).mp3"
)


def _path_of_length(length: int, *, name: str = "x.mp3", folder: str = "Folder") -> PureWindowsPath:
    """A relative path of exactly ``length`` UTF-16 units: ``folder\\<padding>\\name``."""

    padding = length - len(folder) - len(name) - 2
    assert padding > 0
    return PureWindowsPath(folder, "p" * padding, name)


def test_the_donegan_path_is_too_long_and_renames_to_its_standard_name() -> None:
    assert len(str(DONEGAN)) == 242
    check = check_kept_path(DONEGAN)
    assert (check.too_long, check.ok, check.reason, check.length) == (
        True,
        False,
        "path_too_long",
        242,
    )
    placed = place_rendered_mp3_path(
        current_relative_path=DONEGAN, rendered_path=PureWindowsPath(STANDARD)
    )
    assert placed.parent == DONEGAN.parent
    assert placed.name == STANDARD
    assert len(str(placed)) <= 240


def test_exactly_240_is_kept_and_241_is_too_long() -> None:
    assert check_kept_path(_path_of_length(240)).ok
    assert check_kept_path(_path_of_length(241)).reason == "path_too_long"


def test_characters_outside_the_bmp_count_two() -> None:
    # 239 code points, 240 UTF-16 units: one emoji counts two, so it still fits.
    fits = _path_of_length(239, name="\U0001f3b8.mp3")
    assert len(str(fits)) == 238 + 1
    assert check_kept_path(fits).length == 240
    assert check_kept_path(fits).ok
    # One more code point: 241 units although only 240 code points.
    over = _path_of_length(240, name="\U0001f3b8.mp3")
    assert len(str(over)) == 240
    assert check_kept_path(over).too_long


def test_a_stricter_limit_decides() -> None:
    limits = FilenameLimits(relative_path_characters=200)
    assert check_kept_path(_path_of_length(201), limits).too_long
    assert check_kept_path(_path_of_length(200), limits).ok


def test_a_current_path_over_the_limit_can_still_be_compared_and_placed() -> None:
    long_name = PureWindowsPath("Folder", "05 " + "n" * 240 + ".mp3")
    assert windows_media_paths_equivalent(long_name, long_name)
    # A name too long in a short folder: the new name is placed there as it is.
    placed = place_rendered_mp3_path(
        current_relative_path=long_name, rendered_path=PureWindowsPath("New.mp3")
    )
    assert placed == PureWindowsPath("Folder", "New.mp3")
    # The current folder alone is longer than the limit: placing without folder shortening
    # refuses the new path, as before; with it, the folders are cut to make room.
    deep = _path_of_length(260, name="05 Old Name.mp3")
    with pytest.raises(NamingError):
        place_rendered_mp3_path(
            current_relative_path=deep, rendered_path=PureWindowsPath("Artist - Title.mp3")
        )
    fitted = place_rendered_mp3_path(
        current_relative_path=deep,
        rendered_path=PureWindowsPath("Artist - Title.mp3"),
        shorten_folders=True,
    )
    assert fitted.name == "Artist - Title.mp3"
    assert len(str(fitted)) <= 240
    assert fitted.parts[0] == "Folder"


def test_structure_is_still_checked_for_a_current_path() -> None:
    with pytest.raises(NamingError):
        place_rendered_mp3_path(
            current_relative_path=PureWindowsPath("..\\x.mp3"),
            rendered_path=PureWindowsPath("y.mp3"),
        )
    with pytest.raises(NamingError):
        place_rendered_mp3_path(
            current_relative_path=PureWindowsPath("a\\x.txt"),
            rendered_path=PureWindowsPath("y.mp3"),
        )


def test_the_name_keeps_most_of_its_stem_before_folders_are_shortened() -> None:
    folders = ("A" * 120, "B" * 100)
    fitted = fit_name_in_folders(folders, "Artist - A Rather Long Song Title.mp3")
    assert len(str(fitted)) <= 240
    assert len(fitted.stem) >= MIN_FITTED_STEM
    # Folders are cut only as far as needed: the shorter one stays whole when it can.
    assert fitted.parts[0] != folders[0]
    roomy = fit_name_in_folders(("Short",), "Artist - Title.mp3")
    assert roomy == PureWindowsPath("Short", "Artist - Title.mp3")


def test_numbered_fitting_names_stay_within_the_limit() -> None:
    long_name = _path_of_length(240, name="n" * 60 + ".mp3")
    numbered = numbered_fitting_name(long_name, 2)
    assert numbered.name.endswith(" (2).mp3")
    assert len(str(numbered)) <= 240
    assert numbered_fitting_name(PureWindowsPath("a\\b.mp3"), 3) == PureWindowsPath("a\\b (3).mp3")


@pytest.mark.parametrize(
    ("name", "safe"),
    [
        ("09 F__k That.mp3", True),
        ("07 Are You A Hypnotist__.m4a", True),
        ("They Call The Wind Mariah,Vaughn Monroe___Fin___ .mp3", True),
        ("CON.mp3", False),
        ("con .mp3", False),
        ("Ends with a dot.", False),
        ("Ends with a space ", False),
        ("What?.mp3", False),
        ("a:b.mp3", False),
        (".38 Special - Hold On Loosely.mp3", False),
        ("n" * 256, False),
    ],
)
def test_a_kept_file_name_is_judged_on_safety(name: str, safe: bool) -> None:
    assert windows_segment_is_safe(name, file_name=True) is safe


def test_a_kept_folder_may_start_with_a_dot_but_not_end_with_one() -> None:
    assert windows_segment_is_safe(".hidden", file_name=False)
    assert not windows_segment_is_safe("Greatest Hits...", file_name=False)
    check = check_kept_path(PureWindowsPath("Greatest Hits...\\a.mp3"))
    assert check.reason == "unsafe_folder"


def _source(root: Path, relative: PureWindowsPath) -> SourceIdentity:
    return SourceIdentity(
        path=root.joinpath(*relative.parts),
        size_bytes=10,
        modified_time_ns=1,
        sha256_hex="0" * 64,
    )


_VALUES = ManagedID3Values(
    title="T",
    artist="A",
    album_artist=None,
    album=None,
    track_number=None,
    track_total=None,
    disc_number=None,
    disc_total=None,
    date=None,
    genre="Rock",
)


def test_a_manifest_keeps_a_doubled_underscore_name(tmp_path: Path) -> None:
    root = (tmp_path / "Music").absolute()
    relative = PureWindowsPath("Main Library\\Kid Rock\\Any Given Sunday\\09 F__k That.mp3")
    manifest = build_mutation_manifest(
        decision_id="d",
        source=_source(root, relative),
        managed_values=_VALUES,
        library_root=root,
        target_relative_path=relative,
        backup_root=(tmp_path / "Backups").absolute(),
    )
    assert not manifest.requires_source_removal


def test_a_manifest_refuses_an_over_long_kept_path_and_a_non_canonical_new_name(
    tmp_path: Path,
) -> None:
    root = (tmp_path / "Music").absolute()
    backups = (tmp_path / "Backups").absolute()
    long_path = _path_of_length(241)
    with pytest.raises(ValueError, match="safe Windows path"):
        build_mutation_manifest(
            decision_id="d",
            source=_source(root, long_path),
            managed_values=_VALUES,
            library_root=root,
            target_relative_path=long_path,
            backup_root=backups,
        )
    current = PureWindowsPath("Main Library\\Bad__Folder\\Old.mp3")
    # The kept folder may keep its doubled underscore; a new name must be canonical.
    build_mutation_manifest(
        decision_id="d",
        source=_source(root, current),
        managed_values=_VALUES,
        library_root=root,
        target_relative_path=PureWindowsPath("Main Library\\Bad__Folder\\New Name.mp3"),
        backup_root=backups,
    )
    with pytest.raises(ValueError, match="safe Windows path"):
        build_mutation_manifest(
            decision_id="d",
            source=_source(root, current),
            managed_values=_VALUES,
            library_root=root,
            target_relative_path=PureWindowsPath("Main Library\\Bad__Folder\\New__Name.mp3"),
            backup_root=backups,
        )
