"""How Plex, Navidrome, Jellyfin and Kodi put songs into albums, and which differences split one.

The rules are measured, not read from manuals: 195 made-up albums were scanned by real servers
(Plex 1.43.6, Navidrome 0.65.0, Jellyfin 12.4.0, Kodi 22.0 RC2, with their usual settings, Plex also
with "Prefer local metadata"). ``tests/fixtures/player_albums.json`` keeps each album and what each
server made of it; ``test_player_albums`` holds these rules against every one of them. Nothing here
starts or asks a server.

A difference is a reason only if a rule splits the songs for it. So each reason is found by trying:
all songs are made alike but for some differences, and the smallest sets that still split are the
reasons. What would join the songs is found in the same way (``splits``).
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Hashable, Iterable, Sequence
from dataclasses import dataclass, replace
from functools import cache
from itertools import combinations

from beatneat.domain.plex_album_duplicates import album_title_identity

_VARIOUS = "various artists"
_DISC_FOLDER = re.compile(r"/(?:cd|disc|disk|vol\.?|part)\s*\d+[^/]*$")


@dataclass(frozen=True, slots=True)
class AlbumSong:
    """What the players look at. ``folder`` has "/" between its parts."""

    key: int
    folder: str
    album: str
    owners: tuple[str, ...] = ()
    singers: tuple[str, ...] = ()
    number: int | None = None
    disc: int | None = None
    release_id: str = ""
    version: str = ""
    compilation: bool = False
    title: str = ""
    file: str = ""


type Songs = Sequence[AlbumSong]
# One value per song. Songs with the same value are one album.
type Albums = tuple[int, ...]


def _albums(keys: Iterable[Hashable]) -> Albums:
    seen: dict[Hashable, int] = {}
    return tuple(seen.setdefault(key, len(seen)) for key in keys)


def _folded(names: Iterable[str]) -> tuple[str, ...]:
    return tuple(name.casefold() for name in names)


def navidrome(songs: Songs) -> Albums:
    """The release ID, else the album artist, the title and the edition tag. Never the folder."""

    def key(song: AlbumSong) -> Hashable:
        if song.release_id:
            return song.release_id
        owners = song.owners or ((_VARIOUS,) if song.compilation else song.singers[:1])
        return _folded(owners), song.album.casefold(), song.version

    return _albums(map(key, songs))


def jellyfin(songs: Songs) -> Albums:
    """Only the folder. Folders named "CD 1" or "Disc 2" belong to the one above."""

    return _albums(_DISC_FOLDER.sub("", song.folder.casefold()) for song in songs)


def disc_folder(folder: str) -> bool:
    """Whether a player sees one disc of an album in this folder."""

    return _DISC_FOLDER.search(folder.casefold()) is not None


def _credit(song: AlbumSong) -> tuple[str, ...]:
    names = tuple(name.strip() for text in song.owners or song.singers for name in text.split(";"))
    return names or ("",)


def kodi(songs: Songs) -> Albums:
    """The release ID, else each folder's songs by title and first artist. Two folders with the
    same title and artists are one album."""

    keys: list[Hashable] = [song.release_id or None for song in songs]
    folders: dict[tuple[str, str], list[int]] = {}
    for place, song in enumerate(songs):
        if not song.release_id:
            folders.setdefault((song.folder, song.album.strip()), []).append(place)
    for (_folder, title), places in folders.items():
        groups: dict[str, list[int]] = {}
        for place in places:
            groups.setdefault(_credit(songs[place])[0], []).append(place)
        numbers = [songs[place].number for place in places]
        if (
            len(groups) > 1
            and not any(songs[place].owners for place in places)
            and (
                all(songs[place].compilation for place in places)
                or len(set(numbers)) == len(numbers)
            )
        ):
            groups = {_VARIOUS: places}
        for first, some in groups.items():
            credit: tuple[str, ...] = (first,)
            if first != _VARIOUS:
                credit = _credit(songs[some[0]])
                for place in some[1:]:
                    other, same = _credit(songs[place]), 0
                    while same < min(len(credit), len(other)) and credit[same] == other[same]:
                        same += 1
                    credit = credit[:same]
            for place in some:
                keys[place] = (title.casefold(), _folded(credit))
    return _albums(keys)


def _plex_name(text: str) -> str:
    return " ".join(text.split()).casefold().removeprefix("the ")


def _plex_artist(songs: Songs) -> str:
    """The album artist that every song names, else the singer that every song names, else Various
    Artists."""

    owners = {_plex_name(song.owners[0]) if song.owners else None for song in songs}
    if len(owners) == 1 and (owner := next(iter(owners))) is not None:
        return owner
    singers = {_plex_name("; ".join(song.singers)) for song in songs}
    return singers.pop() if len(singers) == 1 else _VARIOUS


def _plex_albums(songs: Songs, parts: Iterable[tuple[str, list[int]]], *, blank: bool) -> Albums:
    """Put the parts of all folders together. Plex takes the folders from the last name to the
    first. A part joins an album with its artist and title, unless the number of the part's first
    song is already there. ``blank``: a missing number counts as a number."""

    keys: list[Hashable] = [None] * len(songs)
    albums: dict[Hashable, list[set[tuple[int, int | None]]]] = {}
    for title, places in sorted(parts, key=lambda part: songs[part[1][0]].folder, reverse=True):
        key = _plex_artist([songs[place] for place in places]), title
        numbers = [(songs[place].disc or 1, songs[place].number) for place in places]
        first = next(
            (
                number
                for place, number in zip(places, numbers, strict=True)
                if " ".join(songs[place].album.split()).casefold() == title.casefold()
            ),
            numbers[0],
        )
        known = albums.setdefault(key, [])
        free = (
            which
            for which, taken in enumerate(known)
            if first not in taken or (first[1] is None and not blank)
        )
        which = next(free, len(known))
        if which == len(known):
            known.append(set())
        known[which].update(numbers)
        for place in places:
            keys[place] = key, which
    return _albums(keys)


def _by_file(songs: Songs) -> list[int]:
    return sorted(range(len(songs)), key=lambda place: songs[place].file.casefold())


def plex_local(songs: Songs) -> Albums:
    """With "Prefer local metadata", the songs of a folder are parted by the exact album title and
    album artist first."""

    parts: dict[tuple[str, str, str], list[int]] = {}
    for place in _by_file(songs):
        song = songs[place]
        owner = song.owners[0] if song.owners else "; ".join(song.singers)
        parts.setdefault((song.folder, song.album.strip(), owner.strip()), []).append(place)
    return _plex_albums(songs, ((key[1], places) for key, places in parts.items()), blank=True)


def plex(songs: Songs) -> Albums:
    """As Plex is set up, the songs of a folder are always one album, with the title that most of
    them name."""

    folders: dict[str, list[int]] = {}
    for place in _by_file(songs):
        folders.setdefault(songs[place].folder, []).append(place)
    parts = []
    for places in folders.values():
        titles = Counter(" ".join(songs[place].album.split()).casefold() for place in places)
        parts.append((titles.most_common(1)[0][0], places))
    return _plex_albums(songs, parts, blank=False)


# The players in the order of the page. The second Plex is the one with "Prefer local metadata".
PLEX_LOCAL = "Plex, Prefer local metadata"
PLAYERS: dict[str, Callable[[Songs], Albums]] = {
    "Plex": plex,
    PLEX_LOCAL: plex_local,
    "Navidrome": navidrome,
    "Jellyfin": jellyfin,
    "Kodi": kodi,
}


# ---- which differences split an album ------------------------------------------------------------


# In the order in which a sentence names them.
FACTS = (
    "folder",
    "album",
    "album_artist",
    "artist",
    "release_id",
    "version",
    "compilation",
    "number",
)
_FIELD = {"album_artist": "owners", "artist": "singers"}


def value_of(song: AlbumSong, fact: str) -> Hashable:
    if fact == "number":
        return (song.disc or 1, song.number)
    return getattr(song, _FIELD.get(fact, fact))  # type: ignore[no-any-return]


def differences(songs: Songs) -> tuple[str, ...]:
    """The facts in which these songs differ. Numbers differ in every album, so only a number that
    is there twice counts."""

    def differs(fact: str) -> bool:
        if fact == "number":
            numbers = [value_of(song, fact) for song in songs]
            return len(set(numbers)) < len(numbers)
        return len({value_of(song, fact) for song in songs}) > 1

    return tuple(fact for fact in FACTS if differs(fact))


def usual_value(songs: Songs, fact: str) -> Hashable:
    """What most of the songs say that say something."""

    counted = Counter(value for song in songs if (value := value_of(song, fact)))
    return counted.most_common(1)[0][0] if counted else value_of(songs[0], fact)


def alike(songs: Songs, facts: Iterable[str]) -> tuple[AlbumSong, ...]:
    """The same songs without their differences in ``facts``."""

    made = tuple(songs)
    for fact in facts:
        if fact == "number":
            made = tuple(replace(song, number=n, disc=None) for n, song in enumerate(made, 1))
        else:
            field, value = _FIELD.get(fact, fact), usual_value(songs, fact)
            if fact == "album_artist" and not value:
                # Nobody names an album artist: one for all of them is what joins the songs.
                value = usual_value(songs, "artist")
            made = tuple(replace(song, **{field: value}) for song in made)  # type: ignore[arg-type]
    return made


def _cures(songs: Songs, facts: Sequence[str]) -> tuple[str, ...]:
    """What a person can make the same. A song keeps its singer: an album artist does the work."""

    some = set(facts) - {"artist"}
    if "artist" in facts or not all(song.owners for song in songs):
        some.add("album_artist")
    return tuple(fact for fact in FACTS if fact in some)


def _names(songs: Songs) -> set[str]:
    words = {
        word
        for song in songs
        for name in (*song.owners, *song.singers)
        for word in re.findall(r"\w+", unicodedata.normalize("NFC", name.casefold()))
    }
    return words - {"the", "and", "a", "of", "feat", "ft", "with"}


def why_apart(songs: Songs, beside: Songs) -> str:
    """Why these songs may well be an album of their own, or "".

    ``other``: another album with the same title. ``edition`` and ``disc``: another edition or disc
    of it. ``copies``: the same songs once more.
    """

    here, there = {song.folder for song in songs}, {song.folder for song in beside}
    mine, others = _names(songs), _names(beside)
    if (
        mine
        and others
        and not mine & others
        and not any(
            _plex_name(name) in {_VARIOUS, "va"}
            for song in (*songs, *beside)
            for name in song.owners
        )
    ):
        return "other"
    mine_titles = [album_title_identity(song.album) for song in songs]
    other_titles = [album_title_identity(song.album) for song in beside]

    def both(fact: str) -> bool:
        one = {value for song in songs if (value := value_of(song, fact))}
        two = {value for song in beside if (value := value_of(song, fact))}
        return bool(one and two and not one & two)

    if (
        not {title.editions for title in mine_titles} & {title.editions for title in other_titles}
        or both("version")
        or (both("release_id") and not here & there)
    ):
        return "edition"
    if any(title.disc_suffix for title in (*mine_titles, *other_titles)):
        return "disc"

    def known(some: Songs) -> set[Hashable]:
        return {
            (value_of(song, "number"), song.title.casefold())
            for song in some
            if song.number and song.title
        }

    if not here & there and 2 * len(known(songs) & known(beside)) > len(songs):
        return "copies"
    return ""


@dataclass(frozen=True, slots=True)
class Apart:
    """Songs that a player does not show in the album with the most songs."""

    songs: tuple[int, ...]
    # The differences that make it so.
    reasons: tuple[str, ...]
    # Each set is enough: made the same, the player shows one album.
    cures: tuple[tuple[str, ...], ...]
    # ``why_apart``.
    leave: str = ""


@dataclass(frozen=True, slots=True)
class Split:
    """The players that show these songs in the same way as more than one album."""

    players: tuple[str, ...]
    albums: int
    main: tuple[int, ...]
    apart: tuple[Apart, ...]


def _smallest(facts: Sequence[str], fits: Callable[[frozenset[str]], bool]) -> list[frozenset[str]]:
    found: list[frozenset[str]] = []
    for size in range(1, len(facts) + 1):
        for some in combinations(facts, size):
            one = frozenset(some)
            if not any(known <= one for known in found) and fits(one):
                found.append(one)
    return found


def _ordered(facts: Iterable[str]) -> tuple[str, ...]:
    some = set(facts)
    return tuple(fact for fact in FACTS if fact in some)


def _split(
    rule: Callable[[Songs], Albums],
    songs: Songs,
    facts: Sequence[str],
    made: Callable[[frozenset[str]], Songs],
    why: Callable[[tuple[int, ...], tuple[int, ...]], str],
) -> Split | None:
    now = rule(songs)
    if len(set(now)) < 2:
        return None

    @cache
    def shown(gone: frozenset[str]) -> Albums:
        return rule(made(gone))

    every = frozenset(facts)
    cures = _cures(songs, facts)
    sizes = Counter(now)
    # The first of the biggest: the order of the songs decides between two of the same size.
    largest = max(sizes, key=lambda album: (sizes[album], -album))
    main = tuple(place for place, album in enumerate(now) if album == largest)
    apart: dict[tuple[tuple[str, ...], tuple[tuple[str, ...], ...], str], list[int]] = {}
    for album in sorted(set(sizes) - {largest}):
        mine = tuple(place for place, one in enumerate(now) if one == album)
        # Making all releases alike would lend an unrelated album's ID to both
        # sides and override their actual artist/title grouping in Kodi and Navidrome.
        relevant, available = facts, cures
        if "release_id" in every and not any(songs[i].release_id for i in (*mine, *main)):
            relevant = tuple(fact for fact in facts if fact != "release_id")
            available = tuple(fact for fact in cures if fact != "release_id")

        def split(
            kept: frozenset[str],
            mine: tuple[int, ...] = mine,
            compared: frozenset[str] = frozenset(relevant),
        ) -> bool:
            albums = shown(compared - kept)
            return not {albums[place] for place in mine} & {albums[place] for place in main}

        def joined(same: frozenset[str], mine: tuple[int, ...] = mine) -> bool:
            albums = shown(same)
            return len({albums[place] for place in (*mine, *main)}) == 1

        reasons = _ordered(fact for some in _smallest(relevant, split) for fact in some)
        enough = tuple(_ordered(some) for some in _smallest(available, joined))
        apart.setdefault((reasons, enough, why(mine, main)), []).extend(mine)
    keys = [song.key for song in songs]
    return Split(
        (),
        len(sizes),
        tuple(keys[place] for place in main),
        tuple(
            Apart(tuple(keys[place] for place in sorted(places)), reasons, enough, leave)
            for (reasons, enough, leave), places in apart.items()
        ),
    )


def splits(songs: Songs) -> tuple[Split, ...]:
    """Every way in which a player shows these songs as more than one album, and why."""

    if len(songs) < 2:
        return ()
    facts = differences(songs)

    @cache
    def made(gone: frozenset[str]) -> Songs:
        return alike(songs, _ordered(gone))

    @cache
    def why(mine: tuple[int, ...], main: tuple[int, ...]) -> str:
        return why_apart([songs[place] for place in mine], [songs[place] for place in main])

    found: dict[Split, list[str]] = {}
    for player, rule in PLAYERS.items():
        if (split := _split(rule, songs, facts, made, why)) is not None:
            found.setdefault(split, []).append(player)
    return tuple(replace(split, players=tuple(players)) for split, players in found.items())


__all__ = [
    "FACTS",
    "PLAYERS",
    "PLEX_LOCAL",
    "AlbumSong",
    "Albums",
    "Apart",
    "Split",
    "alike",
    "differences",
    "disc_folder",
    "splits",
    "usual_value",
    "value_of",
    "why_apart",
]
