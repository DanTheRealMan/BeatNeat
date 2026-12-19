"""Junk genres and one spelling per genre (0.8.21; rulings dm and dn).

Rule (dm): the genre "BadMusic" is junk, never a real genre. Rule (dn): one
spelling per genre everywhere, the most common spelling among its case and whitespace variants.

Junk genres (``junk_genres``, default ``["BadMusic"]``) count as no genre everywhere: a value
whose components (an ID3v2.3 save joins several genres with "/", Vorbis and ID3v2.4 store them
as separate values) include a junk name is junk. A write never carries one, Review shows it as
no genre, and the genre repair (``library.genres.repair``) restores the real genre.

The canonical spelling of a genre is the most common spelling among the library's current
values with the same key (Unicode NFC, trimmed, inner whitespace collapsed, case-folded):
"Rock" for "ROCK", "rock" and "Rock " when "Rock" is the most common (``genre_spelling`` =
``most_common``, the default; ``leave`` keeps every spelling as it is).

This module is pure: the library's counts come from the caller (``application/genre_policy``).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Literal

from beatneat.domain.genre_text import (
    compact_genre,
    decade_key,
    genre_components,
    genre_key,
    same_characters,
    spelling_key,
    without_brackets,
)
from beatneat.domain.genre_vocabulary import (
    DEFAULT_CONTENT_LABELS,
    DEFAULT_DESCRIPTORS,
    DEFAULT_MERGES,
    HOLIDAY_GENRE,
    GenreDescriptors,
    GenreMerges,
    GenreValues,
    christmas_style,
    holiday_of,
    label_keys,
    looks_garbled,
)

# The "(garbled text)" entry of ``junk_genres`` stands for any value with mojibake characters
# (``genre_vocabulary.looks_garbled``), such as a Shift-JIS name read as cp1252.
GARBLED_ENTRY: Final = "(garbled text)"
# Rule (do): the default junk genres.
DEFAULT_JUNK_GENRES: Final[tuple[str, ...]] = (
    "BadMusic",
    "Other",
    "genre",
    "General Unclassifiable",
    "default",
    "Miscellaneous",
    "misc",
    "Unknown",
    "None",
    "Various",
    "rp",
    GARBLED_ENTRY,
)
MAX_JUNK_GENRES: Final = 50
MAX_GENRE_LENGTH: Final = 100
GENRE_SPELLINGS: Final[tuple[str, ...]] = ("most_common", "leave")
type GenreSpelling = Literal["most_common", "leave"]
# Values that name no genre: they count as no value when a genre is restored. "Other" is kept
# only when it is the only value any source has (``placeholder_genre``).
_NO_VALUE_KEYS: Final = frozenset({"", "unknown", "none", "no genre", "genre", "n/a", "-"})
_OTHER_KEY: Final = "other"
_GARBLED_KEY: Final = GARBLED_ENTRY.casefold()
_SEPARATED: Final = re.compile(r"[/;]")
# An ID3v1 numeric genre in a TCON frame: "(17)", "17", "(17)Rock", "(RX)", "(CR)".
# 0.8.23 (decade genres): the parenthesised code may carry a refinement
# ("(17)Rock"); a bare number is a code only on its own ("17"), so "80's", "1970's" and
# "2Pac Mix" are never read as codes (0.8.21 turned them into "'s", "0's" and "Pac Mix").
_PARENTHESISED: Final = re.compile(r"^\s*\((\d{1,3}|RX|CR)\)\s*(.*?)\s*$")
_BARE_CODE: Final = re.compile(r"^\s*(\d{1,3})\s*$")


def junk_keys(names: Iterable[str]) -> frozenset[str]:
    """The keys of the configured junk genres."""

    return frozenset(key for name in names if (key := genre_key(name)))


def _junk_part(value: str, junk: frozenset[str]) -> bool:
    if genre_key(value) in junk or genre_key(without_brackets(value)) in junk:
        return True  # "<Unknown>" is Unknown
    if _GARBLED_KEY in junk:
        return looks_garbled(value)
    return False


def is_junk_genre(value: str | None, junk: frozenset[str]) -> bool:
    """Whether ``value`` is, or contains, a junk genre (case and spacing ignored; with the
    "(garbled text)" entry, mojibake too)."""

    if value is None or not junk:
        return False
    if _junk_part(value, junk):
        return True
    return any(_junk_part(part, junk) for part in genre_components(value))


def without_junk(value: str | None, junk: frozenset[str]) -> str | None:
    """``value`` without its junk components ("Alternative Rock/BadMusic/Grunge" ->
    "Alternative Rock/Grunge"); ``None`` when nothing real remains."""

    compact = compact_genre(value)
    if compact is None:
        return None
    if not is_junk_genre(compact, junk):
        return compact
    if _junk_part(compact, junk):
        return None
    kept = [part for part in genre_components(compact) if not _junk_part(part, junk)]
    return "/".join(kept) or None


def numeric_genre_name(value: str) -> str | None:
    """The name of an ID3v1 numeric genre ("(17)" -> "Rock", "(17)Rock" -> "Rock", "(RX)" ->
    "Remix"); ``None`` when ``value`` is not one or names an unknown number."""

    match = _PARENTHESISED.match(value)
    if match is not None:
        code = match.group(1)
        rest = compact_genre(match.group(2))
        if rest is not None and not rest.startswith("("):
            return rest  # "(17)Rock": the refinement is the name
    else:
        bare = _BARE_CODE.match(value)
        if bare is None:
            return None
        code = bare.group(1)
    if code == "RX":
        return "Remix"
    if code == "CR":
        return "Cover"
    from mutagen.id3 import TCON  # the ID3v1 genre table (Winamp extensions included)

    index = int(code)
    names: list[str] = list(getattr(TCON, "GENRES", ()))
    if 0 <= index < len(names):
        return str(names[index])
    return None


def placeholder_genre(value: str | None) -> Literal["none", "other"] | None:
    """``"none"`` for a value that names no genre ("Unknown", empty), ``"other"`` for "Other",
    ``None`` for a real genre."""

    compact = compact_genre(value)
    if compact is None:
        return "none"
    key = genre_key(without_brackets(compact))
    if key in _NO_VALUE_KEYS:
        return "none"
    if key == _OTHER_KEY:
        return "other"
    return None


def canonical_spellings(counts: Mapping[str, int]) -> dict[str, str]:
    """For each genre key, its most common spelling among ``counts`` (spelling -> files).

    Ties go to the spelling with more capitals at word starts ("Rock" before "rock"), then to
    the fewer capitals overall ("Rock" before "ROCK"), then to the code-point order, so the map
    never depends on the order of the counts.
    """

    best: dict[str, tuple[int, int, int, int, str]] = {}
    for spelling, count in spelling_counts(counts).items():
        if count <= 0:
            continue
        key = spelling_key(spelling)
        initials = sum(1 for word in spelling.split(" ") if word[:1].isupper())
        capitals = sum(1 for character in spelling if character.isupper())
        # A decade's tie goes to its plain spelling ("70s", "1970s").
        plain = 0 if spelling.casefold() == key else 1
        rank = (-count, plain, -initials, capitals, spelling)
        current = best.get(key)
        if current is None or rank < current:
            best[key] = rank
    return {key: rank[4] for key, rank in best.items()}


def spelling_counts(counts: Mapping[str, int]) -> dict[str, int]:
    """``counts`` with the spellings that compact to the same text merged ("Rock " into
    "Rock")."""

    merged: dict[str, int] = {}
    for raw, count in counts.items():
        spelling = compact_genre(raw)
        if spelling is not None:
            merged[spelling] = merged.get(spelling, 0) + int(count)
    return merged


type GenreCategory = Literal[
    "junk",
    "missing",
    "spelling",
    "merge",
    "list",
    "descriptor",
    "content_label",
    "holiday",
    "keep",
    "refused",
]
GENRE_CATEGORIES: Final[tuple[GenreCategory, ...]] = (
    "junk",
    "missing",
    "spelling",
    "merge",
    "list",
    "descriptor",
    "content_label",
    "holiday",
    "keep",
    "refused",
)


@dataclass(frozen=True, slots=True)
class GenreClassification:
    """What the genre rules say about one value (``GenrePolicy.classify``).

    ``target`` is the one value it becomes when the rules alone decide it (``None``: it needs
    evidence: a junk or missing genre is restored from its sources, a descriptor needs its
    style, a list under ``single`` needs its most applicable part). ``values`` are every genre
    the value names after the rules, in order (a held ``needs_several`` row carries several).
    """

    category: GenreCategory
    target: str | None
    values: tuple[str, ...] = ()
    needs_several: bool = False
    note: str = ""

    @property
    def changes(self) -> bool:
        return self.category not in {"keep", "content_label"}


@dataclass(frozen=True, slots=True)
class GenrePolicy:
    """The junk genres and the canonical spellings one decision applies.

    ``written`` is the genre a write may carry for a value: ``None`` for a junk value (its real
    components are kept), the canonical spelling under ``most_common``. ``shown`` is what Review
    shows: ``None`` for junk.
    """

    junk: frozenset[str] = field(default_factory=lambda: junk_keys(DEFAULT_JUNK_GENRES))
    spelling: GenreSpelling = "most_common"
    canonical: Mapping[str, str] = field(default_factory=dict)
    # Rulings (dp)-(dr): the merge map, descriptors, content labels and the two choices.
    merges: GenreMerges = field(default_factory=lambda: GenreMerges.parse(DEFAULT_MERGES))
    descriptors: frozenset[str] = field(default_factory=lambda: label_keys(DEFAULT_DESCRIPTORS))
    content_labels: frozenset[str] = field(
        default_factory=lambda: label_keys(DEFAULT_CONTENT_LABELS)
    )
    values: GenreValues = "multiple"
    descriptor_mode: GenreDescriptors = "add_style"

    @classmethod
    def from_settings(
        cls, settings: object, canonical: Mapping[str, str] | None = None
    ) -> GenrePolicy:
        names = getattr(settings, "junk_genres", DEFAULT_JUNK_GENRES)
        spelling = getattr(settings, "genre_spelling", "most_common")
        values = getattr(settings, "genre_values", "multiple")
        descriptors = getattr(settings, "genre_descriptors", "add_style")
        return cls(
            junk=junk_keys(names),
            spelling="leave" if spelling == "leave" else "most_common",
            canonical=dict(canonical or {}),
            merges=GenreMerges.parse(getattr(settings, "genre_merges", DEFAULT_MERGES)),
            descriptors=label_keys(
                getattr(settings, "genre_descriptor_values", DEFAULT_DESCRIPTORS)
            ),
            content_labels=label_keys(
                getattr(settings, "genre_content_labels", DEFAULT_CONTENT_LABELS)
            ),
            values="single" if values == "single" else "multiple",
            descriptor_mode="replace" if descriptors == "replace" else "add_style",
        )

    def is_content_label(self, value: str | None) -> bool:
        return value is not None and genre_key(value) in self.content_labels

    def is_descriptor(self, value: str | None) -> bool:
        """A descriptor value (``genre_descriptor_values``) or a decade (1950s-2020s in any
        spelling: the rule for vague genres)."""

        if value is None:
            return False
        return genre_key(value) in self.descriptors or decade_key(value) is not None

    def whole(self, value: str) -> bool:
        """Whether a value with "/" is one genre name (a merge's, a label's), not a list."""

        key = genre_key(value)
        return key in self.merges.wholes() or key in self.content_labels or key in self.descriptors

    def merged(self, value: str | None) -> str | None:
        """``value`` after the merge map (itself when no rule applies)."""

        compact = compact_genre(value)
        if compact is None or self.is_content_label(compact):
            return compact
        return self.merges.merged(compact) or compact

    def is_junk(self, value: str | None) -> bool:
        return is_junk_genre(value, self.junk)

    def spelled(self, value: str | None) -> str | None:
        """``value`` in its canonical spelling (each component of a joined value)."""

        compact = compact_genre(value)
        if compact is None or self.spelling == "leave" or not self.canonical:
            return compact
        whole = self.canonical.get(spelling_key(compact))
        if whole is not None:
            # The guard: a spelling never changes a value's letters or digits.
            return whole if same_characters(compact, whole) else compact
        parts = genre_components(compact)
        if len(parts) < 2:
            return compact
        respelled = []
        for part in parts:
            found = self.canonical.get(spelling_key(part), part)
            respelled.append(found if same_characters(part, found) else part)
        return "/".join(respelled)

    def parts(self, value: str | None) -> tuple[str, ...]:
        """The genres a value names, each as a write carries it: an ID3 numeric genre named,
        junk dropped, merged, in its canonical spelling; duplicates and values that name none
        dropped. A whole name with "/" ("Hip-Hop/Rap", "Religious/Nature") is one genre."""

        compact = compact_genre(value)
        if compact is None:
            return ()
        named = numeric_genre_name(compact)
        if named is not None:
            compact = named
        clean = without_junk(compact, self.junk)
        if clean is None:
            return ()
        if self.is_content_label(clean) or self.whole(clean):
            pieces: tuple[str, ...] = (clean,)
        else:
            whole = self.written(clean)
            if whole is not None and not _SEPARATED.search(whole):
                pieces = (whole,)
            else:
                pieces = genre_components(clean)
        found: list[str] = []
        keys: set[str] = set()
        for piece in pieces:
            written = self.written(piece)
            if written is None or placeholder_genre(written) == "none":
                continue
            key = genre_key(written)
            if key not in keys:
                keys.add(key)
                found.append(written)
        return tuple(found)

    def classify(
        self,
        value: str | None,
        *,
        album: str | None = None,
        title: str | None = None,
    ) -> GenreClassification:
        """The category and target of one genre value under the saved settings (the one
        function the repair plan, the write paths, Review and Analytics share)."""

        compact = compact_genre(value)
        several = self.values == "multiple"
        if compact is not None and self.is_junk(compact):
            kept = self.parts(compact)
            return GenreClassification(
                "junk", None, kept, note="a junk genre counts as no genre; restore the real one"
            )
        if compact is None or placeholder_genre(compact) == "none":
            return GenreClassification("missing", None, note="no genre")
        if self.is_content_label(compact):
            return GenreClassification(
                "content_label", compact, (compact,), note="a content label stays as it is"
            )
        style = christmas_style(compact)
        if style is not None:
            parts = tuple(dict.fromkeys(("Christmas", *self.parts(style))))
            return GenreClassification(
                "holiday",
                None if several and len(parts) > 1 else "Christmas",
                parts,
                needs_several=several and len(parts) > 1,
                note="Christmas plus its style",
            )
        if genre_key(compact) == genre_key(HOLIDAY_GENRE):
            found = holiday_of(album, title)
            if found is None:
                return GenreClassification("keep", compact, (compact,), note="Holiday stays")
            return GenreClassification(
                "holiday",
                None if several else found[0],
                (compact, found[0]) if several else (found[0],),
                needs_several=several,
                note=f'the album or title names {found[0]} ("{found[1]}")',
            )
        if self.is_descriptor(compact):
            spelled = self.spelled(compact) or compact
            return GenreClassification(
                "descriptor",
                None,
                (spelled,),
                note=(
                    "a decade; its real style comes from the evidence"
                    if decade_key(compact) is not None
                    else "a descriptor; its real style comes from the evidence"
                ),
            )
        parts = self.parts(compact)
        if (
            not self.whole(compact)
            and len(genre_components(compact)) > 1
            and self.merges.merged(compact) is None
        ):
            if len(parts) == 1:
                return GenreClassification("list", parts[0], parts, note="one genre")
            return GenreClassification(
                "list",
                None,
                parts,
                needs_several=several and len(parts) > 1,
                note=f"{len(parts)} genres",
            )
        if not parts or parts[0] == compact:
            return GenreClassification("keep", compact, (compact,))
        if self.merges.merged(compact) is not None:
            return GenreClassification("merge", parts[0], parts, note="genre merges")
        if numeric_genre_name(compact) is not None:
            return GenreClassification("spelling", parts[0], parts, note="an ID3 genre code")
        if not same_characters(compact, parts[0]):
            # The guard: a rule that would drop or change letters or digits is refused and the
            # value reported, never written (0.8.21 turned "80's" into "'s").
            return GenreClassification(
                "refused",
                None,
                (compact,),
                note=f"the rules would change its letters or digits ({parts[0]!r})",
            )
        return GenreClassification("spelling", parts[0], parts, note="the most common spelling")

    def classify_genres(
        self,
        genres: Sequence[str],
        *,
        album: str | None = None,
        title: str | None = None,
    ) -> GenreClassification:
        """The category and values of a file's genres (0.8.36 part LM): one genre is
        ``classify``'s; several are classified one by one and combined.

        * a junk genre among them: ``junk``, its values every real genre the others name (the
          repair adds the restored genre beside them);
        * nothing real left: ``missing``;
        * only descriptors (and content labels): ``descriptor`` (the style comes from the
          evidence); a descriptor beside a real style already is what rule (dq) asks for;
        * under ``multiple``, genres the rules leave as they are: ``keep``;
        * otherwise a ``list`` of the written genres in the file's order (several under
          ``multiple``; under ``single`` the repair keeps the most applicable).
        """

        names = tuple(name for name in genres if compact_genre(name))
        if len(names) <= 1:
            return self.classify(names[0] if names else None, album=album, title=title)
        several = self.values == "multiple"
        combined: list[str] = []
        keys: set[str] = set()
        junk = refused = False
        notes: list[str] = []
        for name in names:
            found = self.classify(name, album=album, title=title)
            junk = junk or found.category == "junk"
            refused = refused or found.category == "refused"
            if found.category == "holiday" and found.note:
                notes.append(found.note)
            for value in found.values:
                key = genre_key(value)
                if key not in keys:
                    keys.add(key)
                    combined.append(value)
        values = tuple(combined)
        if junk:
            return GenreClassification(
                "junk", None, values, note="a junk genre counts as no genre; restore the real one"
            )
        if not values:
            return GenreClassification("missing", None, note="no genre")
        if refused:
            return GenreClassification(
                "refused", None, names, note="the rules would change a genre's letters or digits"
            )
        styles = [
            value
            for value in values
            if not self.is_descriptor(value) and not self.is_content_label(value)
        ]
        if not styles and any(self.is_descriptor(value) for value in values):
            return GenreClassification(
                "descriptor",
                None,
                values,
                note="descriptors; the real style comes from the evidence",
            )
        if several and values == names:
            return GenreClassification("keep", names[0], names)
        if several and len(values) > 1:
            return GenreClassification(
                "list",
                None,
                values,
                needs_several=True,
                note="; ".join([f"{len(values)} genres", *notes]),
            )
        if len(values) == 1:
            return GenreClassification("list", values[0], values, note="one genre")
        return GenreClassification("list", None, values, note=f"{len(values)} genres")

    def written(self, value: str | None) -> str | None:
        """The genre a write carries for ``value``: junk removed, the whole value merged, the
        canonical spelling (a content label as it is)."""

        clean = without_junk(value, self.junk)
        if clean is None or self.is_content_label(clean):
            return clean
        merged = self.merges.merged(clean)
        return self.spelled(merged if merged is not None else clean)

    def shown(self, value: str | None) -> str | None:
        """What Review shows for a file's genre: ``None`` (no genre) for a junk value."""

        if self.is_junk(value):
            return without_junk(value, self.junk)
        return compact_genre(value)

    def carried(self, source: str | None, target: str | None) -> str | None:
        """The genre a carry between copies writes to ``target``: ``source``'s real genre, or the
        target's own real genre when the source has none (a junk value is never carried and a
        copy's real genre is never replaced by a junk or missing one)."""

        return self.written(source) or self.written(target)

    def written_genres(self, genres: Iterable[str]) -> tuple[str, ...]:
        """The genres a write carries for a file's genres (0.8.36 part LM): each one
        ``written`` (junk dropped, merged, in its canonical spelling), in order, a genre named
        twice once."""

        found: list[str] = []
        keys: set[str] = set()
        for genre in genres:
            written = self.written(genre)
            if written is None or placeholder_genre(written) == "none":
                continue
            key = genre_key(written)
            if key not in keys:
                keys.add(key)
                found.append(written)
        return tuple(found)


def genre_write_fields(
    policy: GenrePolicy, metadata: object, *, several_format: str = "plex"
) -> dict[str, Any]:
    """The genre fields of a ``ManagedID3Values`` that keeps a file's genres (0.8.36 part LM):
    a tool that writes other fields (artist names, release ids, comment frames, rating frames)
    never drops a genre, carries no junk genre and never joins several genres into one "A/B"
    text.

    * The genres are already as the rules write them: ``genre`` is the file's first stored
      value, so the writer keeps every genre exactly.
    * Otherwise the written genres (junk dropped, merged, spelled): several as several values
      (``genres``, in ``several_format``), one as ``genre``, none as no genre.
    * A reader that found no list (``genres`` empty): the first genre written, as before.
    """

    first = getattr(metadata, "genre", None)
    genres = tuple(getattr(metadata, "genres", ()) or ())
    if not genres:
        return {"genre": policy.written(first)}
    written = policy.written_genres(genres)
    if written == genres:
        return {"genre": first}
    if len(written) >= 2:
        return {"genre": written[0], "genres": written, "genre_format": several_format}
    return {"genre": written[0] if written else None}


__all__ = [
    "DEFAULT_JUNK_GENRES",
    "GARBLED_ENTRY",
    "GENRE_CATEGORIES",
    "GENRE_SPELLINGS",
    "MAX_GENRE_LENGTH",
    "MAX_JUNK_GENRES",
    "GenreCategory",
    "GenreClassification",
    "GenrePolicy",
    "GenreSpelling",
    "canonical_spellings",
    "compact_genre",
    "genre_components",
    "genre_key",
    "genre_write_fields",
    "is_junk_genre",
    "junk_keys",
    "numeric_genre_name",
    "placeholder_genre",
    "spelling_counts",
    "without_junk",
]
