"""A format conversion as one sentence: what, into what, and where (0.9.10).

:class:`Recipe` is what the cards of **Format conversion** say, without a widget, and
:func:`presets` are the ready-made ones. :func:`sentence` reads a recipe aloud, and
:func:`request` is what the conversion operations take. A kind of files is a file extension;
extensions that mean the same (``.wav`` and ``.wave``) are one kind.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from html import escape
from pathlib import Path
from typing import Any, Final

from beatneat.automation.format_conversion_operations import (
    CONVERSION_PILOT_LOCATIONS,
)
from beatneat.config import UserSettings
from beatneat.domain.format_conversion import ConversionTarget
from beatneat.messages import display_number
from beatneat.ui import review_messages as words
from beatneat.ui.window_text import BREAK_MARK, breakable_at_separators

# The formats to convert into, with the names people know (proper names in every language).
TARGETS: Final = (
    ("FLAC", "flac"),
    ("ALAC (M4A)", "alac"),
    ("WAV", "wav"),
    ("AIFF", "aiff"),
    ("MP3", "mp3"),
    ("AAC (M4A)", "aac"),
    ("Opus", "opus"),
    ("Ogg Vorbis", "ogg_vorbis"),
)
MP3_PRESETS: Final = (("VBR V2", "v2"), ("VBR V0", "v0"), ("CBR 320", "cbr_320"))
LOCATIONS: Final = (
    (words.AUDIO_CONVERT_BESIDE, "beside"),
    (words.CONVERT_LOCATION_MIRROR, "mirror_tree"),
    (words.AUDIO_CONVERT_REPLACE, "replace"),
    (words.CONVERT_LOCATION_EXPORT, "export_only"),
)
# Where a folder for the new files is chosen.
NEEDS_FOLDER: Final = frozenset({"mirror_tree", "export_only"})
SCOPES: Final = ("library", "paths", "album", "folder")
_NAMES: Final = {value: name for name, value in TARGETS}
_PRESET_NAMES: Final = {value: name for name, value in MP3_PRESETS}
# The other extensions of a kind.
_ALSO: Final[Mapping[str, tuple[str, ...]]] = {"wav": ("wave",), "aiff": ("aif", "aifc")}
_KIND: Final = {other: kind for kind, others in _ALSO.items() for other in others}
# Kinds that hold every sample of their recording.
LOSSLESS: Final = frozenset({"flac", "wav", "shn", "aiff", "ape", "wv", "tta"})
# So many kinds are named one by one, the best known first.
_NAMED: Final = 3
_ORDER: Final = ("flac", "wav", "shn", "aiff", "ape", "mp3")
_LONG_WORD: Final = re.compile(rf"([^\s{BREAK_MARK}]{{24}})(?=[^\s{BREAK_MARK}])")
_SEPARATORS: Final = os.sep + (os.altsep or "")
# Around the parts of the sentence that the person chose.
_OPEN, _CLOSE = "\ue000", "\ue001"

type Counts = Mapping[str, int]


@dataclass(frozen=True, slots=True)
class Recipe:
    """What the cards say. ``kinds`` None is every kind of file; ``quality`` None the format's
    own, ``bitrate`` 0 the encoder's, ``rate`` 0 and ``bits`` None those of the original."""

    kinds: frozenset[str] | None = None
    target: str = "flac"
    quality: float | None = None
    preset: str = "v2"
    bitrate: int = 0
    rate: int = 0
    bits: int | None = None
    location: str = "beside"
    by_album: bool = False
    convert_matching: bool = False

    def suffixes(self) -> list[str]:
        """The extensions of the chosen kinds; none for every kind."""

        return sorted(end for kind in self.kinds or () for end in (kind, *_ALSO.get(kind, ())))

    def new_suffix(self) -> str:
        return ConversionTarget(self.target).suffix

    @property
    def lossless(self) -> bool:
        return ConversionTarget(self.target).lossless


@dataclass(frozen=True, slots=True)
class Scope:
    """Where the files are: the whole Library, the tracks selected there, an album, a folder."""

    kind: str = "library"
    paths: tuple[Path, ...] = ()
    album: str = ""
    album_artist: str = ""
    folder: str = ""
    # How many tracks are selected in Library.
    selected: int = 0

    def missing(self) -> str:
        """What the person has to choose first; "" when nothing is missing."""

        if self.kind == "paths" and (not self.selected or len(self.paths) != self.selected):
            return words.CONVERT_CHOOSE_TRACKS()
        if self.kind == "album" and not self.album:
            return words.CONVERT_CHOOSE_ALBUM()
        if self.kind == "folder" and not self.folder:
            return words.CONVERT_CHOOSE_FOLDER()
        return ""

    def document(self) -> dict[str, Any]:
        choices: dict[str, dict[str, Any]] = {
            "paths": {"paths": [str(path) for path in self.paths]},
            "album": {"album": self.album, "album_artist": self.album_artist or None},
            "folder": {"folder": self.folder},
            "library": {"library": True},
        }
        return choices[self.kind]


@dataclass(frozen=True, slots=True)
class Place:
    """Where the new files go, besides the recipe's location: the folder for them, how large an
    embedded cover may be, and whether a large choice starts with its first files."""

    output: str = ""
    cover: int = 0
    pilot: bool = True


@dataclass(frozen=True, slots=True)
class Sentence:
    """The recipe in words, and the same words as rich text with the choices in bold."""

    plain: str
    rich: str = field(compare=False)


def presets(settings: UserSettings) -> dict[str, Recipe]:
    """The ready-made recipes by their name, in the order the page offers them."""

    recipes = {
        "wav": Recipe(
            kinds=frozenset({"wav", "shn"}),
            location="replace" if settings.lossless_conversion_replace_originals else "beside",
        ),
        "alac": Recipe(
            kinds=LOSSLESS,
            target="alac",
            location=_near_the_originals(settings.conversion_location),
        ),
        "mp3": Recipe(
            kinds=LOSSLESS,
            target="mp3",
            preset="v0",
            location="export_only",
            by_album=settings.conversion_export_by_album,
        ),
    }
    if not settings.lossless_conversion_enabled:
        del recipes["wav"]
    return recipes


def _near_the_originals(location: str) -> str:
    return "beside" if location in NEEDS_FOLDER else location


def kind_of(suffix: str) -> str:
    """The kind of files an extension (".WAVE") belongs to ("wav")."""

    bare = suffix.removeprefix(".").casefold()
    return _KIND.get(bare, bare)


def count_kinds(paths: Iterable[Path]) -> Counter[str]:
    """How many of ``paths`` have each extension; nothing is read."""

    return Counter(path.suffix.casefold() for path in paths)


def kinds_in(counts: Counts) -> Counter[str]:
    """The same counts by kind."""

    kinds: Counter[str] = Counter()
    for suffix, count in counts.items():
        kinds[kind_of(suffix)] += count
    return kinds


def to_convert(recipe: Recipe, counts: Counts) -> int:
    """How many files of ``counts`` the recipe converts. Beside the originals, a file with the
    new extension stays as it is."""

    return sum(
        count
        for suffix, count in counts.items()
        if (recipe.kinds is None or kind_of(suffix) in recipe.kinds)
        and not (recipe.location == "beside" and suffix == recipe.new_suffix())
    )


def _place(kind: str) -> tuple[int, str]:
    return (_ORDER.index(kind) if kind in _ORDER else len(_ORDER), kind)


def _joined(kinds: Collection[str]) -> str:
    names = [kind.upper() for kind in sorted(kinds, key=_place)]
    if len(names) == 1:
        return names[0]
    return words.CONVERT_AND(first=", ".join(names[:-1]), last=names[-1])


def _what(recipe: Recipe, count: int | None) -> str:
    kinds = recipe.kinds
    if kinds is None:
        return words.CONVERT_WHAT_ALL() if count is None else words.CONVERT_WHAT_COUNT(n=count)
    if kinds == LOSSLESS:
        return (
            words.CONVERT_WHAT_ALL_LOSSLESS()
            if count is None
            else words.CONVERT_WHAT_LOSSLESS(n=count)
        )
    if not kinds or len(kinds) > _NAMED or count == 0:
        return words.CONVERT_WHAT_ALL_SOME() if count is None else words.CONVERT_WHAT_SOME(n=count)
    named = _joined(kinds)
    if count is None:
        return words.CONVERT_WHAT_ALL_KINDS(kinds=named)
    return words.CONVERT_WHAT_KINDS(n=count, kinds=named)


def _source(scope: Scope) -> str:
    if scope.kind == "library":
        return words.CONVERT_IN_LIBRARY()
    if scope.kind == "paths":
        return words.CONVERT_IN_SELECTION()
    if scope.kind == "album":
        if not scope.album:
            return words.CONVERT_IN_NO_ALBUM()
        return words.CONVERT_IN_ALBUM(album=scope.album)
    if not scope.folder:
        return words.CONVERT_IN_NO_FOLDER()
    return words.CONVERT_IN_FOLDER(folder=scope.folder)


def format_words(recipe: Recipe, flac_level: int) -> str:
    """The new format with its quality: "FLAC, level 8", "MP3 VBR V0", "Opus, 128 kbps"."""

    name = _NAMES[recipe.target]
    if recipe.target == "mp3":
        return f"{name} {_PRESET_NAMES[recipe.preset]}"
    if recipe.target == "flac":
        level = flac_level if recipe.quality is None else recipe.quality
        return words.CONVERT_TO_LEVEL(format=name, level=display_number(level))
    if recipe.target in {"aac", "opus"} and recipe.bitrate:
        return words.CONVERT_TO_BITRATE(format=name, rate=display_number(recipe.bitrate))
    if recipe.quality is not None:
        return words.CONVERT_TO_QUALITY(
            format=name, level=display_number(recipe.quality, decimals=1)
        )
    return name


def format_name(target: str) -> str:
    """The format of a plan by its name alone: "FLAC"."""

    return _NAMES.get(target, target.upper())


def _where(recipe: Recipe, output: str) -> str:
    if recipe.location == "beside":
        return words.CONVERT_BESIDE()
    if recipe.location == "replace":
        return words.CONVERT_INSTEAD()
    label = words.CONVERT_MIRRORED if recipe.location == "mirror_tree" else words.CONVERT_EXPORTED
    return label(folder=output or words.CONVERT_NO_OUTPUT())


def sentence(
    recipe: Recipe, scope: Scope, count: int | None, output: str, flac_level: int
) -> Sentence:
    """The whole recipe in one sentence. ``count``: how many files it converts, if known."""

    def chosen(text: str) -> str:
        return f"{_OPEN}{text}{_CLOSE}"

    marked = words.CONVERT_SENTENCE(
        what=chosen(_what(recipe, count)),
        source=chosen(_source(scope)),
        format=chosen(format_words(recipe, flac_level)),
        place=chosen(_where(recipe, output)),
    )
    # A long path has no space to wrap at, and would make the whole page wider than its window.
    wraps = _LONG_WORD.sub(rf"\1{BREAK_MARK}", breakable_at_separators(marked))
    return Sentence(
        marked.replace(_OPEN, "").replace(_CLOSE, ""),
        escape(wraps).replace(_OPEN, "<b>").replace(_CLOSE, "</b>"),
    )


def offers_pilot(recipe: Recipe, scope: Scope) -> bool:
    """Whether a large choice may start with its first files (never one album: it stays whole)."""

    return scope.kind != "album" and recipe.location in CONVERSION_PILOT_LOCATIONS


def why_not(recipe: Recipe, scope: Scope, place: Place, count: int | None) -> str:
    """What is missing before the recipe can be planned; "" when nothing is."""

    if missing := scope.missing():
        return missing
    if recipe.kinds is not None and not recipe.kinds:
        return words.CONVERT_CHOOSE_KIND()
    if recipe.location in NEEDS_FOLDER and not place.output:
        return words.CONVERT_CHOOSE_OUTPUT()
    return words.CONVERT_NOTHING_HERE() if count == 0 else ""


def request(recipe: Recipe, scope: Scope, place: Place) -> dict[str, Any]:
    """What ``library.convert_formats.preview`` takes."""

    values: dict[str, Any] = {
        "scope": {**scope.document(), "suffixes": recipe.suffixes()},
        "target": recipe.target,
        "location": recipe.location,
        "sample_rate_cap_hz": recipe.rate or None,
        "sample_bits_cap": recipe.bits,
        "cover_max_dimension": place.cover,
    }
    if recipe.convert_matching:
        values["convert_matching"] = True
    if recipe.target == "mp3":
        values["mp3_preset"] = recipe.preset
    if recipe.quality is not None and recipe.target in {"flac", "aac", "ogg_vorbis"}:
        quality = recipe.quality
        values["quality"] = int(quality) if float(quality).is_integer() else quality
    if recipe.target in {"aac", "opus"} and recipe.bitrate:
        values["bitrate_kbps"] = recipe.bitrate
    if recipe.location in NEEDS_FOLDER:
        values["output_root"] = place.output
        if recipe.location == "export_only":
            values["export_by_album"] = recipe.by_album
    if place.pilot and offers_pilot(recipe, scope):
        values["pilot_first"] = True
    return values


def short_name(path: str) -> str:
    """The file name of a path, or the path itself when it has none."""

    # Not a path object: a question about 10,000 files asks for 10,000 names.
    return os.path.basename(path.rstrip(_SEPARATORS)) or path


__all__ = [
    "LOCATIONS",
    "LOSSLESS",
    "MP3_PRESETS",
    "NEEDS_FOLDER",
    "SCOPES",
    "TARGETS",
    "Counts",
    "Place",
    "Recipe",
    "Scope",
    "Sentence",
    "count_kinds",
    "format_name",
    "format_words",
    "kind_of",
    "kinds_in",
    "offers_pilot",
    "presets",
    "request",
    "sentence",
    "short_name",
    "to_convert",
    "why_not",
]
