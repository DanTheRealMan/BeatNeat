"""The rule for every pattern: what shared a folder without the new parts shares one with them.

Random patterns, songs, orders, subsets and plans (0.9.2). Each pattern is built together with the
same pattern without the new parts, which the renderer of 0.9.1 names the folders of. After any
mix of Apply, one bulk plan and Rename of some or all songs:

* two songs that have been written and share a folder under the old pattern share one;
* an Apply leaves a written song in its album's folder, unless more songs of others are in it;
* albums 0.9.1 keeps apart stay apart, also with long names that end in "Volume 1" and "Volume 2"
  (0.9.1 itself cut such a folder for a song with a long title; that is not counted). An album never
  gets a new folder with songs of another album in it, or with the very title of one that has
  approved or applied songs. When such an album comes later, its own songs may join the folder;
* songs of one album stay together when the folders do not hold the album. A pattern without any
  older folder leaves a song where it is until its album has a value; those songs are not counted;
* after another pattern was chosen, a written song is in the one folder its album got since, or
  where it was already;
* a Rename of everything gives each album one folder. Only when the songs of two folders each agree
  on a year and these years differ do its folders stay apart, each with its own year or without
  one. Where the folders do not hold the album, all its songs get the one year most of them carry;
* a pattern without any part of 0.9.2 names a song from its own tags alone, as 0.9.1 does;
* writing everything once more moves nothing, but for an album that can have its year now because
  the Rename before emptied the folder with that name.

Research corrects album artists and album titles now and then, so a song also leaves its album. New
files arrive in the middle, only scanned, approved or applied, and others go away.

Folders are compared as the file system does: "Straße" and "Strasse" are two, and so are a
composed and a decomposed "é". The Library is real, the files are not: only names are planned.
Every name is invented."""

from __future__ import annotations

import random
import unicodedata
from collections.abc import Iterable, Iterator
from contextlib import nullcontext
from dataclasses import dataclass, replace
from pathlib import Path, PureWindowsPath
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from beatneat.application import album_name_parts as names
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository, RootRepository, normalize_path
from beatneat.domain.naming import (
    FilenameLimits,
    NamingMetadata,
    base_folder_key,
    name_key,
    place_rendered_mp3_path,
    render_album_folders,
    render_relative_media_path,
)
from beatneat.domain.naming_parts import AlbumParts, album_genre, album_year, parse_naming_pattern
from beatneat.domain.scope import ScanRoot

LONG = " ".join(["Harbour"] * 14)
ALBUMS = (
    "Coastlines",
    "coastlines",
    "Coastlines (1969)",
    "1970 - Coastlines",
    "Coastlines 1987",
    None,
    "Harbour Hits",
    "1987",
    "Live - Hits",
    "Night: Day",
    "Don\N{RIGHT SINGLE QUOTATION MARK}t",
    "Unknown Album",
    "Die Straße",
    "Die Strasse",
    "DIE STRASSE",
    "\N{LATIN CAPITAL LETTER I WITH DOT ABOVE}zmir",
    "izmir",
    "\N{LATIN SMALL LETTER N PRECEDED BY APOSTROPHE} Lied",
    "\N{LATIN SMALL LIGATURE FI}nale",
    "finale",
    "Caf\N{LATIN SMALL LETTER E WITH ACUTE}",
    "Cafe\N{COMBINING ACUTE ACCENT}",
    LONG,
    f"{LONG} Two",
    f"{LONG} Harbour Volume 1",
    f"{LONG} Harbour Volume 2",
)
# Albums whose names are nearly the same are drawn together.
NEIGHBOURS = tuple(
    tuple(album for album in ALBUMS if album and word in album.casefold())
    for word in ("stra", "zmir", "nale", "caf", "harbour harbour", "coast")
)
# Two albums that a folder name could mix up.
PAIRS = (
    ("Coastlines Christmas", "Coastlines"),
    ("Greatest Hits 1990", "Greatest Hits"),
    ("Harbour (1987)", "Harbour"),
    ("Piers Live", "Piers"),
    ("Ferry Soundtrack", "Ferry"),
    ("The Alders - Tides", "Tides"),
    ("1970 - Quay", "Quay"),
    ("Jetty [Rock]", "Jetty"),
    ("Anchor Blues", "Anchor"),
    ("Folk - Lighthouse (1969)", "Lighthouse"),
)
ARTISTS = ("The Alders", "the alders", "The Alders & Guest", "Alma", "Alma - Live", "AC/DC", "Bert",
           "Die Straße", "Die Strasse", " ".join(["Alders"] * 8))  # fmt: skip
YEARS = (None, "1969", "1970", "1999", "0000", "1987")
# Genres BeatNeat knows. A folder with an odd one ("Pier Songs") is the album's only while one of
# its songs has or had that genre (``test_v0920_one_album_one_folder``).
GENRES = (None, "Folk", "Rock", "Hip-Hop/Rap", "Blues", "Folk; Rock")
LIMITS = (FilenameLimits(), FilenameLimits(), FilenameLimits(relative_path_characters=170))


def random_pattern(chance: random.Random) -> tuple[str, str]:
    """A pattern with parts of 0.9.2, and the same without them."""

    while True:
        new = old = ""
        for piece, plain in (
            chance.choice((("", ""), ("", ""), ("{first_letter}/", ""))),
            chance.choice((("", ""), ("", ""), ("<{genre}/>", ""), ("<{genre} - >", ""))),
            chance.choice(
                (
                    ("{album_artist}/", None),
                    ("{album_artist}/", None),
                    ("{artist}/", None),
                    ("{album_artist} - ", None),
                    ("", ""),
                )
            ),
            chance.choice((("", ""), ("", ""), ("<{year}/>", ""), ("<{year} - >", ""))),
            chance.choice((("{album}", None), ("{album}", None), ("", ""))),
        ):
            new += piece
            old += piece if plain is None else plain
        if new.endswith("{album}"):
            new += chance.choice(("", "< ({year})>", "< [{genre}]>", "< ({year}, {genre})>")) + "/"
            old += "/"
        elif new.endswith((" - ", " - >")):
            continue
        for piece, plain in (
            chance.choice((("", ""), ("", ""), ("<{year} - >", ""), ("{first_letter} ", ""))),
            chance.choice(
                (("{disc_track} - ", None), ("{artist} - ", None), ("<{track} - >", ""), ("", ""))
            ),
            ("{title}.mp3", None),
        ):
            new += piece
            old += piece if plain is None else plain
        if new != old:
            return new, old


# Patterns whose album folder can be the very title of another album, and that title.
LOOK_ALIKES = (
    ("{first_letter}/{album_artist}/{album}< ({year})>/{title}.mp3", "Coastlines (1969)"),
    ("{album_artist}/{album}< ({year})>/{title}.mp3", "Coastlines (1969)"),
    ("{album_artist}/<{year} - >{album}/{disc_track} - {title}.mp3", "1969 - Coastlines"),
    ("{album_artist} - {album}< [{genre}]>/{title}.mp3", "Coastlines [Folk]"),
    ("{album}< ({year}, {genre})>/{artist} - {title}.mp3", "Coastlines (1969, Folk)"),
    ("{artist}/<{genre} - ><{year} - >{album}/{title}.mp3", "Folk - 1969 - Coastlines"),
    ("{artist}/<{genre} - ><{year} - >{album}/{title}.mp3", "1969 - Coastlines"),
)

# Patterns whose folders name the year and the artist of a song, but not the album.
NO_ALBUM = (
    "{artist}/<{year}/>{title}.mp3",
    "{first_letter}/{artist}/<{year}/>{title}.mp3",
    "<{year}/>{artist}/{disc_track} - {title}.mp3",
)


@dataclass
class _Song:
    record_id: int
    title: str
    track: int
    written: bool = False
    # Its folder when the present pattern was chosen.
    found_in: str | None = None
    # Its album when it was written.
    filed: str = ""


class _Shelf:
    """Library rows whose songs are named, moved and tagged as a write would."""

    def __init__(self, session: Session, root: Path, seed: int, base: dict[str, Any]) -> None:
        self.chance = random.Random(seed)
        self.base = base
        self.session = session
        self.root = root
        self.pattern, self.old = random_pattern(self.chance)
        self.albums: list[str | None] = []
        self.artists: list[str] = []
        self.alike: str | None = "none"
        # The songs of the plan that is made now.
        self.plan: list[_Song] = []
        self.years, self.genres = YEARS, GENRES
        # Albums that leave a folder song by song, because more songs of others came into it.
        self.leaving: set[tuple[str, ...]] = set()
        # The folders the last Rename left empty, and what it gave each song.
        self.freed: set[str] = set()
        self.given: dict[int, AlbumParts] = {}
        # The folders each album was in when the pattern was chosen, also by songs it lost since.
        self.known: dict[tuple[str, ...], set[str | None]] = {}
        # Albums a Rename may leave in several folders, each with its own year.
        self.divided: set[str] = set()
        self.limits = self.chance.choice(LIMITS)
        self.approved: dict[int, Any] = {}
        # What research will write; the Library holds the old tags until then.
        self.coming: dict[int, dict[str, Any]] = {}
        self.songs: list[_Song] = []
        self.last = 0
        # Some libraries came from a Mac, whose folders are decomposed.
        self.form = self.chance.choice(("NFC", "NFC", "NFD"))
        # What 0.9.1 itself put into one folder, because it cut the names for a long title.
        self.organised: dict[str, set[str]] = {}

    def factory(self) -> Any:
        return nullcontext(self.session)

    def row(self, song: _Song) -> Any:
        return (
            self.session.execute(
                text("SELECT * FROM inventory_records WHERE id = :id"), {"id": song.record_id}
            )
            .mappings()
            .one()
        )

    def update(self, song: _Song, **values: object) -> None:
        sets = ", ".join(f"{name} = :{name}" for name in values)
        self.session.execute(
            text(f"UPDATE inventory_records SET {sets} WHERE id = :id"),  # nosec B608
            {**values, "id": song.record_id},
        )

    def add(self, number: int, **tags: object) -> _Song:
        title = f"{number} Tide" + " of the Long Pier" * self.chance.choice((0, 0, 1, 12))
        place = self.root / "Incoming" / str(number) / f"{number}.mp3"
        values = {
            **self.base,
            **tags,
            "title": title,
            "track_number": number,
            "path": str(place),
            "normalized_path": normalize_path(place),
            "filename": place.name,
            "review_state": "required",
        }
        marks = ", ".join(f":{name}" for name in values)
        found = self.session.execute(
            text(
                f"INSERT INTO inventory_records ({', '.join(values)}) VALUES ({marks}) RETURNING id"
            ),  # nosec B608
            values,
        ).scalar_one()
        self.songs.append(_Song(int(found), title, number))
        self.last = number
        return self.songs[-1]

    def draw(self, number: int, albums: list[str | None] | None = None) -> _Song:
        chance = self.chance
        album = chance.choice(albums or self.albums)
        # The folder of an album without a year and a genre is its very title.
        bare = album == self.alike and chance.random() < 0.5
        return self.add(
            number,
            album=album,
            artist=chance.choice(self.artists),
            album_artist=chance.choice((None, self.artists[0], self.artists[0])),
            date=None if bare else chance.choice(self.years),
            genre=None if bare else chance.choice(self.genres),
        )

    def two_alike(self) -> None:
        """From now on an album and, now and then, one titled as the pattern names its folder."""

        self.pattern, self.alike = self.chance.choice(LOOK_ALIKES)
        self.old = parse_naming_pattern(self.pattern).without_new_parts
        self.albums = [*["Coastlines"] * 5, self.alike]
        self.artists = self.artists[:1]
        self.years = ("1969", "1969", "1969", "1969", None)
        self.genres = ("Folk", "Folk", "Folk", "Folk", None)

    def tags(self, song: _Song, *, coming: bool = False) -> dict[str, Any]:
        """The tags of the file, or those an Apply writes now."""

        return {**self.row(song), **(self.coming.get(song.record_id, {}) if coming else {})}

    def metadata(self, song: _Song, *, coming: bool = False) -> NamingMetadata:
        row = self.tags(song, coming=coming)
        return NamingMetadata(
            album_artist=row["album_artist"] or row["artist"],
            album=row["album"],
            title=song.title,
            disc_number=None,
            disc_total=None,
            track_number=song.track,
            track_total=None,
            artist=row["artist"],
        )

    def named(self, song: _Song, *, coming: bool) -> names.NamedSong:
        row = self.tags(song, coming=coming)
        return names.NamedSong(
            Path(row["path"]),
            self.metadata(song, coming=coming),
            row["date"],
            album_genre(row["genre"]),
        )

    def target(self, song: _Song, metadata: NamingMetadata) -> PureWindowsPath:
        rendered = render_relative_media_path(
            self.pattern,
            metadata,
            source_suffix=".mp3",
            include_disc_when_single=False,
            limits=self.limits,
        )
        return place_rendered_mp3_path(
            current_relative_path=self.below(song), rendered_path=rendered, limits=self.limits
        )

    def below(self, song: _Song) -> PureWindowsPath:
        return PureWindowsPath(Path(self.row(song)["path"]).relative_to(self.root).as_posix())

    def move(self, song: _Song, target: PureWindowsPath) -> None:
        path = self.root.joinpath(*target.parts)
        self.update(song, path=str(path), normalized_path=normalize_path(path), filename=path.name)

    def planned(self, song: _Song) -> PureWindowsPath:
        found = names.with_album_parts(
            self.factory,
            self.named(song, coming=True),
            template=self.pattern,
            library_root=self.root,
            limits=self.limits,
        )
        target = self.target(song, found)
        self.check_target(song, found, target, coming=True)
        return target

    def organise(self, song: _Song) -> None:
        """Where 0.9.1 put the song."""

        folders = [unicodedata.normalize(self.form, folder) for folder in self.old_folder(song)]
        self.move(song, PureWindowsPath(*folders, f"{song.track}.mp3"))
        self.organised.setdefault(name_key("/".join(folders)), set()).add(self.album(song))

    def spread(self) -> None:
        """One title in several folders, each with a year of its own or without one."""

        if self.chance.random() < 0.3:
            self.pattern = self.chance.choice(NO_ALBUM)
            self.old = parse_naming_pattern(self.pattern).without_new_parts
        years = self.chance.sample(("1969", "2003", "1987", None), self.chance.choice((2, 3, 3)))
        for song in self.songs:
            year = self.chance.choice(years)
            if self.chance.random() < 0.9:
                self.update(song, date=year)
            found = render_album_folders(
                parse_naming_pattern(self.pattern),
                replace(self.metadata(song), album_parts=AlbumParts(year=year)),
                limits=self.limits,
            )
            if found:
                self.move(song, PureWindowsPath(*found, f"{song.track}.mp3"))
                song.found_in = self.folder(song)

    def old_folder(self, song: _Song) -> tuple[str, ...]:
        """The folder of 0.9.1, shortened for this song as 0.9.1 did."""

        assert parse_naming_pattern(self.old).plain
        return render_relative_media_path(
            self.old,
            self.metadata(song),
            source_suffix=".mp3",
            include_disc_when_single=False,
            limits=self.limits,
        ).parts[:-1]

    # ---- what a person does ----

    def approve(self, song: _Song) -> None:
        """Research a song: perhaps another year or genre, perhaps a corrected artist."""

        row, chance = self.row(song), self.chance
        year = chance.choice((None, *self.years))
        genre = chance.choice((None, None, *self.genres))
        tags = {"date": year or row["date"], "genre": genre or row["genre"]}
        if chance.random() < 0.15:
            tags["album_artist"] = chance.choice((None, *ARTISTS))
        if self.albums and chance.random() < 0.1:
            tags["album"] = chance.choice(self.albums)
        self.coming[song.record_id] = tags
        self.update(song, review_state="approved")
        earlier = self.approved.get(song.record_id)
        approved = (*(() if earlier is None else earlier.genres), album_genre(tags["genre"]))
        metadata = self.metadata(song, coming=True)
        self.approved[song.record_id] = names._Approval(
            names._title_key(tags.get("album", row["album"])),
            album_year(tags["date"]),
            album_genre(tags["genre"]),
            album_year(year) is not None,
            genre is not None,
            tuple(name for name in approved if name),
            (*(() if earlier is None else earlier.letters), names._letter(metadata)),
            title=metadata.album,
            artist=metadata.album_artist,
        )

    def write(self, song: _Song, target: PureWindowsPath, *, rename: bool = False) -> None:
        self.move(song, target)
        if not rename:
            self.update(song, review_state="not_ready", **self.coming.pop(song.record_id, {}))
            if (approval := self.approved.get(song.record_id)) is not None:
                self.approved[song.record_id] = replace(approval, applied=True)
        elif self.coming.pop(song.record_id, None) is not None:
            self.update(song, review_state="required")  # a Rename withdraws the approval
        song.written, song.filed = True, self.album(song)

    def apply(self, songs: list[_Song]) -> None:
        for song in songs:
            if self.chance.random() < 0.7:
                self.approve(song)
            self.write(song, self.planned(song))

    def apply_in_one_plan(self, songs: list[_Song]) -> None:
        for song in songs:
            if self.chance.random() < 0.7:
                self.approve(song)
        self.plan = songs
        with names.album_names_plan():
            targets = [(song, self.planned(song)) for song in songs]
        self.plan = []
        for song, target in targets:
            self.write(song, target)

    def rename(self, songs: list[_Song]) -> None:
        self.divided |= self.apart().keys()
        self.plan = songs
        with names.album_names_plan():
            album = names.WholeAlbumRename(
                self.factory,
                template=self.pattern,
                selected=[Path(self.row(song)["path"]) for song in songs],
            )
            targets = []
            for song in songs:
                found = album.metadata(
                    self.named(song, coming=False), library_root=self.root, limits=self.limits
                )
                targets.append((song, self.target(song, found)))
                self.check_target(song, found, targets[-1][1])
                self.given[song.record_id] = found.album_parts or AlbumParts()
        self.plan = []
        before = {self.folder(song) for song in songs}
        for song, target in targets:
            self.write(song, target, rename=True)
        self.freed = before - {self.folder(song) for song in self.songs}

    def arrive(self, _some: list[_Song]) -> None:
        """New files: only scanned, approved, or applied."""

        how = self.chance.choice(("scanned", "approved", "applied"))
        album = self.chance.choice(self.albums[-2:])
        for _file in range(self.chance.choice((1, 1, 2, 4))):
            song = self.draw(self.last + 1, [album])
            if how != "scanned":
                self.approve(song)
            if how == "applied":
                self.write(song, self.planned(song))

    def go_away(self, some: list[_Song]) -> None:
        for song in some[: len(self.songs) - 1][:2]:
            self.update(song, status="unavailable")
            self.songs.remove(song)

    def choose_pattern(self, _some: list[_Song]) -> None:
        """Another pattern in Settings; now and then one without any part of 0.9.2."""

        self.pattern, self.old = random_pattern(self.chance)
        if self.chance.random() < 0.2:
            self.pattern = self.old
        for song in self.songs:
            song.written, song.found_in = False, self.folder(song)
        self.leaving.clear()
        self.divided.clear()
        self.known.clear()
        if self.chance.random() < 0.3:
            self.two_alike()

    # ---- what has to be right ----

    def folder(self, song: _Song) -> str:
        return name_key("/".join(self.below(song).parts[:-1]))

    def album(self, song: _Song, *, coming: bool = False) -> str:
        """The folder of 0.9.1 when the song's title is a short one."""

        pattern = parse_naming_pattern(self.pattern)
        if pattern.plain:
            return name_key("/".join(self.old_folder(song)))
        metadata = self.metadata(song, coming=coming)
        return base_folder_key(pattern, metadata, limits=self.limits)

    def bare(self, song: _Song, *, coming: bool = False) -> set[str]:
        """The folder of its album without a year and a genre, with the letter or without it."""

        metadata = self.metadata(song, coming=coming)
        lettered = render_album_folders(
            parse_naming_pattern(self.pattern),
            replace(metadata, album_parts=AlbumParts(first_letter=names._letter(metadata))),
            limits=self.limits,
        )
        return {self.album(song, coming=coming), name_key("/".join(lettered))}

    def in_folder(self, folder: str, album: str, title: str) -> tuple[int, int]:
        """How many songs of ``album`` are in ``folder``, and how many of others whose folder it
        is too."""

        own = others = 0
        for song in self.songs:
            if not f"{self.folder(song)}/".startswith(f"{folder}/"):
                continue
            waits = song.record_id in self.coming and self.approved[song.record_id].album == title
            if self.album(song) == album or waits:
                own += 1
            elif (found := self.said(song)) is not None:
                others += name_key("/".join(found.folder or ())) == folder
        return own, others

    def nameless(self, song: _Song) -> bool:
        return title_of(self.metadata(song)) in {"", names._title_key("Unknown Album")}

    def crowded_out(self, song: _Song) -> bool:
        """Whether more songs of others than of its own album are in its folder now."""

        if parse_naming_pattern(self.pattern).plain:
            return False
        key, folder = self.key(song), self.folder(song)
        if key is None or key[0] != "folder" or folder in self.bare(song):
            return False
        own, others = self.in_folder(folder, key[2], title_of(self.metadata(song)))
        return others > own

    def check_target(
        self,
        song: _Song,
        found: NamingMetadata,
        target: PureWindowsPath,
        *,
        coming: bool = False,
    ) -> None:
        """What is planned for one song, beside what the Library holds at this moment."""

        metadata = self.metadata(song, coming=coming)
        if parse_naming_pattern(self.pattern).plain:
            assert found == metadata  # it never asks what else the Library holds
            return
        title = names._title_key(metadata.album)
        if (
            "album" not in parse_naming_pattern(self.old).folder_fields
            or len(title) >= names._LONG_FOLDER
            or not title
            or title == names._title_key("Unknown Album")
        ):
            return
        if found.album_parts is not None and found.album_parts.left_out:
            # Only an album that is there gives a reason, not a file that waits in Review.
            assert any(
                title_of(self.metadata(other, coming=True))
                == names._title_key(found.album_parts.left_out[0])
                and (
                    other.written
                    or other.record_id in self.approved
                    or other in self.plan
                    or self.below(other).parts[0] != "Incoming"
                )
                for other in self.songs
            ), ("no reason", self.pattern, song.record_id, found.album_parts)
        album = self.album(song, coming=coming)
        home, folder = self.folder(song), name_key("/".join(target.parts[:-1]))
        about = (self.pattern, song.record_id, home, folder, album)
        bare = self.bare(song, coming=coming)
        if coming and song.written and song.filed == album and home not in bare:
            own, others = self.in_folder(home, album, title)
            assert folder == home or others > own, ("left its folder", *about, own, others)
        if folder in bare:
            return
        own, others = self.in_folder(folder, album, title)
        assert others <= own, ("another album's folder", *about, own, others)
        for other in self.songs if not own else ():
            approval = self.approved.get(other.record_id)
            waits = other.record_id in self.coming
            settled = approval is not None and (waits or approval.applied)
            if self.album(other, coming=waits) == album:
                continue  # the same album, whose artists have different letters
            assert not (
                (
                    (settled and approval.album == title_of(self.metadata(other, coming=waits)))
                    and folder in self.bare(other, coming=waits)
                )
                or (not coming and other in self.plan and folder in self.bare(other))
            ), ("another album's name", *about, other.record_id)

    def together(self, song: _Song) -> tuple[str, ...] | None:
        """Songs with the same answer belong in one folder; None: the song is alone."""

        key = self.key(song)
        if key is None or key[1] or key[0] == "folder":
            return key
        # This pattern leaves it where it was.
        return None if self.folder(song) in {song.found_in, f"incoming/{song.record_id}"} else key

    def key(self, song: _Song) -> tuple[str, ...] | None:
        """The folder or the album; None: a song without one."""

        metadata = self.metadata(song)
        before = name_key("/".join(self.old_folder(song)))
        if "album" in parse_naming_pattern(self.old).folder_fields:
            return ("folder", before, self.album(song))
        if title_of(metadata) in {"", names._title_key("Unknown Album")}:
            return None
        # Another song artist can mean another folder, as it did before.
        return ("album", before, names._artist_key(metadata), title_of(metadata))

    def apart(self) -> dict[str, dict[int, str | None]]:
        """The albums whose folders a Rename of everything leaves apart, and the year of each song:
        the one the songs in its folder agree on."""

        if parse_naming_pattern(self.pattern).plain:
            return {}
        folders: dict[str, dict[str, list[_Song]]] = {}
        for song in self.songs:
            key = self.together(song)
            if key is None or key[0] != "folder" or self.nameless(song):
                continue
            if self.said(song) is not None:
                folders.setdefault(key[2], {}).setdefault(self.folder(song), []).append(song)
        found = {}
        for album, places in folders.items():
            years = {folder: self.majority(songs) for folder, songs in places.items()}
            if len(set(years.values()) - {None}) > 1:
                found[album] = {
                    song.record_id: years[folder]
                    for folder, songs in places.items()
                    for song in songs
                }
        return found

    def check(
        self,
        steps: list[str],
        *,
        all_renamed: bool = False,
        apart: dict[str, dict[int, str | None]] | None = None,
    ) -> None:
        if parse_naming_pattern(self.pattern).plain:
            return
        folders: dict[tuple[str, ...], dict[str, _Song]] = {}
        before = self.known
        albums: dict[str, dict[str, _Song]] = {}
        for song in self.songs:
            if (key := self.key(song)) is not None:
                before.setdefault(key, set()).add(song.found_in)
            if not song.written or (key := self.together(song)) is None:
                continue
            folder, album = self.folder(song), self.album(song)
            folders.setdefault(key, {})[folder] = song
            if key[0] == "folder" and folder not in self.bare(song):
                own, others = self.in_folder(folder, album, title_of(self.metadata(song)))
                if others > own:
                    self.leaving.add(key)
            if key[0] == "folder" and len(self.organised.get(folder, ())) < 2:
                albums.setdefault(folder, {})[self.album(song)] = song
        about = (self.pattern, self.limits, steps)
        for key, found in folders.items():
            places = {
                folder: f"{song.record_id}: {self.below(song)}" for folder, song in found.items()
            }
            if all_renamed and key[0] == "folder":
                # Songs without an album are none: each may stay where it is.
                nameless = self.nameless(next(iter(found.values())))
                assert len(found) == 1 or key[2] in (apart or {}) or nameless, (
                    "still apart", *about, key, places,
                )  # fmt: skip
                continue
            assert (
                len(found) == 1
                or found.keys() <= before[key]
                or key in self.leaving
                or (key[0] == "folder" and key[2] in self.divided)
            ), ("split", *about, key, places)
        for folder, found in albums.items():
            # Only the album with this very title may have come into another one's folder.
            assert len(found) == 1 or any(folder in self.bare(song) for song in found.values()), (
                "merged", *about, folder, list(found),
            )  # fmt: skip
        if all_renamed:
            self.leaving.clear()
            self.check_one_year(about)
            self.check_apart(apart or {}, about)

    def check_apart(self, apart: dict[str, dict[int, str | None]], about: tuple[Any, ...]) -> None:
        songs = {song.record_id: song for song in self.songs}
        for album, years in apart.items():
            homes: dict[str | None, set[str]] = {}
            for number, year in years.items():
                given, song = self.given[number], songs[number]
                homes.setdefault(year, set()).add(self.folder(song))
                # Without its year: no room for it, or the name is another album's. A folder whose
                # songs agree on none can get one from new songs.
                crowded = len(album) > 40 or self.limits != FilenameLimits()
                assert (
                    given.year == year
                    or (given.year is None and (given.left_out or crowded))
                    or (year is None and given.year not in years.values())
                ), ("not its year", *about, album, number, year, given)
            assert all(len(found) == 1 for found in homes.values()), (
                "scattered", *about, album, homes,
            )  # fmt: skip

    def check_one_year(self, about: tuple[Any, ...]) -> None:
        """Folders that do not hold the album say nothing about it: it has one year in them all."""

        if "{year}" not in self.pattern or "{album}" in self.old.rpartition("/")[0]:
            return
        albums: dict[tuple[str, str], list[_Song]] = {}
        for song in self.songs:
            metadata = self.metadata(song)
            if not self.nameless(song):
                key = names._artist_key(metadata), title_of(metadata)
                albums.setdefault(key, []).append(song)
        for key, songs in albums.items():
            given = {self.given[song.record_id].year for song in songs}
            most = self.majority(songs)
            # Without a year and an older folder a song has no other place, so it stays.
            stays = "/" not in self.old
            assert given == {most} or (most is None and (len(given) == 1 or stays)), (
                "not one year", *about, key, given, most,
            )  # fmt: skip

    def majority(self, songs: Iterable[_Song]) -> str | None:
        """The year these songs agree on: three quarters of the researched ones, else (also when
        research disagrees) of all that have one; every album title and artist for itself."""

        def most(years: list[str]) -> str | None:
            year = max(years, key=years.count, default=None)
            return year if years.count(str(year)) * 4 >= len(years) * 3 else None

        albums: dict[tuple[str, str], tuple[list[str], list[str]]] = {}
        for song in songs:
            row, metadata = self.row(song), self.metadata(song)
            if (year := album_year(row["date"], row["year"])) is None:
                continue
            who = (names._artist_key(metadata), title_of(metadata))
            researched, dated = albums.setdefault(who, ([], []))
            dated.append(year)
            approval = self.approved.get(song.record_id)
            if approval and approval.applied and (approval.album, approval.year) == (who[1], year):
                researched += [year] if approval.year_researched else []
        found = set()
        for researched, dated in albums.values():
            found.add(most(researched) or most(dated))
        return found.pop() if len(found) == 1 else None

    def said(self, song: _Song) -> AlbumParts | None:
        """What the folder the song is in says, when it is its album's."""

        namer = names._AlbumNamer(parse_naming_pattern(self.pattern), self.root, self.limits)
        row = self.row(song)
        return namer._folder_parts(Path(row["path"]), self.metadata(song), (row["genre"],), ())


def title_of(metadata: NamingMetadata) -> str:
    return names._title_key(metadata.album)


@pytest.fixture(scope="module")
def library(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Session, Path, dict]]:
    place = tmp_path_factory.mktemp("property")
    root = place / "Music"
    root.mkdir()
    factory = create_session_factory(create_database(place / "names.sqlite3"))
    with factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=root, recursive=True), available=True)
        InventoryRepository(session).upsert_discovered_file(
            path=root / "seed.mp3", size_bytes=1, modified_time_ns=1, status="ok"
        )
    with factory() as session:
        base = dict(session.execute(text("SELECT * FROM inventory_records")).mappings().one())
        base.pop("id")
        yield session, root, base


@pytest.mark.parametrize("seed", range(150))
def test_no_new_part_splits_what_the_old_ones_keep_together(
    library: tuple[Session, Path, dict], seed: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    session, root, base = library
    session.execute(text("DELETE FROM inventory_records"))
    shelf = _Shelf(session, root, seed, base)
    chance = shelf.chance
    monkeypatch.setattr(
        names, "_approvals", lambda _session, _plan, ids: {i: shelf.approved.get(i) for i in ids}
    )
    monkeypatch.setattr(
        names,
        "_approved_titles",
        lambda _session, _plan: {
            shelf.approved[i].album: tuple(shelf.coming) for i in shelf.coming
        },
    )
    shelf.albums = chance.sample(
        chance.choice((ALBUMS, *NEIGHBOURS, *PAIRS)), chance.choice((1, 2, 2))
    )
    shelf.artists = chance.sample(ARTISTS, chance.choice((1, 2, 3)))
    if alike := chance.random() < 0.4:
        shelf.two_alike()
    for number in range(1, chance.choice((3, 5, 8)) + 1):
        shelf.draw(number)
    if not alike and chance.random() < 0.3:
        shelf.spread()
    elif not alike and chance.random() < 0.5:  # an organised library; perhaps with some new songs
        for song in shelf.songs:
            if chance.random() < 0.7 and shelf.old_folder(song):
                shelf.organise(song)
    steps: list[str] = []
    shelf.check(steps)
    for _ in range(chance.choice((2, 4, 6, 8))):
        some = chance.sample(shelf.songs, chance.randint(1, len(shelf.songs)))
        step = chance.choice(
            (
                *(shelf.apply, shelf.apply, shelf.apply_in_one_plan, shelf.rename),
                *(shelf.arrive, shelf.arrive, shelf.go_away, shelf.choose_pattern),
            )
        )
        step(some)
        steps.append(f"{step.__name__} {[song.record_id for song in some]} {shelf.pattern}")
        shelf.check(steps)
    for song in [song for song in shelf.songs if song.record_id in shelf.coming]:
        shelf.write(song, shelf.planned(song))
    apart = shelf.apart()
    shelf.rename(chance.sample(shelf.songs, len(shelf.songs)))
    steps.append("apply what waits, rename all")
    shelf.check(steps, all_renamed=True, apart=apart)
    for _again in range(2):
        before = [str(shelf.below(song)) for song in shelf.songs]
        for song in chance.sample(shelf.songs, len(shelf.songs)):
            planned, below = str(shelf.planned(song)), str(shelf.below(song))
            assert planned == below or shelf.crowded_out(song), (
                planned, below, shelf.pattern, shelf.limits, steps,
            )  # fmt: skip
        freed = shelf.freed
        left = {str(shelf.below(song)) for song in shelf.songs if shelf.crowded_out(song)}
        shelf.rename(chance.sample(shelf.songs, len(shelf.songs)))
        after = [str(shelf.below(song)) for song in shelf.songs]
        moved = [pair for pair in zip(before, after, strict=True) if pair[0] != pair[1]]
        # An album may take the folder another one left in the Rename before, or leave one into
        # which that Rename brought more songs of another.
        places = {name_key(Path(target).parent.as_posix()) for _, target in moved}
        assert places <= freed or left >= {source for source, _target in moved}, (
            moved, shelf.pattern, shelf.limits, steps,
        )  # fmt: skip


@pytest.mark.parametrize("seed", range(40))
def test_a_wrong_year_now_and_then_costs_no_album_its_year(
    library: tuple[Session, Path, dict], seed: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ordinary albums of which one song in twenty carries a wrong year."""

    session, root, base = library
    session.execute(text("DELETE FROM inventory_records"))
    monkeypatch.setattr(names, "_approvals", lambda _session, _plan, ids: dict.fromkeys(ids))
    monkeypatch.setattr(names, "_approved_titles", lambda _session, _plan: {})
    chance = random.Random(seed)
    shelf = _Shelf(session, root, seed, base)
    shelf.pattern = "{album_artist}/{album}< ({year})>/{title}.mp3"
    shelf.old = "{album_artist}/{album}/{title}.mp3"
    expected: dict[str, str] = {}
    number = 0
    for album in ("Coastlines", "Piers", "Low Tide", "Late Ferry", "Harbour Hits"):
        true = str(chance.randint(1960, 2020))
        years = [
            str(chance.randint(1960, 2020)) if chance.random() < 0.05 else true
            for _song in range(chance.randint(1, 14))
        ]
        for year in years:
            number += 1
            shelf.add(
                number, album=album, artist="The Alders", album_artist=None, date=year,
                genre=None,
            )  # fmt: skip
        most = max(set(years), key=years.count)
        agreed = years.count(most) * 4 >= len(years) * 3
        expected[album] = f"{album} ({most})" if agreed else album
    songs = chance.sample(shelf.songs, len(shelf.songs))
    if seed % 2:
        shelf.rename(songs)
    else:
        for song in songs:
            shelf.write(song, shelf.planned(song))
    found = {str(shelf.row(song)["album"]): set() for song in songs}
    for song in songs:
        found[str(shelf.row(song)["album"])].add(shelf.below(song).parts[1])
    assert found == {album: {folder} for album, folder in expected.items()}


def test_the_random_patterns_reach_every_new_part() -> None:
    patterns = [random_pattern(random.Random(seed))[0] for seed in range(150)]
    for part in ("{year}", "{genre}", "{first_letter}", "{track}"):
        assert sum(part in pattern for pattern in patterns) > 15
    without_album = [p for p in patterns if "album" not in parse_naming_pattern(p).folder_fields]
    assert 10 < len(without_album) < 100
