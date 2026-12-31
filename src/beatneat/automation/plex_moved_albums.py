"""Albums that a confirmed Sync to Plex takes apart, put together again (0.9.10).

Plex makes a new album for every song whose album artist or album title changes, so one confirmed
change can leave an album in as many pieces as it has songs. A merge has no Undo in Plex. BeatNeat
therefore touches only what it can prove to be its own work, by keys and never by time:

1. Before the first request it writes down every album of the library, and for each song that it
   will move the album that holds the song (``read_before``).
2. A piece is an album that was not there before. It holds only songs that this sync moved, all of
   them from the same album.
3. An album that was there before is never taken apart. It takes pieces in only if the confirmed
   row of each of their songs named it ("joins the album Buddha already in Plex"): the same key,
   the same songs as in the comparison, and no other album of that name beside it.

``PlexAlbumSplitRepair.put_together`` proves all of this again right before its request. What
can't be proved stays as it is.

What the result says of it is counted once, after the last request, and from Plex's answer and not
from what BeatNeat did (``MovedAlbums.count``): for each album before the sync, the albums that
hold its moved songs now. More than one is a split album, whoever was allowed to join what.

A run that goes on after a stop only knows the songs that were left. So the page, which knows what
was confirmed, counts the album once more with all of its songs (``over_a_stop``).
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from typing import Any, Final, NamedTuple

from beatneat.application.plex_album_joins import (
    album_in_plex,
    album_joins,
    expected_tags,
    folded,
    full_date,
    places_of,
    release_of,
    untitled_in_plex,
)
from beatneat.application.plex_integration import (
    PlexAlbum,
    PlexClient,
    PlexIntegrationError,
    PlexTrack,
)
from beatneat.automation.plex_album_split_repair import PlexAlbumSplitRepair
from beatneat.domain.plex_album_duplicates import unify_punctuation

_MOVE: Final = frozenset({"album", "album_artist"})
# So many songs are asked for at a time: the caller can say how far it is. A stopped sync asks no
# longer than this.
_READ: Final = 512
_STOPPED_SECONDS: Final = 15.0


class AlbumStart(NamedTuple):
    """The first listing of a file. Evidence for the result only, never for a merge."""

    key: str
    home: str
    titled: bool


class Attempt(NamedTuple):
    first: dict[str, AlbumStart]
    dispatched: set[str]
    earlier: tuple[ConfirmedSong, ...]
    compared: Mapping[str, Mapping[str, Any]]


current_attempt: ContextVar[Attempt | None] = ContextVar("plex_attempt", default=None)


@contextmanager
def remember_listings(
    first: dict[str, AlbumStart],
    earlier: Iterable[ConfirmedSong],
    compared: Mapping[str, Mapping[str, Any]],
) -> Iterator[set[str]]:
    """Keep local scan discoveries even when the call raises instead of returning a result."""
    attempt = Attempt(first, set(), tuple(earlier), compared)
    token = current_attempt.set(attempt)
    try:
        yield attempt.dispatched
    finally:
        current_attempt.reset(token)


def remember(first: dict[str, AlbumStart], items: Iterable[Mapping[str, Any]]) -> None:
    for item in items:
        path, key = str(item.get("source_path") or ""), str(item.get("rating_key") or "")
        if path and key and path not in first:
            first[path] = AlbumStart(key, album_in_plex(item), not untitled_in_plex(item))
            if (attempt := current_attempt.get()) is not None:
                attempt.first.setdefault(path, first[path])


class Origin(NamedTuple):
    """An album before the sync, and the name that its songs get with it."""

    home: str
    artist: str
    album: str
    # A song that Plex had no album title for: such songs are not one album, whatever holds them.
    alone: str = ""


class Group(NamedTuple):
    """The songs of one origin that may be merged with each other."""

    origin: Origin
    joins: str = ""  # the album that their rows named ("": none)
    # Songs that no merge may take: their own rows did not name the album that a newer comparison
    # finds, or Plex listed them only after the comparison.
    left: bool = False


@dataclass(frozen=True, slots=True)
class MovingSong:
    key: str
    path: str
    group: Group
    release: Mapping[str, str]
    places: frozenset[str]
    # Whether Plex still showed it in that album right before the first request.
    at_home: bool = True

    @property
    def expects(self) -> bool:
        """Whether an album of its name was there for it: then it should not end up alone."""

        return bool(self.group.joins) or self.group.left


def _moves(item: Mapping[str, Any]) -> bool:
    differences = item.get("differences")
    return (
        item.get("status") == "different"
        and isinstance(differences, Mapping)
        and not _MOVE.isdisjoint(differences)
    )


def joined_albums(result: Mapping[str, Any]) -> list[dict[str, str]]:
    """The album already in Plex that each song of a comparison joins, as the page's rows say it:
    ``[{"path", "album", "album_rating_key"}]``."""

    scope = result.get("preview")
    if (
        not isinstance(scope, Mapping)
        or scope.get("merge_album_splits") is False
        or scope.get("refresh_metadata") is False
    ):
        return []
    items = [item for item in scope.get("comparisons") or () if isinstance(item, Mapping)]
    # An album artist that only Plex artist items can change moves nothing yet.
    waiting = {path for one in result.get("plex_artist_changes") or () for path in one["paths"]}
    moving = {
        index: release_of(item)
        for index, item in enumerate(items)
        if _moves(item) and item.get("source_path") not in waiting
    }
    return [
        {
            "path": str(items[index].get("source_path")),
            "album": str(expected_tags(items[joined.songs[0]]).get("album")),
            "album_rating_key": joined.album,
        }
        for index, joined in album_joins(items, moving).items()
        if joined.album
    ]


def album_locations(
    first: Mapping[str, AlbumStart], ends: Mapping[str, tuple[str, str]]
) -> list[dict[str, Any]]:
    """Send the actual last answer across the service boundary, including missing keys."""
    return [
        {
            "path": path,
            "rating_key": start.key,
            "before": start.home,
            "titled": start.titled,
            "after": ends.get(start.key, ("", ""))[0],
            "artist": ends.get(start.key, ("", ""))[1],
        }
        for path, start in first.items()
    ]


def read_ends(
    read: Callable[[Sequence[str]], Iterable[PlexTrack]], keys: Sequence[str], *, stopped: bool
) -> dict[str, tuple[str, str]]:
    """The final parents returned for the requested keys. Treat conflicting answers as unknown."""
    ends: dict[str, tuple[str, str]] = {}
    until = time.monotonic() + _STOPPED_SECONDS
    for start in range(0, len(keys), _READ):
        if stopped and time.monotonic() > until:
            break
        batch = keys[start : start + _READ]
        try:
            tracks = tuple(read(batch))
        except (PlexIntegrationError, ValueError, TypeError, AttributeError, OSError):
            break
        requested = set(batch)
        for track in tracks:
            key = track.rating_key
            if key in requested:
                end = ((track.parent_rating_key or "").strip(), track.artist_rating_key or "")
                if ends.setdefault(key, end) != end:
                    ends[key] = ("", "")
    return ends


@dataclass(slots=True)
class MovedAlbums:
    """What one sync wrote down before its first request, and what became of it."""

    songs: dict[str, MovingSong]
    # Every album before the first request. None: Plex did not say, so nothing can be proved.
    before: Mapping[str, PlexAlbum] | None
    # {an album that rows named: its songs in the comparison, without the ones that leave it}
    members: Mapping[str, frozenset[str]]
    # Includes tracks already sent by a previous attempt. Never feeds put_together.
    first: dict[str, AlbumStart] = field(default_factory=dict)
    origins: dict[Origin, list[MovingSong]] = field(init=False)
    # The origins that Plex had in pieces before BeatNeat merged anything.
    split: set[Origin] = field(default_factory=set)
    # Where each song is after the last request, as Plex says it: ``{song: (album, artist)}``.
    ends: dict[str, tuple[str, str]] = field(default_factory=dict)
    checked: bool = False
    # The origins whose songs are in one album while Plex has another one that they belong to.
    beside: set[Origin] = field(default_factory=set)
    # The origins whose album Plex renamed: the songs have their new values and never left it.
    renamed: set[Origin] = field(default_factory=set)
    # The origins whose albums a new comparison can't offer to merge: it only merges songs of one
    # date, and theirs differ or are missing.
    dated: set[Origin] = field(default_factory=set)

    def __post_init__(self) -> None:
        if (attempt := current_attempt.get()) is not None:
            # Even a song left out of the new comparison needs a final read.
            self.first = dict(attempt.first)
        self.origins = {}
        for song in self.songs.values():
            self.origins.setdefault(song.group.origin, []).append(song)

    def listed_since(self, items: Iterable[Mapping[str, Any]], homes: Mapping[str, str]) -> None:
        """Songs that Plex listed only after the comparison. They get their values like every
        other song, but no row said where they go: they join nothing, and count."""

        for item in items:
            remember(self.first, (item,))
            if _moves(item) and str(item["rating_key"]) not in self.songs:
                song = _moving_song(item, homes, joins="", left=True)
                if song is not None:
                    self.songs[song.key] = replace(song, at_home=False)
                    self.origins.setdefault(song.group.origin, []).append(self.songs[song.key])

    def count(
        self,
        read: Callable[[Sequence[str]], Iterable[PlexTrack]],
        items: Iterable[Mapping[str, Any]],
        *,
        asked: Collection[str],
        stopped: bool = False,
    ) -> None:
        """Ask Plex once, after the last request, where the songs of each album are now.

        ``items`` is the newest comparison: what else Plex has of these albums. A ``stopped`` sync
        doesn't ask for longer than a few seconds. Of a song without an answer nobody knows it,
        and ``report`` does not call its album whole."""

        keys = list(dict.fromkeys([*(start.key for start in self.first.values()), *self.songs]))
        self.judge(read_ends(read, keys, stopped=stopped), items, asked=asked)

    def _touched(self, asked: Collection[str]) -> dict[Origin, list[MovingSong]]:
        return {
            origin: songs
            for origin, songs in self.origins.items()
            if any(song.key in asked for song in songs)
        }

    def judge(
        self,
        ends: Mapping[str, tuple[str, str]],
        items: Iterable[Mapping[str, Any]],
        *,
        asked: Collection[str],
    ) -> None:
        """Compare where the songs are (``{song: (album, artist)}``) with where they belong."""

        self.ends, self.checked = dict(ends), True
        self.beside, self.dated, self.renamed = set(), set(), set()
        touched = self._touched(asked)
        names = {(origin.artist, origin.album) for origin in touched}
        # {the name: {(album, artist): what its songs have}}
        there: dict[tuple[str, str], dict[tuple[str, str], _Held]] = {}
        # The songs that Plex shows with their new values.
        arrived: set[str] = set()
        for item in items:
            if (name := release_of(item)) in names:
                if not _moves(item):
                    arrived.add(str(item.get("rating_key")))
                key = str(item.get("rating_key"))
                if key in self.songs and key not in self.ends:
                    continue
                place = self.ends.get(key) or (
                    album_in_plex(item),
                    str(item.get("artist_rating_key") or ""),
                )
                held = there.setdefault(name, {}).setdefault(place, _Held(set(), set()))
                held.places.update(places_of(item))
                held.dates.add(full_date(expected_tags(item).get("date")))
        for origin, songs in touched.items():
            albums = there.get((origin.artist, origin.album), {})
            places = {self.ends.get(song.key, ("", "")) for song in songs}
            if any(not album for album, _ in places):
                continue  # nobody knows it
            dates = [albums[end].dates if end in albums else set[str]() for end in places]
            at_home = [song for song in songs if self.ends[song.key][0] == origin.home]
            if waiting := [song for song in at_home if song.key not in arrived]:
                # A new comparison finds their change again. Its rows can name the album that the
                # others are in, if it is the only one of the name.
                near = [held for (album, _), held in albums.items() if album != origin.home]
                if len(places) == 1:
                    continue
                offered = (
                    all(not song.places.isdisjoint(near[0].places) for song in waiting)
                    if len(near) == 1
                    else _one_date(dates)
                )
            elif len(places) == 1:
                [(end, artist)] = places
                if at_home:
                    self.renamed.add(origin)
                own = frozenset[str]().union(*(song.places for song in songs))
                near = [
                    held
                    for (album, owner), held in albums.items()
                    if album not in {"", end, origin.home}
                    and owner == artist
                    and not own.isdisjoint(held.places)
                ]
                if not near:
                    continue
                self.beside.add(origin)
                offered = any(_one_date([*dates, held.dates]) for held in near)
            else:
                offered = _one_date(dates)
            if not offered:
                self.dated.add(origin)

    def report(self, asked: Collection[str]) -> dict[str, Any]:
        """For the result: the albums that Plex split, and the songs that are not in the album
        that they belong to. An album is split as soon as one of its songs has left."""

        splits: list[dict[str, Any]] = []
        apart: list[dict[str, Any]] = []
        unknown: list[str] = []
        for origin, planned in self.origins.items():
            songs = [song for song in planned if song.key in asked]
            if not songs:
                continue
            named = {song.group.joins for song in planned} - {""}
            ends = {self.ends.get(song.key, ("", ""))[0] for song in planned}
            if "" in ends:
                unknown.extend(
                    song.path for song in planned if not self.ends.get(song.key, ("", ""))[0]
                )
                ends.remove("")
                if len(ends) < 2 and (self.checked or len(planned) == 1):
                    continue
            # Before a final read, retain the provisional warning recorded at dispatch.
            pieces, end = len(ends) != 1, next(iter(ends), "")
            if not pieces and end:
                # Still in its album, a song has not moved: its change is reported by itself. An
                # album that Plex renamed is another one than the album that the rows named.
                if end in named or (end == origin.home and origin not in self.renamed):
                    continue
                if not named and origin not in self.beside:
                    if origin not in self.split:
                        continue  # Plex never split it
                elif named or len(planned) == 1:
                    apart += self._apart(songs)
                    continue
                else:
                    pieces = True
            splits.append(
                {
                    "album_rating_key": origin.home,
                    "release": dict(songs[0].release),
                    "source_paths": [song.path for song in songs],
                    "together": not pieces,
                    "needs_one_date": pieces and origin in self.dated,
                }
            )
        return {"album_splits": splits, "songs_apart": apart, "album_unconfirmed": unknown}

    def _apart(self, songs: Iterable[MovingSong]) -> list[dict[str, Any]]:
        return [
            {
                "path": song.path,
                "release": dict(song.release),
                "album_rating_key": song.group.origin.home,
                "needs_one_date": song.group.origin in self.dated,
            }
            for song in songs
        ]

    def put_together(
        self,
        repair: PlexAlbumSplitRepair,
        items: Sequence[dict[str, Any]],
        *,
        asked: Collection[str],
        moved: Collection[str],
        dispatched: Callable[[list[dict[str, Any]], bool], object],
        progress: Callable[[int, int, str], object] = lambda _done, _total, _album: None,
    ) -> list[dict[str, Any]]:
        """Merge the proved pieces, then let them join the albums that their rows named.

        ``asked`` are the songs whose move was requested and ``moved`` those of which Plex
        accepted it. ``items`` is the comparison after the edits; its songs get their new album.
        ``dispatched`` hears of each merge before its request, and again once it is verified.
        ``progress`` hears of each album: how many are done, of how many. Returns the journaled
        outcomes. What the songs' albums are in the end, ``count`` asks Plex."""

        groups: dict[Group, list[MovingSong]] = {}
        for planned in self.origins.values():
            # A song alone has no pieces, and without a named album nothing to join.
            if (len(planned) > 1 or planned[0].group.joins) and any(
                song.key in asked for song in planned
            ):
                for song in planned:
                    groups.setdefault(song.group, []).append(song)
        if not groups:
            return []
        now = repair.where([song.key for songs in groups.values() for song in songs])
        if now is None:
            return []
        by_key = {str(item.get("rating_key")): item for item in items}
        outcomes: list[dict[str, Any]] = []

        def merge(pieces: Mapping[str, frozenset[str]], into: str = "") -> str:
            """The album that holds the pieces' songs now ("": they stay as they are)."""

            songs = [by_key[key] for keys in pieces.values() for key in keys if key in by_key]
            home, done = repair.put_together(
                pieces,
                before=self.before,
                into=(into, self.members[into].union(arrived.get(into, ()))) if into else None,
                on_dispatch=lambda: dispatched(songs, False),
            )
            outcomes.extend(done)
            if home:
                dispatched(songs, True)
                for item in songs:
                    item["artwork_rating_key"] = home
            return home

        held: dict[Origin, set[str]] = {}
        for group, songs in groups.items():
            held.setdefault(group.origin, set()).update(
                now.get(song.key, ("", ""))[0] for song in songs
            )
        self.split.update(origin for origin, albums in held.items() if len(albums - {""}) > 1)
        joining: dict[str, list[tuple[str, frozenset[str]]]] = {}
        # The songs that Plex itself has put into the album that their rows named.
        arrived: dict[str, set[str]] = {}
        for done, (group, songs) in enumerate(groups.items()):
            progress(done, len(groups), str(songs[0].release.get("album")))
            if group.left:
                continue
            pieces: dict[str, set[str]] = {}
            artists: set[str] = set()
            proved = True
            for song in songs:
                album, artist = now.get(song.key, ("", ""))
                if album and album in {group.origin.home, group.joins}:
                    if album == group.joins and song.key in moved:
                        arrived.setdefault(album, set()).add(song.key)
                    continue  # Plex has put it where it belongs, or did not move it
                proved = proved and bool(album) and song.key in moved and song.at_home
                pieces.setdefault(album, set()).add(song.key)
                artists.add(artist)
            if not proved or not pieces or len(artists) > 1:
                continue
            parts = {album: frozenset(keys) for album, keys in pieces.items()}
            home = merge(parts) if len(parts) > 1 else next(iter(parts))
            if home and group.joins:
                keys = frozenset(key for part in parts.values() for key in part)
                joining.setdefault(group.joins, []).append((home, keys))
        for target, ready in joining.items():
            if self._only_one_named(target):
                merge(dict(ready), target)
        progress(len(groups), len(groups), "")
        return outcomes

    def _only_one_named(self, target: str) -> bool:
        """Whether the named album was there, with no other of its artist and name beside it."""

        albums = self.before or {}
        named = albums.get(target)
        return named is not None and not any(
            album.artist_rating_key == named.artist_rating_key
            and same_title(album.title, named.title)
            for key, album in albums.items()
            if key != target
        )


class _Held(NamedTuple):
    """The songs of one name in one album of Plex: their folders and dates."""

    places: set[str]
    dates: set[str]


def _one_date(albums: Sequence[set[str]]) -> bool:
    """Whether a comparison would list these albums (the dates of each) as one split album."""

    first, *rest = (dates - {""} for dates in albums)
    while rest:
        near = [dates for dates in rest if not first.isdisjoint(dates)]
        if not near:
            return False
        first = first.union(*near)
        rest = [dates for dates in rest if first.isdisjoint(dates)]
    return True


def _moving_song(
    item: Mapping[str, Any], homes: Mapping[str, str], *, joins: str, left: bool
) -> MovingSong | None:
    """A compared song that the sync moves; None: nothing says from where, or where to."""

    key = str(item["rating_key"])
    artist, album = release_of(item)
    if not (home := homes.get(key) or album_in_plex(item)) or not artist or not album:
        return None
    release = {name: str(expected_tags(item)[name]) for name in ("album_artist", "album")}
    origin = Origin(home, artist, album, "" if key in homes else key)
    path = str(item.get("source_path", ""))
    return MovingSong(key, path, Group(origin, joins, left), release, places_of(item))


def same_title(one: str, other: str) -> bool:
    """Whether two albums of Plex have one title. (A song's new album gets plain punctuation.)"""

    return unify_punctuation(one).casefold() == unify_punctuation(other).casefold()


def read_before(
    client: PlexClient,
    library_key: str,
    moving: Iterable[dict[str, Any]],
    *,
    homes: Mapping[str, str],
    joins: Mapping[str, str],
    compared: Iterable[Mapping[str, Any]],
    left: Collection[str] = (),
    is_cancelled: Callable[[], bool] | None = None,
) -> MovedAlbums:
    """Write down what is there before the first request. Only reads.

    ``moving`` are the compared songs that the sync sends an album or album artist for, ``homes``
    names the album of each (``{song: album}``, without the songs that Plex has no album title
    for), and ``joins`` the album that a song's confirmed row named (``{path: album}``). ``left``
    are the files that join none, although this comparison names one."""

    first: dict[str, AlbumStart] = {}
    compared = tuple(compared)
    remember(first, compared)
    songs: dict[str, MovingSong] = {}
    leaving: set[str] = set()
    for item in moving:
        leaving.add(str(item["rating_key"]))
        path = str(item.get("source_path", ""))
        song = _moving_song(item, homes, joins=joins.get(path, ""), left=path in left)
        if song is not None:
            songs[song.key] = song
    sizes = Counter(song.group.origin for song in songs.values())
    # A song that is alone and joins nothing can't come apart: it only counts.
    several = [k for k, song in songs.items() if song.group.joins or sizes[song.group.origin] > 1]
    if not several:
        return MovedAlbums(songs, None, {}, first)
    named = {song.group.joins for song in songs.values()} - {""}
    members: dict[str, set[str]] = {album: set() for album in named}
    for one in compared:
        key = str(one.get("rating_key"))
        if (held := album_in_plex(one)) in named and key not in leaving:
            members[held].add(key)
    before: dict[str, PlexAlbum] | None
    try:
        tracks = client.list_tracks_by_rating_keys(several, is_cancelled=is_cancelled)
        at_home = {track.rating_key: track.parent_rating_key for track in tracks}
        before = {
            album.rating_key: album
            for album in client.list_albums(library_key, is_cancelled=is_cancelled)
        }
        whole = named.union(songs[key].group.origin.home for key in several) <= before.keys()
        if not whole or (is_cancelled is not None and is_cancelled()):
            before = None  # a list with gaps proves nothing
    except (PlexIntegrationError, ValueError, TypeError, AttributeError):
        at_home, before = {}, None
    return MovedAlbums(
        {
            key: replace(song, at_home=at_home.get(key) == song.group.origin.home)
            for key, song in songs.items()
        },
        before,
        {album: frozenset(keys) for album, keys in members.items()},
        first,
    )


class ConfirmedSong(NamedTuple):
    """A song that a confirmed update moves, as the comparison before it showed it."""

    path: str
    key: str
    home: str  # the album of Plex that held it
    titled: bool  # False: Plex had no title for that album, so it was none
    artist: str  # the album artist and the album that the song gets
    album: str
    joins: str = ""  # the album that its row named ("": none)


def over_a_stop(
    told: Mapping[str, Any],
    songs: Iterable[ConfirmedSong],
    items: Iterable[Mapping[str, Any]],
    *,
    asked: Collection[str],
    ends: Mapping[str, tuple[str, str]],
) -> dict[str, Any]:
    """What an update says of its albums when more than one run sent their songs.

    Each run only knows the songs that it sent itself, so none can say whether an album is whole,
    or what it needs. ``told`` is what they said, ``songs`` every song that was confirmed, ``items``
    the comparison for dates and names, and ``ends`` the final read by song key."""

    now = {str(item.get("source_path")): item for item in items}
    moving: dict[str, MovingSong] = {}
    for song in songs:
        artist, album = folded(song.artist), folded(song.album)
        if song.key and song.home and artist and album:
            origin = Origin(song.home, artist, album, "" if song.titled else song.key)
            moving[song.key] = MovingSong(
                song.key,
                song.path,
                Group(origin, song.joins),
                {"album_artist": song.artist, "album": song.album},
                places_of(now.get(song.path, {"source_path": song.path})),
            )
    found = MovedAlbums(moving, None, {})
    keys = {song.key for song in moving.values() if song.path in asked}

    def name(entry: Mapping[str, Any]) -> tuple[str, str, str]:
        release = entry["release"]
        artist, album = folded(release.get("album_artist")), folded(release.get("album"))
        return str(entry["album_rating_key"]), artist, album

    split = {name(entry) for entry in told.get("album_splits") or ()}
    found.split.update(origin for origin in found.origins if origin[:3] in split)
    found.judge(ends, now.values(), asked=keys)
    again = found.report(keys)
    ours = {song.path for song in moving.values()}

    def others(kind: str) -> list[dict[str, Any]]:
        """What the runs said of songs that the comparison did not have in an album of Plex."""

        return [
            dict(entry)
            for entry in told.get(kind) or ()
            if not ours.issuperset(entry.get("source_paths") or [entry.get("path")])
        ]

    for kind in ("album_splits", "songs_apart"):
        again[kind] = [*others(kind), *again[kind]]
    return again


__all__ = [
    "ConfirmedSong",
    "Group",
    "MovedAlbums",
    "MovingSong",
    "Origin",
    "joined_albums",
    "over_a_stop",
    "read_before",
    "same_title",
]
