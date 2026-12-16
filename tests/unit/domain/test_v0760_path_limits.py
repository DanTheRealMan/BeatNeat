"""v0.7.60: every derived copy's name is bounded; the limits are explicit.

Example: a valid 176-character, 190-byte target name made a staged copy name of
248 characters and 262 UTF-8 bytes (".<stem>.<64-hex>.stage.mp3"), which the NAS (ext4 over
SMB, 255 bytes per name) refused mid-batch.
"""

from __future__ import annotations

from pathlib import PureWindowsPath

import pytest

from beatneat.domain.path_limits import (
    MAX_NAME_UTF8_BYTES,
    WINDOWS_MAX_DIRECTORY_PATH,
    WINDOWS_MAX_PATH,
    bounded_marked_name,
    bounded_operation_name,
    bounded_plain_name,
    legacy_operation_name,
    name_within_limits,
    operation_name_candidates,
    path_limit_violations,
    utf8_length,
    utf16_length,
)

# The production target name (176 characters, 190 UTF-8 bytes).
PRODUCTION_NAME = (
    "Willie Hutch _ Chemical Brothers - Brother\u2019s Gonna Work It Out \u2044 Not Another "
    "Drugstore (Planet Nine Mix) \u2044 Block Rockin\u2019 Beats (The Micronauts Mix) \u2044 "
    "Ride The Rhythm \u2044 It\u2019s.mp3"
)
PRODUCTION_FOLDER = PureWindowsPath(r"M:\Music\MainMusic\Club Style")
MANIFEST_ID = "0aee36aa4fc11fd684343498782bbc0831c0acee0bd8da0a90539b6de5576b8a"


def test_the_production_name_and_its_legacy_staged_name() -> None:
    assert (len(PRODUCTION_NAME), utf8_length(PRODUCTION_NAME)) == (176, 190)
    stem = PRODUCTION_NAME.removesuffix(".mp3")
    legacy = legacy_operation_name(stem=stem, token=MANIFEST_ID, marker="stage", suffix=".mp3")
    assert (len(legacy), utf8_length(legacy)) == (248, 262)
    assert not name_within_limits(legacy)
    assert utf16_length(str(PRODUCTION_FOLDER / legacy)) == 278


def test_a_bounded_name_keeps_the_token_marker_and_suffix_and_fits() -> None:
    stem = PRODUCTION_NAME.removesuffix(".mp3")
    name = bounded_operation_name(
        stem=stem, token=MANIFEST_ID, marker="stage", suffix=".mp3", parent=PRODUCTION_FOLDER
    )
    assert name.startswith(".Willie Hutch _ Chemical Brothers")
    assert name.endswith(f".{MANIFEST_ID}.stage.mp3")
    assert utf8_length(name) <= MAX_NAME_UTF8_BYTES
    # The folder leaves room, so the full path is kept within MAX_PATH too.
    assert utf16_length(str(PRODUCTION_FOLDER / name)) <= WINDOWS_MAX_PATH
    # Deterministic: the journal can bind it and recovery find it again.
    assert name == bounded_operation_name(
        stem=stem, token=MANIFEST_ID, marker="stage", suffix=".mp3", parent=PRODUCTION_FOLDER
    )


def test_a_name_within_the_limits_is_exactly_the_legacy_name() -> None:
    name = bounded_operation_name(
        stem="Artist - Title",
        token=MANIFEST_ID,
        marker="stage",
        suffix=".mp3",
        parent=PRODUCTION_FOLDER,
    )
    assert name == f".Artist - Title.{MANIFEST_ID}.stage.mp3"
    assert operation_name_candidates(
        stem="Artist - Title",
        token=MANIFEST_ID,
        marker="stage",
        suffix=".mp3",
        parent=PRODUCTION_FOLDER,
    ) == (name,)


def test_the_candidates_are_the_bounded_name_then_the_legacy_one() -> None:
    stem = PRODUCTION_NAME.removesuffix(".mp3")
    candidates = operation_name_candidates(
        stem=stem, token=MANIFEST_ID, marker="stage", suffix=".mp3", parent=PRODUCTION_FOLDER
    )
    assert len(candidates) == 2
    assert name_within_limits(candidates[0])
    assert candidates[1] == legacy_operation_name(
        stem=stem, token=MANIFEST_ID, marker="stage", suffix=".mp3"
    )


def test_the_shortened_stem_never_ends_with_a_space_or_a_dot() -> None:
    stem = "A" * 150 + " . " + "B" * 120
    name = bounded_operation_name(stem=stem, token="f" * 32, marker="undo-stage", suffix=".mp3")
    prefix = name[1:].removesuffix(f".{'f' * 32}.undo-stage.mp3")
    assert prefix == prefix.rstrip(" .")
    assert utf8_length(name) <= MAX_NAME_UTF8_BYTES


def test_four_byte_characters_are_counted_in_bytes_and_utf16_units() -> None:
    stem = "\N{GUITAR}" * 120  # 480 UTF-8 bytes, 240 UTF-16 units
    name = bounded_operation_name(stem=stem, token="a" * 32, marker="tmp")
    assert utf8_length(name) <= 255 and utf16_length(name) <= 255
    assert name.endswith(f".{'a' * 32}.tmp")


def test_a_folder_too_deep_for_max_path_falls_back_to_the_name_limits() -> None:
    deep = PureWindowsPath("C:\\" + "\\".join(["folder" * 6] * 7))
    assert utf16_length(str(deep)) > WINDOWS_MAX_PATH - 80
    name = bounded_operation_name(
        stem="Short Song", token=MANIFEST_ID, marker="stage", suffix=".mp3", parent=deep
    )
    # The name cannot fit MAX_PATH there at all: only the name limits apply, nothing is cut.
    assert name == f".Short Song.{MANIFEST_ID}.stage.mp3"


def test_the_path_rule_shortens_a_name_whose_full_path_would_pass_max_path() -> None:
    folder = PureWindowsPath("C:\\" + "x" * 150)
    stem = "y" * 60
    name = bounded_operation_name(
        stem=stem, token=MANIFEST_ID, marker="stage", suffix=".mp3", parent=folder
    )
    assert utf16_length(str(folder / name)) == WINDOWS_MAX_PATH
    assert name.endswith(f".{MANIFEST_ID}.stage.mp3") and name.startswith(".yyy")


def test_an_empty_stem_leaves_only_the_token_marker_and_suffix() -> None:
    folder = PureWindowsPath("C:\\" + "x" * 180)
    name = bounded_operation_name(
        stem="z" * 100, token=MANIFEST_ID, marker="stage", suffix=".mp3", parent=folder
    )
    assert name == f".{MANIFEST_ID}.stage.mp3"


def test_a_marked_name_gets_a_digest_of_the_full_name_when_shortened() -> None:
    short = bounded_marked_name(name="Song.mp3", marker="rollback")
    assert short == ".Song.mp3.rollback"
    first = bounded_marked_name(name="Q" * 250 + "1.mp3", marker="rollback")
    second = bounded_marked_name(name="Q" * 250 + "2.mp3", marker="rollback")
    assert first != second
    assert name_within_limits(first) and first.endswith(".rollback")


def test_a_plain_name_keeps_its_prefix_and_suffix() -> None:
    assert bounded_plain_name(prefix="0001-", stem="Song", suffix=".mp3") == "0001-Song.mp3"
    long = bounded_plain_name(prefix="0001-", stem="\u2019" * 100, suffix=".mp3")
    assert long.startswith("0001-") and long.endswith(".mp3")
    assert utf8_length(long) <= MAX_NAME_UTF8_BYTES


@pytest.mark.parametrize(
    ("name", "strict", "limits"),
    [
        ("a" * 251 + ".mp3", True, []),
        ("\u2019" * 90 + ".mp3", True, ["name_utf8_bytes"]),
        ("\u2019" * 90 + ".mp3", False, []),
        ("a" * 256, True, ["name_utf8_bytes", "name_utf16_units"]),
    ],
)
def test_path_limit_violations_of_a_name(name: str, strict: bool, limits: list[str]) -> None:
    found = path_limit_violations(
        PureWindowsPath("C:\\x") / name, role="target", max_path=None, strict_name=strict
    )
    assert [item.limit for item in found] == limits


def test_path_limit_violations_of_a_full_path_and_a_folder() -> None:
    path = PureWindowsPath("C:\\" + "p" * 260)
    (file_violation,) = (
        item
        for item in path_limit_violations(path, role="staged_copy", max_path=WINDOWS_MAX_PATH)
        if item.limit == "path_length"
    )
    assert (file_violation.actual, file_violation.maximum) == (263, WINDOWS_MAX_PATH)
    folder = PureWindowsPath("C:\\" + "f" * 246)
    (folder_violation,) = path_limit_violations(
        folder, role="backup_folder", max_path=WINDOWS_MAX_PATH, directory=True
    )
    assert folder_violation.limit == "directory_path_length"
    assert folder_violation.maximum == WINDOWS_MAX_DIRECTORY_PATH
    assert path_limit_violations(folder, role="backup_folder", max_path=None) == ()
    assert "staged copy" in file_violation.summary()
    assert file_violation.document()["role"] == "staged_copy"
