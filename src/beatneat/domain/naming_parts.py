"""The parts a file or folder name is built from, and the text between < and > (0.9.2).

A pattern is plain text with parts in braces: ``{album_artist}/{album}< ({year})>/{title}.mp3``.
The parts are a fixed list (:data:`NAMING_PARTS`); nothing is executed.

* **Text between < and >** is left out, together with the signs, when a part in it has no value.
  The two signs cannot occur in a Windows name, so no name needs them. They do not nest.
* **A part that can be missing** (the year, the genre, the track and the disc number) must stand
  between < and >, so a missing value leaves nothing behind. The five older parts keep their
  words for a missing value ("Unknown Album") outside the signs and may stand inside them too.
* **Album values** (:class:`AlbumParts`: the year, the genre, the first letter) are one value for
  all songs of an album. ``application/album_name_parts`` settles them; the renderer refuses a
  pattern that needs them when nobody did, so no caller can split an album by forgetting it.
  The first letter is left out, like a text between < and >, when the album has none.
* **The track and the disc number** belong in the file name. In a folder they would split an
  album, so such a pattern is refused.

A pattern with none of this (*plain*) is rendered exactly as before 0.9.2.
"""

from __future__ import annotations

import re
import string
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import combinations
from typing import Final

from beatneat.domain.analytics import release_year


class NamingError(ValueError):
    """A naming template or metadata value cannot produce a safe relative path."""


@dataclass(frozen=True, slots=True)
class NamingPart:
    """One part a pattern may hold, as Settings shows it."""

    name: str
    label: str
    explanation: str
    insert: str
    # It can be missing, so it must stand between < and >.
    optional: bool = False
    # One value for all songs of an album.
    album_value: bool = False
    # In a folder it would split an album.
    file_name_only: bool = False
    # Since 0.9.2: a pattern that holds it is not *plain*.
    added: bool = False

    @property
    def field(self) -> str:
        return "{" + self.name + "}"


NAMING_PARTS: Final[tuple[NamingPart, ...]] = (
    NamingPart(
        "album_artist",
        "Album artist",
        "The artist the whole album belongs to.",
        "{album_artist}",
    ),
    NamingPart("album", "Album", "The album's title.", "{album}"),
    NamingPart(
        "year",
        "Year",
        "The year the album came out. All songs of an album get the same year.",
        "< ({year})>",
        optional=True,
        album_value=True,
        added=True,
    ),
    NamingPart("artist", "Artist", "The artist of this song.", "{artist}"),
    NamingPart("title", "Title", "The song's title.", "{title}"),
    NamingPart(
        "disc_track",
        "Disc and track",
        "Disc and track number together, such as 01-03.",
        "{disc_track}",
    ),
    NamingPart(
        "track",
        "Track",
        "The track number alone, such as 03. For the file name.",
        "<{track} - >",
        optional=True,
        file_name_only=True,
        added=True,
    ),
    NamingPart(
        "disc",
        "Disc",
        "The disc number alone, such as 1. For the file name. Single-disc numbering applies.",
        "<{disc}->",
        optional=True,
        file_name_only=True,
        added=True,
    ),
    NamingPart(
        "genre",
        "Genre",
        "The genre found by research. If none was found, songs with a genre must agree.",
        "< [{genre}]>",
        optional=True,
        album_value=True,
        added=True,
    ),
    NamingPart(
        "first_letter",
        "First letter",
        'The album artist\'s first letter, without "The". No folder if an album has several.',
        "{first_letter}",
        album_value=True,
        added=True,
    ),
    NamingPart(
        "edition",
        "Edition",
        "The edition, such as 2012 remaster, of the release approved in Review. "
        "Your disc may differ.",
        "< ({edition})>",
        optional=True,
        album_value=True,
        added=True,
    ),
    NamingPart(
        "release_type",
        "Release type",
        "The type in English, such as Live, EP or Album. Three quarters of known types must agree.",
        "< [{release_type}]>",
        optional=True,
        album_value=True,
        added=True,
    ),
)
RELEASE_PARTS: Final = frozenset(("edition", "release_type"))
PRIMARY_TYPES: Final = ("Album", "EP", "Single", "Broadcast", "Other")
SPECIAL_TYPES: Final = ("Live", "Compilation", "Soundtrack", "Remix")
EDITION_LIMIT: Final = 40
PARTS_BY_NAME: Final = {part.name: part for part in NAMING_PARTS}
_ADDED: Final = frozenset(part.name for part in NAMING_PARTS if part.added)
# The parts every pattern had before 0.9.2.
OLDER_PARTS: Final = frozenset(part.name for part in NAMING_PARTS if not part.added)
_OPTIONAL: Final = frozenset(part.name for part in NAMING_PARTS if part.optional)
_ALBUM_VALUES: Final = frozenset(part.name for part in NAMING_PARTS if part.album_value)
# ``disc_track`` is an older part: plain patterns keep it in a folder, as before 0.9.2.
_FILE_NAME_ONLY: Final = frozenset(
    ("disc_track", *(part.name for part in NAMING_PARTS if part.file_name_only))
)
_LETTER: Final = "first_letter"

_UNSAFE_LEVEL: Final = (
    "A folder or file name in the pattern is empty or only dots. Look for // or .. in it."
)
_EXTENSION: Final = ".mp3"
# What joins two parts. Left over beside a text that fell out, it goes too.
_JOINERS: Final = " -\N{EN DASH}\N{EM DASH}_,;\N{MIDDLE DOT}"
_OPENING: Final = "([{"
_CLOSING: Final = ")]}"
_EMPTY_BRACKETS: Final = re.compile(
    r"\([" + re.escape(_JOINERS) + r"]*\)|\[[" + re.escape(_JOINERS) + r"]*\]"
    r"|\{[" + re.escape(_JOINERS) + r"]*\}"
)
# The years an album can have come out in: sound recording began in 1860.
_FIRST_YEAR, _LAST_YEAR = 1860, 2099
_OTHER_LETTERS: Final = "0-9"
# The most characters of a genre a name takes; longer ones end at a word.
GENRE_CHARACTERS: Final = 60


@dataclass(frozen=True, slots=True)
class AlbumParts:
    """The values all songs of one album share in their names.

    ``year`` and ``genre`` are None when the album has none or its songs disagree,
    ``first_letter`` when its album artists don't share one or its present folder has none. It is
    the letter of the folders: in a file name each song has the letter of its own album artist.
    ``disc_folder``: the disc folder ("CD1") below the album's folder this song is in and stays in.
    ``folder``: the folder the album has or just got; a name uses it as it is, so every song of
    the album gets the same one. None: the folder is made from the values.
    ``year_said``: how many of the dated songs carry the year, when not all of them do.
    ``left_out``: the title of the album whose folder it would have been, then what the new folder
    does without for that reason ("year", "genre").
    """

    year: str | None = None
    genre: str | None = None
    first_letter: str | None = None
    disc_folder: str | None = None
    folder: tuple[str, ...] | None = None
    year_said: tuple[int, int] | None = field(default=None, compare=False)
    left_out: tuple[str, ...] = field(default=(), compare=False)
    release_note: str = field(default="", compare=False)
    # A known plain edition beats a retained folder label. A tie keeps it.
    plain_edition: bool = field(default=False, compare=False)
    edition: str | None = None
    release_type: str | None = None

    @property
    def values(self) -> tuple[str | None, str | None, str | None, str | None, str | None]:
        """What the folder says about the album, without where it is."""

        return self.year, self.genre, self.first_letter, self.edition, self.release_type


@dataclass(frozen=True, slots=True)
class _Text:
    text: str


@dataclass(frozen=True, slots=True)
class PartField:
    """A part inside a checked pattern."""

    name: str


type _Item = _Text | PartField
type Component = tuple[_Item, ...]


@dataclass(frozen=True, slots=True)
class _Optional:
    items: tuple[_Item, ...]

    @property
    def fields(self) -> frozenset[str]:
        return frozenset(item.name for item in self.items if isinstance(item, PartField))


@dataclass(frozen=True, slots=True)
class NamingPattern:
    """A checked pattern. ``plain``: rendered exactly as before 0.9.2."""

    text: str
    plain: bool
    tokens: tuple[_Item | _Optional, ...] = ()
    fields: frozenset[str] = frozenset()
    folder_fields: frozenset[str] = frozenset()

    @property
    def album_fields(self) -> frozenset[str]:
        """The values of the album, not of the song, the pattern holds anywhere."""

        return (self.fields & _ALBUM_VALUES - {_LETTER}) | self.album_folder_fields

    @property
    def album_folder_fields(self) -> frozenset[str]:
        """The album values a folder of the pattern holds: these could split an album."""

        return self.folder_fields & _ALBUM_VALUES

    @property
    def album_name_fields(self) -> frozenset[str]:
        """The album values the file name can hold. Where a missing value takes its folder along
        ("{album_artist} - <{year}/>{title}"), the file name takes over what stood before it."""

        values = sorted(self.album_fields)
        names = (
            self.components(self.fields - set(missing))[-1]
            for count in range(len(values) + 1)
            for missing in combinations(values, count)
        )
        return (self.album_fields - {_LETTER}) & {
            item.name for name in names for item in name if isinstance(item, PartField)
        }

    @property
    def without_new_parts(self) -> str:
        """The pattern without the parts of 0.9.2, as one would have written it before."""

        return "/".join(
            "".join(
                item.text if isinstance(item, _Text) else "{" + item.name + "}" for item in level
            )
            for level in self.components(self.fields - _ADDED)
        )

    @property
    def base_folder_fields(self) -> frozenset[str]:
        """The parts the folders hold without the parts of 0.9.2: what files songs together."""

        return frozenset(
            item.name
            for level in self.components(self.fields - _ADDED)[:-1]
            for item in level
            if isinstance(item, PartField)
        )

    def components(self, present: frozenset[str]) -> tuple[Component, ...]:
        """The folders and the file name for a song that has the parts ``present``."""

        return _components(self, present & self.fields)


def parse_naming_pattern(template: object) -> NamingPattern:
    """Check ``template`` and take it apart; NamingError in plain words when it is wrong."""

    if not isinstance(template, str):
        raise NamingError("The naming template must be text.")
    return _parse(template)


@lru_cache(maxsize=256)
def _parse(template: str) -> NamingPattern:
    if not template or template != template.strip() or "\x00" in template:
        raise NamingError("Type a pattern, without a space at either end.")
    normalized = template.replace("\\", "/")
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        raise NamingError(
            "The pattern starts in the Library folder. Leave out the drive and the first /."
        )
    fields = _check_fields(normalized)
    folder_text, _slash, _name = normalized.rpartition("/")
    signs = "<" in normalized or ">" in normalized
    if not signs and not fields & _ADDED:
        _check_levels(normalized.split("/"))
        return NamingPattern(
            template, True, fields=fields, folder_fields=_fields_of(folder_text) & fields
        )
    try:
        tokens = _tokens(normalized)
    except NamingError:
        if fields & _ADDED:
            raise
        # A pattern saved before 0.9.2 that holds a stray sign keeps its names ("_").
        _check_levels(normalized.split("/"))
        return NamingPattern(
            template, True, fields=fields, folder_fields=_fields_of(folder_text) & fields
        )
    pattern = NamingPattern(
        template, False, tokens=tokens, fields=fields, folder_fields=_folder_fields(tokens)
    )
    _check_pattern(pattern)
    return pattern


def pattern_note(template: str) -> str | None:
    """A hint for a pattern that works, but perhaps not as meant: a stray < or >, which names
    cannot hold, or a folder between the artist's and the album's."""

    if "<" not in template and ">" not in template:
        return None
    pattern = parse_naming_pattern(template)
    if not pattern.plain:
        return _folder_between_note(template.replace("\\", "/"))
    try:
        _tokens(template.replace("\\", "/"))
    except NamingError as error:
        return f'{error} Now every < and > becomes "_" in the name.'
    return None  # pragma: no cover - a plain pattern with signs always has such an error


def _folder_between_note(normalized: str) -> str | None:
    levels = [_fields_of(level) for level in normalized.split("/")[:-1]]
    for above, level, below in zip(levels, levels[1:], levels[2:], strict=False):
        if (
            above & {"album_artist", "artist"}
            and level <= {"year", "genre", *RELEASE_PARTS}
            and "album" in below
        ):
            return (
                "This pattern puts a folder between the artist and the album. Artist pictures "
                "and notes go into the folder right above the album, so they would go there."
            )
    return None


def insert_part(template: str, cursor: int, part: NamingPart) -> tuple[str, int]:
    """``template`` with ``part`` added, and the cursor after it.

    The part goes to the cursor. Where it would break the pattern (inside another part, after
    the extension, or a track number in a folder) it goes where it usually stands: the year and
    the genre after the album, the first letter in front, the rest in the file name.
    """

    name_start = max(template.rfind("/"), template.rfind("\\")) + 1
    name_end = len(template)
    if template.casefold().endswith(_EXTENSION):
        name_end -= len(_EXTENSION)
    album = template.find("{album}")
    if part.name == "first_letter":
        usual = 0
    elif part.album_value and 0 <= album < name_end:
        usual = album + len("{album}")
    else:
        usual = name_start if part.file_name_only else name_end
    if (inside := re.search(r"\{[^{}]*$", template[:cursor])) is not None:
        cursor = template.find("}", inside.start()) + 1
    at_level_start = template[cursor - 1 : cursor] in {"/", "\\"}
    if 0 < cursor <= name_end and (part.name != "first_letter" or at_level_start):
        found = _with_part(template, cursor, part, name_start)
        try:
            parse_naming_pattern(found[0])
        except NamingError:
            pass
        else:
            return found
    found = _with_part(template, usual, part, name_start)
    if part.name in RELEASE_PARTS:
        try:
            parse_naming_pattern(found[0])
        except NamingError:
            # The last slash may itself be inside an optional group. Prepending a
            # complete level avoids nesting groups or writing into the file name.
            text = "<" + part.field + "/>"
            return text + template, len(text)
    return found


def _with_part(template: str, cursor: int, part: NamingPart, name_start: int) -> tuple[str, int]:
    text = part.insert
    before = template[:cursor]
    if before.count("<") > before.count(">"):
        # Already between < and >: a second pair cannot stand inside.
        text = text.replace("<", "").replace(">", "")
    if part.name == "first_letter":
        text += "/"
    elif not part.added and cursor > name_start and before.endswith(("}", ">")):
        text = f" - {text}"
    return before + text + template[cursor:], cursor + len(text)


_YEAR_TEXT: Final = r"(?:[\(\[](?:19|20)\d{2}[\)\]]|(?:19|20)\d{2})"
_ONLY_YEAR: Final = re.compile(rf"\s*{_YEAR_TEXT}\s*")
_DASH: Final = "[-\N{EN DASH}\N{EM DASH}]"
# "1969 - ", "[1969] - " or "[1969] " before a name; a bare "1969 " may be its first word.
_YEAR_BEFORE: Final = re.compile(
    rf"^\s*(?:{_YEAR_TEXT}\s+{_DASH}\s+|[\(\[](?:19|20)\d{{2}}[\)\]]\s+)(?=\S)"
)
_YEAR_AFTER: Final = re.compile(
    rf"(?<=\S)(?:\s+{_DASH}\s+{_YEAR_TEXT}|\s+[\(\[](?:19|20)\d{{2}}[\)\]]|\s+(?:19|20)\d{{2}})\s*$"
)


def names_a_year(text: str | None) -> bool:
    """A name that is a year and nothing else, as a pattern writes it: "1969" or "[1969]"."""

    return text is not None and _ONLY_YEAR.fullmatch(text) is not None


def without_leading_year(name: str) -> str:
    """``name`` without a year a pattern wrote before it ("1969 - Coastlines")."""

    return _YEAR_BEFORE.sub("", name)


def names_without_year(name: str) -> tuple[str, ...]:
    """``name``, then what it may be without the year a pattern adds: "Coastlines (1969)" is
    "Coastlines", and "1999 - Harbour Hits 1961" is "Harbour Hits 1961" first."""

    before = without_leading_year(name)
    found = (name, before, _YEAR_AFTER.sub("", name), _YEAR_AFTER.sub("", before))
    return tuple(dict.fromkeys(found))


def _fields_of(text: str) -> frozenset[str]:
    return frozenset(re.findall(r"\{([a-z_]+)\}", text))


def _check_levels(levels: Iterable[str]) -> None:
    if any(not level or level in {".", ".."} for level in levels):
        raise NamingError(_UNSAFE_LEVEL)


def _check_fields(normalized: str) -> frozenset[str]:
    found: set[str] = set()
    try:
        for _literal, name, format_spec, conversion in string.Formatter().parse(normalized):
            if name is None:
                continue
            if name not in PARTS_BY_NAME:
                known = ", ".join(part.field for part in NAMING_PARTS)
                raise NamingError(f"BeatNeat has no part named {{{name}}}. The parts are: {known}.")
            if format_spec or conversion:
                raise NamingError(
                    f"Write the part as {{{name}}}, with nothing else between the braces."
                )
            found.add(name)
    except NamingError:
        raise
    except ValueError as exc:
        raise NamingError("A { or } is missing its other half.") from exc
    return frozenset(found)


def _tokens(normalized: str) -> tuple[_Item | _Optional, ...]:
    tokens: list[_Item | _Optional] = []
    inside: list[_Item] | None = None

    def add(item: _Item) -> None:
        (tokens if inside is None else inside).append(item)

    for literal, name, _spec, _conversion in string.Formatter().parse(normalized):
        for piece in re.split(r"([<>])", literal):
            if piece == "<":
                if inside is not None:
                    raise NamingError("A < can't stand between < and >. Close the first one first.")
                inside = []
            elif piece == ">":
                if inside is None:
                    raise NamingError("A > has no < before it.")
                group = _Optional(tuple(inside))
                if not group.fields:
                    raise NamingError("The text between < and > needs a part, such as {year}.")
                tokens.append(group)
                inside = None
            elif piece:
                add(_Text(piece))
        if name is not None:
            add(PartField(name))
    if inside is not None:
        raise NamingError("A < has no > after it.")
    return tuple(tokens)


def _folder_fields(tokens: tuple[_Item | _Optional, ...]) -> frozenset[str]:
    """The parts with a folder separator anywhere after them."""

    flat: list[_Item] = []
    for token in tokens:
        flat.extend(token.items if isinstance(token, _Optional) else (token,))
    last = max(
        (index for index, item in enumerate(flat) if isinstance(item, _Text) and "/" in item.text),
        default=-1,
    )
    return frozenset(item.name for item in flat[: max(last, 0)] if isinstance(item, PartField))


def _check_pattern(pattern: NamingPattern) -> None:
    bare = {token.name for token in pattern.tokens if isinstance(token, PartField)}
    if pattern.fields & RELEASE_PARTS:
        # A slash in a later optional group may go away. Try each group with only
        # its own fields present, so even then no release label can reach the file name.
        required = (
            token.fields
            for token in pattern.tokens
            if isinstance(token, _Optional) and token.fields & RELEASE_PARTS
        )
        for present in (pattern.fields, *required):
            for item in pattern.components(present)[-1]:
                if isinstance(item, PartField) and item.name in RELEASE_PARTS:
                    raise NamingError(
                        f"{PARTS_BY_NAME[item.name].field} belongs in a folder, before the last /."
                    )
    for name in sorted(bare & _OPTIONAL):
        part = PARTS_BY_NAME[name]
        raise NamingError(
            f"{part.field} can be missing. Put it between < and > with the text that belongs to "
            f"it, such as {part.insert}. Without a value BeatNeat leaves all of it out."
        )
    misplaced = sorted(pattern.folder_fields & _FILE_NAME_ONLY)
    if misplaced:
        field = PARTS_BY_NAME[misplaced[0]].field
        raise NamingError(
            f"{field} belongs in the file name, after the last /. In a folder it would split "
            "every album."
        )
    last = pattern.tokens[-1]
    if not isinstance(last, _Text) or not last.text.casefold().endswith(_EXTENSION):
        raise NamingError("The pattern must end in .mp3. It stands for each file's own extension.")
    full = _components(pattern, pattern.fields)
    empty = _components(pattern, pattern.fields - _OPTIONAL - {_LETTER})
    bare_only = _components(pattern, frozenset(bare))
    for levels in (full, empty, bare_only):
        if any(_shown(level) in {".", ".."} for level in levels):
            raise NamingError(_UNSAFE_LEVEL)
        if not _shown(levels[-1])[: -len(_EXTENSION)].strip(_JOINERS + "."):
            raise NamingError("The file name needs a part that is always there, such as {title}.")
        for level in levels:
            if _EMPTY_BRACKETS.search(_shown(level)):
                raise NamingError(
                    "Put the brackets between < and > too, such as < ({year})>. Otherwise they "
                    "stay behind without a year."
                )


def _shown(component: Component) -> str:
    return "".join(item.text if isinstance(item, _Text) else "x" for item in component)


@lru_cache(maxsize=1_024)
def _components(pattern: NamingPattern, present: frozenset[str]) -> tuple[Component, ...]:
    """The levels of ``pattern`` without the optional texts that miss a part, and without the
    first letter when the album has none.

    Where a text fell out, what joined it to its neighbours goes too: " - " at an end, the second
    of two joiners in the middle. A level that held nothing else is left out. Only the pattern's
    own text is touched, never a value.
    """

    levels: list[list[_Item | None]] = [[]]  # None marks where a text fell out
    for token in pattern.tokens:
        if isinstance(token, _Optional) and not token.fields <= present:
            levels[-1].append(None)
            continue
        if isinstance(token, PartField) and token.name == _LETTER and _LETTER not in present:
            levels[-1].append(None)
            continue
        for item in token.items if isinstance(token, _Optional) else (token,):
            if isinstance(item, PartField):
                levels[-1].append(item)
                continue
            first, *others = item.text.split("/")
            if first:
                levels[-1].append(_Text(first))
            for other in others:
                levels.append([_Text(other)] if other else [])
    result: list[Component] = []
    for index, level in enumerate(levels):
        name = index == len(levels) - 1
        tidied = _tidied(level, name=name)
        if not tidied and None in level and not name:
            continue
        if not tidied:
            raise NamingError(_UNSAFE_LEVEL)
        result.append(tidied)
    return tuple(result)


def _tidied(level: list[_Item | None], *, name: bool) -> Component:
    extension = ""
    items = list(level)
    if name and items and isinstance(items[-1], _Text):
        text = items[-1].text
        if text.casefold().endswith(_EXTENSION):
            extension = text[-len(_EXTENSION) :]
            items[-1:] = [_Text(text[: -len(_EXTENSION)])] if text[: -len(_EXTENSION)] else []
    kept: list[_Item] = []
    gap = False
    for item in items:
        if item is None:
            gap = True
            continue
        if isinstance(item, _Text):
            text = item.text
            previous = kept[-1] if kept else None
            if gap:
                if previous is None:
                    text = text.lstrip(_JOINERS)
                elif isinstance(previous, _Text):
                    if len(kept) == 1 and not previous.text.strip(_JOINERS):
                        before, text = "", text.lstrip(_JOINERS)  # nothing stands before them
                    else:
                        before, text = _joined(previous.text, text)
                    kept[-1:] = [_Text(before)] if before else []
            if not text:
                continue  # the gap stays open for the next item
            if kept and isinstance(kept[-1], _Text):
                kept[-1] = _Text(kept[-1].text + text)
            else:
                kept.append(_Text(text))
        else:
            kept.append(item)
        gap = False
    if gap and kept and isinstance(kept[-1], _Text):
        text = kept[-1].text.rstrip(_JOINERS)
        kept[-1:] = [_Text(text)] if text else []
    if extension:
        if kept and isinstance(kept[-1], _Text):
            kept[-1] = _Text(kept[-1].text + extension)
        else:
            kept.append(_Text(extension))
    return tuple(kept)


def _joined(left: str, right: str) -> tuple[str, str]:
    """Two pattern texts that now meet: the longer of their joiners stays, none at a bracket."""

    left_core, right_core = left.rstrip(_JOINERS), right.lstrip(_JOINERS)
    left_joiner, right_joiner = left[len(left_core) :], right[: len(right) - len(right_core)]
    if left_core.endswith(tuple(_OPENING)):
        return left_core, right_core
    if right_core.startswith(tuple(_CLOSING)):
        return left_core, right_core
    if len(right_joiner) > len(left_joiner):
        return left_core, right
    return left, right_core


def album_year(value: object, year: object = None) -> str | None:
    """The year of a date as the Library's Year column shows it, or None. ``year``: the year tag,
    which comes first, as there."""

    date = None if value is None or isinstance(value, bool) else str(value).strip()
    found = release_year(year, date, _LAST_YEAR)
    return str(found) if found is not None and found >= _FIRST_YEAR else None


def plausible_year(year: str) -> bool:
    """Whether an album can have come out in ``year`` (four digits)."""

    return _FIRST_YEAR <= int(year) <= _LAST_YEAR


def album_genre(value: object) -> str | None:
    """A genre as a name takes it, at most 60 characters, or None."""

    text = " ".join(value.split()) if isinstance(value, str) else ""
    if len(text) > GENRE_CHARACTERS:
        cut = text[:GENRE_CHARACTERS]
        text = cut.rpartition(" ")[0] or cut
    return text or None


def first_letter(album_artist: str) -> str:
    """The letter an album artist is filed under: "B" for "The Beatles", "0-9" for "38 Special".

    Accents fall away ("É" is "E"); another script keeps its own first character.
    """

    text = unicodedata.normalize("NFC", album_artist).strip()
    head, _space, rest = text.partition(" ")
    if head.casefold() == "the" and rest.strip():
        text = rest.strip()
    for character in text:
        if not character.isalnum():
            continue
        if not character.isalpha():
            return _OTHER_LETTERS
        base = unicodedata.normalize("NFKD", character)[0]
        return (base if base.isascii() and base.isalpha() else character).upper()[0]
    return _OTHER_LETTERS


__all__ = [
    "GENRE_CHARACTERS",
    "NAMING_PARTS",
    "OLDER_PARTS",
    "PARTS_BY_NAME",
    "RELEASE_PARTS",
    "AlbumParts",
    "Component",
    "NamingError",
    "NamingPart",
    "NamingPattern",
    "PartField",
    "album_genre",
    "album_year",
    "first_letter",
    "insert_part",
    "names_a_year",
    "names_without_year",
    "parse_naming_pattern",
    "pattern_note",
    "plausible_year",
    "without_leading_year",
]
