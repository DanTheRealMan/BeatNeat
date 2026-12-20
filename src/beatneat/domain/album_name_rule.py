"""One album, one folder: which year, genre and first letter an album's names use (0.9.2).

**One album** are the songs the older parts of a pattern file in one folder: with
``{album}< ({year})>`` every song of an album title, whatever its artist is. When the pattern's
folders do not hold the album title, it is the songs with one album artist and album title
(``naming.base_folder_key``, ``album_name_parts``). So the newer parts never split what the
older ones keep together.

The values all songs of the album share are settled here, from what each song says
(:class:`AlbumSong`). In this order (:func:`parts_for_song`):

1. **The folder the song is in**, when the song is in the album already and the pattern gives that
   folder, with the album's new parts or without them: the song stays, also when its year changed
   since. Disc folders stay disc folders.
2. **A folder other songs of the album are in.** The song joins them, in that very folder: the
   one with its own year first, then the one with the most songs. Where the pattern files by song
   artist, the songs of another artist lend their values only, and only when its own artist has none
   there.
3. **What the album got a moment ago** in the same plan.
4. **The folder a song new to the album is in**, when the pattern can give it, or the year and
   genre of the folder it leaves because only its album artist is corrected.
5. **The value the album's songs agree on.** The year is the one BeatNeat researched for the album,
   else the one at least three quarters of its dated songs carry (:func:`majority`). The genre is
   the researched one, else the one the songs with a genre agree on (:func:`agreed`). Missing
   values do not count. If a folder holds several albums, such as two artists' "Greatest Hits", each
   speaks for itself and all must say the same. Without agreement the album gets no value. The
   first letter is the one all its album artists share. (In a file name it is the song's own.)

So writing one song never moves it away from its album, and the order of the songs does not
matter. Only a Rename that moves every song of the album in one transaction gives the album
another folder (:func:`parts_for_whole_album`), and one folder when it was in several. When two
folders that name the album have songs which agree on a year of their own, and these years differ,
the folders stay apart (:func:`songs_by_year`): these are two albums with one name.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace

from beatneat.domain.naming import folder_key, name_key
from beatneat.domain.naming_parts import AlbumParts
from beatneat.domain.release_names import ReleaseNames


@dataclass(frozen=True, slots=True)
class AlbumSong:
    """What one song of an album says about the album's names."""

    # What its present folder says; None when the pattern cannot give that folder.
    folder: AlbumParts | None = None
    year: str | None = None
    genre: str | None = None
    # BeatNeat's research found the value for this album (a file's own tag is only a claim).
    year_researched: bool = False
    genre_researched: bool = False
    disc_number: int | None = None
    # The album artist as Windows compares names, and the letter it is filed under.
    album_artist: str = ""
    # The album title, as Windows compares names: a folder can hold several albums.
    album: str = ""
    first_letter: str | None = None
    # The folder the older parts of the pattern give it: only songs with one can share a folder.
    place: str = ""
    # The folder 0.9.1 gave this very song (``naming.folder_of_0_9_1``), for the song that is named.
    before: str = ""
    # None for patterns without release fields. Unknown values have no vote.
    release: ReleaseNames | None = None


def agreed(values: Iterable[tuple[str | None, bool]]) -> str | None:
    """The one value of ``(value, researched)`` pairs, or None when there is none or several."""

    researched: dict[str, str] = {}
    claimed: dict[str, str] = {}
    for value, from_research in values:
        if value:
            found = researched if from_research else claimed
            found.setdefault(value.casefold(), value)
    deciding = researched or claimed
    return next(iter(deciding.values())) if len(deciding) == 1 else None


def majority(years: Mapping[str, int]) -> str | None:
    """The year at least three quarters of the dated songs carry. One or two must agree."""

    if not years:
        return None
    year = min(years, key=lambda found: (-years[found], found))
    return year if years[year] * 4 >= sum(years.values()) * 3 else None


def _release_vote(
    values: Iterable[tuple[AlbumSong, str, int]], total: int
) -> tuple[str | None, bool]:
    """The same three-quarter vote as year. An empty string is a known plain edition."""
    counts: dict[tuple[str, str], Counter[str]] = {}
    names: dict[str, Counter[str]] = {}
    for song, value, count in values:
        key = name_key(value)
        counts.setdefault((song.album_artist, song.album), Counter())[key] += count
        names.setdefault(key, Counter())[value] += count
    different = sum(4 * votes.total() >= total for votes in names.values()) >= 2
    answers = {majority(album) for album in counts.values()}
    winner = answers.pop() if len(answers) == 1 else None
    if winner is None:
        return None, different
    choices = names[winner]
    return min(choices, key=lambda name: (-choices[name], name)), different


def release_parts(songs: Counter[AlbumSong]) -> tuple[str | None, str | None, str]:
    """Only approved releases vote. A small minority on a compilation needs no warning."""
    known = [(s, r, n) for s, n in songs.items() if (r := s.release) and r.release_id]
    if not known:
        return None, None, ""
    total = songs.total()
    edition, several = _release_vote(((s, r.edition or "", n) for s, r, n in known), total)
    kind, types = _release_vote(
        ((s, r.release_type, n) for s, r, n in known if r.release_type), total
    )
    long = any(r.too_long for _, r, _ in known)
    note = "disputed" if several or types else "too_long" if long else ""
    return edition, kind, note


def settled_parts(songs: Iterable[AlbumSong], evidence: Iterable[AlbumSong] = ()) -> AlbumParts:
    """The values the songs of an album agree on. ``evidence``: further songs that speak for its
    year and genre."""

    known = Counter(songs)
    all_songs = known + Counter(evidence)
    albums = _albums(all_songs)
    years = [found for album in albums if (found := _year_of(album)) is not None]
    genres = {
        genre.casefold() if genre else genre: genre
        for album in albums
        if any(song.genre for song in album)
        for genre in (agreed((song.genre, song.genre_researched) for song in album),)
    }
    letters = {song.first_letter for song in known}
    one_year = len({year for year, _said in years}) == 1
    edition, kind, note = release_parts(all_songs)
    return AlbumParts(
        edition=edition or None,
        plain_edition=edition == "",
        release_type=kind,
        release_note=note,
        year=years[0][0] if one_year else None,
        genre=next(iter(genres.values())) if len(genres) == 1 else None,
        first_letter=next(iter(letters)) if len(letters) == 1 else None,
        year_said=_counted([said for _year, said in years]) if one_year else None,
    )


def _albums(songs: Mapping[AlbumSong, int]) -> list[Counter[AlbumSong]]:
    """The songs of each album title and album artist. A folder can hold several."""

    albums: dict[tuple[str, str], Counter[AlbumSong]] = {}
    for song, count in songs.items():
        albums.setdefault((song.album_artist, song.album), Counter())[song] += count
    return list(albums.values())


def _year_of(album: Mapping[AlbumSong, int]) -> tuple[str | None, tuple[int, int] | None] | None:
    """The year of one album, and how many of its dated songs say it when not all do. None: no
    song has a year."""

    researched: Counter[str] = Counter()
    dated: Counter[str] = Counter()
    for song, count in album.items():
        if song.year:
            dated[song.year] += count
            if song.year_researched:
                researched[song.year] += count
    if not dated:
        return None
    if (year := majority(researched)) is not None:
        return year, None
    year = majority(dated)
    if year is None or len(dated) == 1:
        return year, None
    return year, (dated[year], sum(dated.values()))


def _counted(said: list[tuple[int, int] | None]) -> tuple[int, int] | None:
    found = [pair for pair in said if pair is not None]
    return (sum(a for a, _b in found), sum(b for _a, b in found)) if found else None


def parts_for_song(
    song: AlbumSong,
    others: Iterable[AlbumSong],
    *,
    joins: bool = False,
    remembered: AlbumParts | None = None,
    left: AlbumParts | None = None,
    evidence: Iterable[AlbumSong] = (),
) -> AlbumParts:
    """The album values for one song that is written on its own (see the module).

    ``others``: the album's other songs in this library, each as often as it says the same.
    ``joins``: the song is new to the album (its tags still say another one). ``left``: the
    values of the folder it leaves.
    ``evidence``: further songs that speak for the album's values but not for its folder.
    """

    others = Counter(others)
    if song.folder is not None and not joins:
        return song.folder
    joined = _others_folder(song, others) or remembered or song.folder
    if joined is not None:
        return joined
    settled = settled_parts(others + Counter((song,)), evidence)
    return (
        settled
        if left is None
        else replace(
            settled,
            year=left.year,
            genre=left.genre,
            edition=left.edition,
            release_type=left.release_type,
        )
    )


def songs_by_year(songs: Iterable[AlbumSong]) -> dict[str | None, Counter[AlbumSong]]:
    """The songs of an album whose folders stay apart, by the year of their folder, or nothing.

    That is so when the songs of two folders each agree on a year and these years differ. The
    songs of a folder that agree on none stay together too, without a year (None).

    A song without a folder goes to the one with its year. One without a year goes to the one with
    the most songs, and so do those with another year, unless that folder would lose its year by
    them. Then they get a folder of their own. So a second Rename finds the same folders.
    """

    songs = Counter(songs)
    folders: dict[str, Counter[AlbumSong]] = {}
    loose: Counter[AlbumSong] = Counter()
    for song, count in songs.items():
        if song.folder is None:
            loose[song] = count
        else:
            folders.setdefault(folder_key(song.folder.folder or ()), Counter())[song] += count
    found: dict[str | None, Counter[AlbumSong]] = {}
    for there in folders.values():
        found.setdefault(settled_parts(there).year, Counter()).update(there)
    if len(found.keys() - {None}) < 2:
        return {}
    most = _most(found)
    others: Counter[AlbumSong] = Counter()
    for song, count in loose.items():
        place = song.year if song.year in found else None if song.year else most
        (others if place is None else found[place])[song] += count
    if most is not None and settled_parts(found[most] + others).year == most:
        found[most] += others
    elif others:
        rest = found.pop(None, Counter()) + others
        found.setdefault(settled_parts(rest).year, Counter()).update(rest)
    return found


def _most(apart: Mapping[str | None, Mapping[AlbumSong, int]]) -> str | None:
    return min(apart, key=lambda year: (-sum(apart[year].values()), year or ""))


def year_of_song(
    song: AlbumSong, apart: Mapping[str | None, Mapping[AlbumSong, int]]
) -> str | None:
    """The one of the folders that stay ``apart`` (``songs_by_year``) this song goes to."""

    same = replace(song, before="")
    for year, there in apart.items():
        for other in there:
            if replace(other, before="") == same or (
                song.folder is not None
                and other.folder is not None
                and folder_key(other.folder.folder or ()) == folder_key(song.folder.folder or ())
            ):
                return year
    return song.year if song.year and song.year in apart else _most(apart)


def parts_for_whole_album(songs: Iterable[AlbumSong]) -> AlbumParts:
    """The values for a Rename that moves all ``songs`` of an album into one folder.

    A value its folders have and the songs do not settle stays, unless the folders name several or
    the songs are of several albums that differ in it.
    """

    songs = Counter(songs)
    folders = [song.folder for song in songs if song.folder is not None]
    settled, albums = settled_parts(songs), _albums(songs)

    def kept(values: set[str | None], said: list[bool]) -> str | None:
        one = values - {None}
        return next(iter(one)) if len(one) == 1 and sum(said) < 2 else None

    return replace(
        settled,
        year=settled.year
        or kept({f.year for f in folders}, [any(song.year for song in a) for a in albums]),
        genre=settled.genre
        or kept({f.genre for f in folders}, [any(song.genre for song in a) for a in albums]),
        edition=settled.edition
        if settled.plain_edition or settled.edition
        else kept({f.edition for f in folders}, [any(song.release for song in a) for a in albums]),
        release_type=settled.release_type
        or kept(
            {f.release_type for f in folders},
            [any(song.release and song.release.release_type for song in a) for a in albums],
        ),
    )


def usual_folder(
    songs: Mapping[AlbumSong, int], parts: AlbumParts, place: str, before: str = ""
) -> tuple[str, ...] | None:
    """The folder of these songs that says ``parts``: the one called ``before``, else the one with
    the fullest names, then the most songs. Only for songs whose older parts give ``place``."""

    places: Counter[tuple[str, ...]] = Counter()
    for song, count in songs.items():
        folder = song.folder
        if song.place == place and folder is not None and folder.values == parts.values:
            places[folder.folder or ()] += count
    del places[()]
    return min(
        places,
        key=lambda folder: (
            folder_key(folder) != before,
            -sum(map(len, folder)),
            -places[folder],
            folder,
        ),
        default=None,
    )


def _others_folder(song: AlbumSong, songs: Mapping[AlbumSong, int]) -> AlbumParts | None:
    present = [other for other in songs if other.folder is not None]
    near = [other for other in present if other.place == song.place] or present
    counts: Counter[tuple[str | None, str | None, str | None, str | None, str | None]] = Counter()
    for other in near:
        if other.folder is not None:
            counts[other.folder.values] += songs[other]
    if not counts:
        return None
    values = min(
        counts,
        key=lambda found: (
            not (song.year and found[0] == song.year),
            -counts[found],
            found[0] or "",
            found[1] or "",
            found[2] is None,
        ),
    )
    chosen = AlbumParts(*values[:3], edition=values[3], release_type=values[4])
    discs = {
        other.folder.disc_folder
        for other in songs
        if other.folder is not None
        and other.folder.values == values
        and other.place == song.place
        and song.disc_number is not None
        and other.disc_number == song.disc_number
    }
    return replace(
        chosen,
        folder=usual_folder(songs, chosen, song.place, song.before),
        disc_folder=discs.pop() if len(discs) == 1 else None,
    )


__all__ = [
    "AlbumSong",
    "agreed",
    "majority",
    "parts_for_song",
    "parts_for_whole_album",
    "settled_parts",
    "songs_by_year",
    "usual_folder",
    "year_of_song",
]
