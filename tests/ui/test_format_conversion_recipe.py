"""What Format conversion's cards mean, without a window (0.9.10)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from beatneat.automation.format_conversion_operations import (
    FormatConversionRequest,
)
from beatneat.config import UserSettings
from beatneat.ui.format_conversion_files import FileRow
from beatneat.ui.format_conversion_page import _sizes
from beatneat.ui.format_conversion_recipe import (
    LOSSLESS,
    TARGETS,
    Place,
    Recipe,
    Scope,
    presets,
    request,
    sentence,
    to_convert,
    why_not,
)
from beatneat.ui.window_text import without_break_marks

COUNTS = {".flac": 1202, ".mp3": 900, ".wav": 8, ".wave": 1, ".shn": 3, ".m4a": 40}
WAV = Recipe(kinds=frozenset({"wav", "shn"}))


def test_every_ready_made_recipe_reads_as_one_sentence() -> None:
    recipes = presets(UserSettings())
    said = {
        name: sentence(recipe, Scope(), to_convert(recipe, COUNTS), "E:\\Player", 8).plain
        for name, recipe in recipes.items()
    }
    assert said == {
        "wav": "Convert 12 WAV and SHN files in the whole Library to FLAC, level 8, in place of "
        "the originals.",
        "alac": "Convert 1,214 lossless files in the whole Library to ALAC (M4A), beside the "
        "originals.",
        "mp3": "Convert 1,214 lossless files in the whole Library to MP3 VBR V0, as copies in "
        "E:\\Player.",
    }


@pytest.mark.parametrize(
    ("recipe", "scope", "count", "said"),
    [
        (Recipe(), Scope(), None, "every file in the whole Library to FLAC, level 8"),
        (WAV, Scope(), None, "the WAV and SHN files in the whole Library"),
        (WAV, Scope(), 1, "1 WAV and SHN file in the whole Library"),
        (WAV, Scope("folder", folder="Music"), 0, "0 files of the chosen kinds in Music"),
        (Recipe(kinds=LOSSLESS), Scope("folder"), None, "in a folder you choose to FLAC"),
        (Recipe(quality=5.0), Scope("folder", folder="D:\\Tapes"), 2, "in D:\\Tapes to FLAC, le"),
        (Recipe(), Scope("album", album="Low Tide"), 2, "2 files of the album Low Tide to"),
        (Recipe(), Scope("album"), None, "every file of an album you name to"),
        (Recipe(), Scope("paths", selected=2), 2, "2 files that you selected in Library to"),
        (Recipe(target="opus", bitrate=128), Scope(), 2, "to Opus, 128 kbps, beside"),
        (Recipe(target="ogg_vorbis", quality=6.5), Scope(), 2, "to Ogg Vorbis, quality 6.5,"),
        (Recipe(location="mirror_tree"), Scope(), 2, "into the same folders under a folder you c"),
        (Recipe(kinds=frozenset("abcd")), Scope(), 2, "2 files of the chosen kinds in"),
    ],
)
def test_the_sentence_says_what_is_chosen(
    recipe: Recipe, scope: Scope, count: int | None, said: str
) -> None:
    assert said in sentence(recipe, scope, count, "", 8).plain


def test_a_name_from_a_file_is_never_markup() -> None:
    text = sentence(Recipe(), Scope("album", album="<i>Low</i> & Tide"), 2, "", 8)
    assert "<i>Low</i> & Tide" in text.plain
    assert "<b>of the album &lt;i&gt;Low&lt;/i&gt; &amp; Tide</b>" in without_break_marks(text.rich)


def test_a_file_that_has_the_format_is_converted_only_when_another_file_comes_of_it() -> None:
    beside = Recipe()
    assert to_convert(beside, COUNTS) == sum(COUNTS.values()) - COUNTS[".flac"]
    assert to_convert(replace(beside, location="replace"), COUNTS) == sum(COUNTS.values())
    assert to_convert(replace(beside, kinds=frozenset()), COUNTS) == 0


def test_copies_add_space_and_replacements_compare_sizes() -> None:
    row = FileRow("One.wav", "One.opus", "done", 6_500_000, new_size=1_600_000)
    assert _sizes([row]) == "New copies take up 1.6 MB. Originals kept."
    assert _sizes([replace(row, item={"retire_source": True})]) == "6.5 MB became 1.6 MB."


def test_opus_beside_wave_skips_existing_opus() -> None:
    assert to_convert(Recipe(target="opus"), {".wav": 1, ".opus": 1}) == 1


def test_every_choice_makes_a_request_the_converter_takes(tmp_path: Path) -> None:
    out = Place(output=str(tmp_path))
    for _name, target in TARGETS:
        for location in ("beside", "replace", "mirror_tree", "export_only"):
            document = request(Recipe(target=target, location=location), Scope(), out)
            FormatConversionRequest.model_validate(document)
            assert ("output_root" in document) == (location in {"mirror_tree", "export_only"})
            assert bool(document.get("pilot_first")) == (location in {"beside", "replace"})
    assert request(WAV, Scope(), Place())["scope"] == {
        "library": True,
        "suffixes": ["shn", "wav", "wave"],
    }
    exact = request(Recipe(quality=5.0), Scope(), Place())
    assert exact["quality"] == 5 and isinstance(exact["quality"], int)
    assert request(Recipe(target="aac", quality=2.5), Scope(), Place())["quality"] == 2.5
    album = request(Recipe(), Scope("album", album="Low Tide"), Place())
    assert album["scope"]["album_artist"] is None and "pilot_first" not in album


@pytest.mark.parametrize(
    ("recipe", "scope", "place", "count", "why"),
    [
        (Recipe(), Scope("paths"), Place(), None, "Select tracks in Library first"),
        (Recipe(), Scope("album"), Place(), None, "Name an album first."),
        (Recipe(), Scope("folder"), Place(), None, "Choose a folder first."),
        (Recipe(kinds=frozenset()), Scope(), Place(), 0, "Choose at least one kind of file."),
        (Recipe(location="export_only"), Scope(), Place(), 2, "Choose the folder for the new"),
        (Recipe(), Scope(), Place(), 0, "There is no file of these kinds here to convert."),
    ],
)
def test_what_is_missing_is_said_before_a_plan(
    recipe: Recipe, scope: Scope, place: Place, count: int | None, why: str
) -> None:
    assert why_not(recipe, scope, place, count).startswith(why)
    assert why_not(Recipe(), Scope(), Place(), None) == ""


def test_conversion_accepts_all_selected_tracks() -> None:
    paths = (Path("song.mp3"),) * 300_000
    scope = Scope("paths", paths=paths, selected=len(paths))
    assert why_not(Recipe(), scope, Place(), None) == ""
    assert Scope("paths", paths=paths[:-1], selected=len(paths)).missing()
