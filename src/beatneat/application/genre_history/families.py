"""The genre family map: each genre name of the Library placed in a major family (unreleased).

A track's stored genres (``inventory_records.genres``, else its genre tag) are read as the
genre rules read them (``domain/genre_policy.GenrePolicy.parts``: junk genres dropped, a joined
"Rock/Pop" list split, the merge map of the app's vocabulary applied). Each genre is then
placed, in this order:

1. **The app's own names** (``families.json``: ``aliases`` and ``nodes``): the spellings the
   Library uses that MusicBrainz spells otherwise ("Hip-Hop/Rap" is MusicBrainz's "hip hop",
   "Rock & Roll" its "rock and roll") and the app's genres MusicBrainz lacks ("Soundtrack",
   "Holiday"); a descriptor genre (Live Performance, Ballad, Vocal, International, Oldies or a
   decade) is placed by the same table.
2. **The bundled MusicBrainz tree** (``assets/genre_hierarchy``: "subgenre of" and, for a genre
   without a broader one, "fusion of"): a genre takes the family of its nearest broader genre
   that ``placements`` names ("grunge" -> "alternative rock" -> "rock": Rock).
3. **The Discogs styles** (``discogs_styles``: the names of the Discogs genres and styles,
   regrouped into the families): a name Discogs uses and MusicBrainz does not.
4. **Keywords** (``keywords``, in order): a word of the name ("British Blues Rock": rock).
5. Anything else is **Other**, under its own name.

A genre keeps its own identity below the family (a *genre*, keyed by ``genre_key`` of its
MusicBrainz name, or of the name the app or Discogs gives it), so the figures can show a family's
genres. ``depth`` is how far below the family's root the tree places it.

**Several genres on a track.** ``TrackGenres`` holds what the figures and the Library's
drill-downs both need: the track's families and genres, each with an integer weight (``SCALE``
for a whole track). Under the ``full`` counting rule each family and each genre of the track
counts in full; under ``split`` the track's weight is shared evenly by its genres (a family
takes the shares of its genres). Under the ``when_alone`` rule for Other, a genre no family
takes (Holiday, Live Performance) counts as Other only when the track has no genre a family
takes; under ``always`` it counts beside them.

Pure and cached: the map is built once from the bundled files; ``track_genres`` remembers the
few thousand distinct stored values a Library has.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache, lru_cache
from importlib import resources
from typing import Any, Final

from beatneat.application.genre_history.models import GenreFamily, MappingSource
from beatneat.application.genre_taxonomy import bundled_genre_taxonomy
from beatneat.domain.genre_marks import (
    NO_GENRE_FAMILY,
    OTHER_FAMILY,
    Counting,
    OtherRule,
)
from beatneat.domain.genre_policy import GenrePolicy, junk_keys
from beatneat.domain.genre_text import compact_genre, genre_key

# The weight of one whole track: divisible by every count of genres from 1 to 16, so an even
# split is exact in integers (the SQL of the drill-downs sums the same integers).
SCALE: Final = 720_720
_SCHEMA: Final = 1
# The separator of the keys text (``TrackGenres.keys_text``) is never part of a key.
_BAR: Final = "|"


@dataclass(frozen=True, slots=True)
class GenrePlace:
    """Where one genre name belongs: its genre ``key`` and ``name``, its ``family``, how it was
    placed (``source``), its ``depth`` below the family's root (None when unknown), its broader
    genres' keys and the Discogs style it names (a key; None when none)."""

    key: str
    name: str
    family: str
    source: MappingSource
    depth: int | None
    parents: tuple[str, ...]
    style: str | None


@dataclass(frozen=True, slots=True)
class TrackGenres:
    """One stored genre value's genres, placed: ``places`` (each genre once, in order),
    ``spellings`` (the stored text of each genre, aligned with ``places``) and, under the
    rules it was built with, the weights of its families and genres (``SCALE`` is a whole
    track) and the keys text a drill-down matches (``|f:rock|g:hard rock|s:hard rock|``)."""

    places: tuple[GenrePlace, ...]
    spellings: tuple[str, ...]
    families: tuple[tuple[str, int], ...]
    genres: tuple[tuple[str, int], ...]
    keys_text: str
    # Every stored value naming a real genre, once each (the names board's spellings).
    stored: tuple[str, ...] = ()

    @property
    def family_ids(self) -> tuple[str, ...]:
        return tuple(family for family, _weight in self.families)


def _clean_key(text: str) -> str:
    return genre_key(text).replace(_BAR, "/")


class GenreFamilyMap:
    """The bundled family map (``families.json``) over the bundled MusicBrainz tree."""

    def __init__(
        self,
        document: Mapping[str, Any],
        names: Mapping[str, str],
        subgenres: Iterable[tuple[str, str]],
        fusions: Iterable[tuple[str, str]] = (),
    ) -> None:
        if document.get("schema") != _SCHEMA:
            raise ValueError("The genre family map uses an unsupported schema.")
        families: list[GenreFamily] = []
        self.group_family: dict[str, str] = {}
        for order, item in enumerate(document["families"]):
            family = GenreFamily(
                str(item["id"]), str(item["label"]), str(item["description"]), order
            )
            families.append(family)
            for group in item.get("groups", ()):
                self.group_family[str(group)] = family.family_id
        self.families: tuple[GenreFamily, ...] = tuple(families)
        self.by_id: dict[str, GenreFamily] = {item.family_id: item for item in families}
        if NO_GENRE_FAMILY not in self.by_id or OTHER_FAMILY not in self.by_id:
            raise ValueError("The genre family map must have the No genre and Other families.")
        self.order: dict[str, int] = {item.family_id: item.order for item in families}
        roots: dict[str, str] = {}
        for item in document["groups"]:
            family_id = self._family(str(item["id"]))
            for root in item.get("roots", ()):
                roots.setdefault(genre_key(root), family_id)
        self.roots = roots
        self.placements: dict[str, str] = {}
        for group, genres in document["placements"].items():
            family_id = self._family(group)
            for name in genres:
                self.placements.setdefault(genre_key(name), family_id)
        self.aliases: dict[str, str] = {
            genre_key(source): genre_key(target) for source, target in document["aliases"].items()
        }
        self.nodes: dict[str, tuple[str, str]] = {}
        for name, group in document["nodes"].items():
            self.nodes[genre_key(name)] = (name, self._family(group))
        self.styles: dict[str, tuple[str, str]] = {}
        for group, styles in document["discogs_styles"].items():
            family_id = self._family(group)
            for style in styles:
                self.styles.setdefault(genre_key(style), (style, family_id))
        self.keywords: tuple[tuple[re.Pattern[str], str], ...] = tuple(
            (_keyword(word), self._family(group)) for word, group in document["keywords"]
        )
        # The MusicBrainz tree by name (a name two genres share is left out, as the tree does).
        by_name: dict[str, list[str]] = {}
        for identifier, name in names.items():
            by_name.setdefault(genre_key(name), []).append(identifier)
        self._mb_names = {key: names[ids[0]] for key, ids in by_name.items() if len(ids) == 1}
        mb_id = {key: ids[0] for key, ids in by_name.items() if len(ids) == 1}
        id_key = {identifier: key for key, identifier in mb_id.items()}
        self._parents: dict[str, list[str]] = {}
        for parent, child in subgenres:
            if parent in id_key and child in id_key:
                self._parents.setdefault(id_key[child], []).append(id_key[parent])
        self._fusions: dict[str, list[str]] = {}
        for part, fusion in fusions:
            if part in id_key and fusion in id_key:
                self._fusions.setdefault(id_key[fusion], []).append(id_key[part])
        for found in (*self._parents.values(), *self._fusions.values()):
            found.sort()
        self._mb_cache: dict[str, tuple[str, int | None]] = {}
        # What the map is made of (``bundled_family_map``: its files' digest); a stored read
        # counted with another map is never used.
        self.fingerprint = ""

    @property
    def genre_names(self) -> frozenset[str]:
        """Every real genre the map names (``genre_key``): not the odd tag values it only places,
        such as "Music" or "Personal"."""

        return frozenset(
            (
                *self._mb_names,
                *self.placements,
                *self.aliases,
                *self.aliases.values(),
                *self.styles,
            )
        )

    def _family(self, group: str) -> str:
        """The family that takes a group of genres (``families.json``'s ``groups``)."""

        family_id = self.group_family.get(group)
        if family_id is None or family_id == NO_GENRE_FAMILY:
            raise ValueError(f"The genre family map names a group no family takes: {group!r}")
        return family_id

    def label(self, family_id: str) -> str:
        found = self.by_id.get(family_id)
        return found.label if found is not None else family_id

    # -- MusicBrainz ---------------------------------------------------------------------------
    def _mb_family(self, key: str) -> tuple[str, int | None]:
        """The family of a MusicBrainz genre and its depth below the family's root: the nearest
        placed genre up the tree ("subgenre of", then "fusion of" for a genre without a
        broader one), ties to the family order."""

        cached = self._mb_cache.get(key)
        if cached is not None:
            return cached
        found: tuple[str, int | None] | None = None
        seen = {key}
        level: list[str] = [key]
        distance = 0
        while level and found is None:
            hits = [
                (self.order[self.placements[name]], name)
                for name in level
                if name in self.placements
            ]
            if hits:
                _order, name = min(hits)
                family = self.placements[name]
                found = (family, distance + (0 if self.roots.get(name) == family else 1))
                break
            following: list[str] = []
            for name in level:
                for parent in self._parents.get(name) or self._fusions.get(name) or ():
                    if parent not in seen:
                        seen.add(parent)
                        following.append(parent)
            level = sorted(following)
            distance += 1
        if found is None:
            guessed = self._keyword_family(key)
            found = (guessed, None) if guessed is not None else (OTHER_FAMILY, None)
        self._mb_cache[key] = found
        return found

    def _keyword_family(self, key: str) -> str | None:
        for pattern, family_id in self.keywords:
            if pattern.search(key):
                return family_id
        return None

    # -- one genre -----------------------------------------------------------------------------
    @lru_cache(maxsize=16_384)  # noqa: B019 - the map lives for the process
    def place(self, name: str) -> GenrePlace:
        """Place one genre (already a single genre of a track: junk dropped, lists split)."""

        compact = compact_genre(name) or name
        key = genre_key(compact)
        merged = _DEFAULT_POLICY.merged(compact) or compact
        merged_key = genre_key(merged)
        style = self._style_of(merged_key, key)
        target = self.aliases.get(key) or self.aliases.get(merged_key) or merged_key
        for candidate in (key, merged_key, target):
            node = self.nodes.get(candidate)
            if node is not None:
                label, family = node
                source: MappingSource = (
                    "descriptor" if _DEFAULT_POLICY.is_descriptor(compact) else "alias"
                )
                depth = None if family == OTHER_FAMILY else 1
                return GenrePlace(
                    _clean_key(label), label, family, source, depth, self._root_of(family), style
                )
        style = style or self._style_of(target)
        mb_name = self._mb_names.get(target)
        if mb_name is not None:
            family, depth = self._mb_family(target)
            if family == OTHER_FAMILY and target not in self.placements and style is not None:
                # A MusicBrainz genre the tree does not place, named by the Discogs styles.
                family, depth = self.styles[style][1], 1
            parents = tuple(self._parents.get(target, ())) or self._root_of(family, target)
            source = "musicbrainz" if target in (key, merged_key) else "alias"
            return GenrePlace(_clean_key(mb_name), mb_name, family, source, depth, parents, style)
        if _DEFAULT_POLICY.is_descriptor(compact):
            return GenrePlace(
                _clean_key(merged), merged, OTHER_FAMILY, "descriptor", None, (), style
            )
        if style is not None:
            label, family = self.styles[style]
            return GenrePlace(style, label, family, "discogs", 1, self._root_of(family), style)
        family_found = self._keyword_family(merged_key)
        if family_found is not None:
            return GenrePlace(
                _clean_key(merged),
                merged,
                family_found,
                "keyword",
                1,
                self._root_of(family_found),
                style,
            )
        return GenrePlace(_clean_key(merged), merged, OTHER_FAMILY, "none", None, (), style)

    def _style_of(self, *keys: str) -> str | None:
        for key in keys:
            if key in self.styles:
                return key
        return None

    def _root_of(self, family: str, own: str | None = None) -> tuple[str, ...]:
        """A genre placed directly in a family: the family's first root as its broader genre."""

        for root, root_family in self.roots.items():
            if root_family == family and root != own:
                return (_clean_key(self._mb_names.get(root, root)),)
        return ()

    # -- one track -----------------------------------------------------------------------------
    def spelling_places(self, value: str, junk: Sequence[str]) -> tuple[GenrePlace, ...]:
        """The genres one stored spelling names, placed (the names board)."""

        return tuple(self.place(part) for part in _parts(value, tuple(junk)))

    def track_genres(
        self,
        genres: str | None,
        genre: str | None,
        junk: Sequence[str],
        other: OtherRule = "when_alone",
        counting: Counting = "full",
    ) -> TrackGenres:
        return _track_genres(self, genres, genre, tuple(junk), other, counting)


def _keyword(word: str) -> re.Pattern[str]:
    """A keyword as a pattern: a whole word ("rap" never matches "grape"), or a word's start
    with a final ``*`` ("symphon*" matches "symphonic")."""

    if word.endswith("*"):
        return re.compile(r"(?<![a-z0-9])" + re.escape(word[:-1].casefold()))
    return re.compile(r"(?<![a-z0-9])" + re.escape(word.casefold()) + r"(?![a-z0-9])")


# The genre rules a family map reads names with: the app's default vocabulary (merges,
# descriptors, content labels), no junk (the caller's junk genres are dropped first).
_DEFAULT_POLICY: Final = GenrePolicy(junk=frozenset())


def stored_values(genres: str | None, genre: str | None) -> tuple[str, ...]:
    """A track's stored genre values (``db.analytics_expressions.genre_list``'s rule): its
    genres list, else its genre tag."""

    values: list[str] = []
    if genres and genres != "[]":
        try:
            document = json.loads(genres)
        except ValueError:
            document = None
        if isinstance(document, list):
            values = [item for item in document if isinstance(item, str)]
        elif isinstance(document, str):
            values = [document]
    if not values and genre:
        values = [genre]
    return tuple(values)


@lru_cache(maxsize=256)
def _policy_for(junk: tuple[str, ...]) -> GenrePolicy:
    return GenrePolicy(junk=junk_keys(junk))


@lru_cache(maxsize=65_536)
def _parts(value: str, junk: tuple[str, ...]) -> tuple[str, ...]:
    """The genres one stored value names, by the genre rules (cached: a Library has a few
    thousand distinct values)."""

    return _policy_for(junk).parts(value)


@lru_cache(maxsize=131_072)
def _track_genres(
    family_map: GenreFamilyMap,
    genres: str | None,
    genre: str | None,
    junk: tuple[str, ...],
    other: OtherRule,
    counting: Counting,
) -> TrackGenres:
    places: list[GenrePlace] = []
    spellings: list[str] = []
    every: dict[str, str] = {}
    seen: set[str] = set()
    for value in stored_values(genres, genre):
        stored = compact_genre(value)
        parts = _parts(value, junk)
        if parts and stored is not None:
            every.setdefault(_clean_key(stored), stored)
        for part in parts:
            place = family_map.place(part)
            if place.key not in seen:
                seen.add(place.key)
                places.append(place)
                spellings.append(stored or part)
    return _weighted(
        tuple(places), tuple(spellings), tuple(every.values()), family_map, other, counting
    )


def _weighted(
    places: tuple[GenrePlace, ...],
    spellings: tuple[str, ...],
    stored: tuple[str, ...],
    family_map: GenreFamilyMap,
    other: OtherRule,
    counting: Counting,
) -> TrackGenres:
    if not places:
        return TrackGenres((), (), ((NO_GENRE_FAMILY, SCALE),), (), f"|f:{NO_GENRE_FAMILY}|")
    counted = list(places)
    if other == "when_alone" and any(place.family != OTHER_FAMILY for place in places):
        counted = [place for place in places if place.family != OTHER_FAMILY]
    family_counts: dict[str, int] = {}
    for place in counted:
        family_counts[place.family] = family_counts.get(place.family, 0) + 1
    ordered = sorted(family_counts, key=lambda family: family_map.order.get(family, 999))
    if counting == "split":
        families = tuple(
            (family, SCALE * family_counts[family] // len(counted)) for family in ordered
        )
        genres = tuple((place.key, SCALE // len(places)) for place in places)
    else:
        families = tuple((family, SCALE) for family in ordered)
        genres = tuple((place.key, SCALE) for place in places)
    keys = [f"f:{family}" for family in ordered]
    keys += [f"g:{place.key}" for place in places]
    keys += sorted({f"s:{place.style}" for place in places if place.style is not None})
    keys += sorted({f"t:{_clean_key(spelling)}" for spelling in stored})
    return TrackGenres(places, spellings, families, genres, _BAR + _BAR.join(keys) + _BAR, stored)


@cache
def bundled_family_map() -> GenreFamilyMap:
    """The family map shipped with the app, over the bundled MusicBrainz tree and relations."""

    package = resources.files("beatneat").joinpath("assets")
    try:
        families_bytes = package.joinpath("genre_history", "families.json").read_bytes()
        relations_bytes = package.joinpath(
            "genre_hierarchy", "musicbrainz_relations.json"
        ).read_bytes()
        document = json.loads(families_bytes)
        relations = json.loads(relations_bytes)
    except (OSError, ValueError) as exc:
        raise ValueError("The bundled genre family map is unavailable.") from exc
    taxonomy = bundled_genre_taxonomy()
    names = dict(taxonomy.hierarchy._names)
    subgenres = [(str(pair[0]), str(pair[1])) for pair in relations["relations"]["subgenre"]]
    fusions = [(str(pair[0]), str(pair[1])) for pair in relations["relations"]["fusion"]]
    found = GenreFamilyMap(document, names, subgenres, fusions)
    digest = hashlib.sha256(families_bytes + relations_bytes + taxonomy.sha256.encode("ascii"))
    found.fingerprint = digest.hexdigest()
    return found


@cache
def bundled_relations() -> Mapping[str, tuple[tuple[str, str], ...]]:
    """The bundled MusicBrainz relationships between genre keys: ``subgenre`` (broader,
    narrower), ``influence`` (influencer, influenced), ``fusion`` (part, fusion)."""

    package = resources.files("beatneat").joinpath("assets", "genre_hierarchy")
    relations = json.loads(package.joinpath("musicbrainz_relations.json").read_bytes())
    names = bundled_genre_taxonomy().hierarchy._names
    found: dict[str, tuple[tuple[str, str], ...]] = {}
    for kind in ("subgenre", "influence", "fusion"):
        pairs = {
            (_clean_key(names[source]), _clean_key(names[target]))
            for source, target in relations["relations"][kind]
            if source in names and target in names
        }
        found[kind] = tuple(sorted(pairs))
    return found


__all__ = [
    "SCALE",
    "GenreFamilyMap",
    "GenrePlace",
    "TrackGenres",
    "bundled_family_map",
    "bundled_relations",
    "main_key",
    "stored_values",
]


# ---- the SQL functions (db/engine registers them on every connection) ---------------------------
@lru_cache(maxsize=256)
def _junk_names(junk_json: str | None) -> tuple[str, ...]:
    if not junk_json:
        return ()
    try:
        names = json.loads(junk_json)
    except ValueError:
        return ()
    return tuple(str(name) for name in names) if isinstance(names, list) else ()


def _other_rule(value: object) -> OtherRule:
    return "always" if value == "always" else "when_alone"


def _counting(value: object) -> Counting:
    return "split" if value == "split" else "full"


def sql_genre_keys(
    genres: str | None, genre: str | None, junk_json: str | None, other: str | None
) -> str:
    """``mp3_cleaner_genre_keys``: a track's keys text (``TrackGenres.keys_text``)."""

    return (
        bundled_family_map()
        .track_genres(genres, genre, _junk_names(junk_json), _other_rule(other))
        .keys_text
    )


def sql_family_weights(
    genres: str | None,
    genre: str | None,
    junk_json: str | None,
    other: str | None,
    counting: str | None,
) -> str:
    """``mp3_cleaner_genre_family_weights``: a JSON object of the track's families (no genre
    left out) and their integer weights, for the decade flows' main family."""

    found = bundled_family_map().track_genres(
        genres, genre, _junk_names(junk_json), _other_rule(other), _counting(counting)
    )
    return _weights_json(found.families)


def sql_genre_weights(
    genres: str | None,
    genre: str | None,
    junk_json: str | None,
    other: str | None,
    counting: str | None,
    level: str | None,
) -> str:
    """``mp3_cleaner_genre_weights``: a JSON object of the track's families (``level``
    ``family``) or genres (``genre``) and their integer weights, a track without a genre as
    ``{"none": 0}``: what an album's or artist's main family or genre is counted from."""

    found = bundled_family_map().track_genres(
        genres, genre, _junk_names(junk_json), _other_rule(other), _counting(counting)
    )
    if not found.places:
        return _NONE_WEIGHTS
    return _weights_json(found.genres if level == "genre" else found.families)


_NONE_WEIGHTS: Final = json.dumps({NO_GENRE_FAMILY: 0}, separators=(",", ":"))


@lru_cache(maxsize=256)
def _key_set(keys_json: str | None) -> frozenset[str]:
    if not keys_json:
        return frozenset()
    try:
        keys = json.loads(keys_json)
    except ValueError:
        return frozenset()
    return frozenset(str(key) for key in keys) if isinstance(keys, list) else frozenset()


def rest_keys(found: TrackGenres, level: str, family: str | None) -> tuple[str, ...]:
    """The keys a track counts under in a series of ``level`` (one ``family``'s genres when
    set): its families, or its genres (No genre for a track without one, in a series of every
    genre). ``figures`` counts a series with the same keys."""

    if level == "family":
        return found.family_ids
    if not found.places:
        return (NO_GENRE_FAMILY,) if not family else ()
    if not family:
        return tuple(key for key, _weight in found.genres)
    return tuple(
        weight[0]
        for weight, place in zip(found.genres, found.places, strict=True)
        if place.family == family
    )


def sql_genre_rest(
    genres: str | None,
    genre: str | None,
    junk_json: str | None,
    other: str | None,
    level: str | None,
    family: str | None,
    keys_json: str | None,
) -> int:
    """``mp3_cleaner_genre_rest``: 1 when the track counts under a family (``level``
    ``family``) or genre (of ``family`` when set) that is not one of ``keys_json`` (a JSON
    list of the named keys): the tracks of a series' folded "Other"."""

    found = bundled_family_map().track_genres(
        genres, genre, _junk_names(junk_json), _other_rule(other)
    )
    named = _key_set(keys_json)
    return int(any(key not in named for key in rest_keys(found, level or "genre", family or None)))


def sql_genre_family(key: str | None) -> str | None:
    """``mp3_cleaner_genre_family``: the family a genre key belongs to (``GenrePlace.family``)."""

    if not key or key == NO_GENRE_FAMILY:
        return None
    return bundled_family_map().place(key).family


def main_key(weights: Mapping[str, int], order: Mapping[str, int] | None) -> str:
    """The main family (``order``: the family order breaks ties) or genre (ties to the name)
    of summed weights; ``none`` only when nothing else has weight."""

    real = {key: weight for key, weight in weights.items() if key != NO_GENRE_FAMILY}
    if not real:
        return NO_GENRE_FAMILY
    if order is None:
        return min(real, key=lambda key: (-real[key], key))
    return min(real, key=lambda key: (-real[key], order.get(key, 999), key))


@lru_cache(maxsize=4_096)
def _weights_json(families: tuple[tuple[str, int], ...]) -> str:
    return json.dumps(
        {family: weight for family, weight in families if family != NO_GENRE_FAMILY},
        separators=(",", ":"),
    )


_NOT_WORD: Final = re.compile(r"[\W_]+")
_LEADING_THE: Final = re.compile(r"^the\s+")


@lru_cache(maxsize=131_072)
def artist_match_key(name: str | None, matching: str | None = "variants") -> str | None:
    """``mp3_cleaner_artist_key``: the key an artist name is matched by. ``exact``: the name
    trimmed, spaces collapsed, case-folded; ``variants`` also drops a leading "The", reads "&"
    as "and" and drops punctuation and spaces ("AC/DC" and "ACDC", "The Beatles" and "Beatles",
    "Guns N' Roses" and "Guns N Roses" match). None for a name without letters or digits."""

    compact = compact_genre(name)
    if compact is None:
        return None
    key = compact.casefold()
    if matching == "exact":
        return key
    loose = _LEADING_THE.sub("", key.replace("&", " and "))
    loose = _NOT_WORD.sub("", loose)
    return loose or _NOT_WORD.sub("", key) or key


def owner_name(album_artist: str | None, artist: str | None) -> str | None:
    """An album's owner as the album key reads it: the album artist, else the artist."""

    return (album_artist or "").strip() or (artist or "").strip() or None


def sql_owner_key(album_artist: str | None, artist: str | None) -> str | None:
    """``mp3_cleaner_owner_key``: the exact key of an album's owner (album artist, else artist)."""

    return artist_match_key(owner_name(album_artist, artist), "exact")
