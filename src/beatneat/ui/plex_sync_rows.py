"""What Sync to Plex lists: each change a comparison found, and each file that needs you (0.9.9).

``sync_review`` turns the service's comparison into rows for people: the track, the field, the
value in the file, the value in Plex now and the value after the sync. It lists everything the
sync does, so the page can say "Plex already matches" only when it would do nothing:

* a tag or a cover that differs, and a track Plex does not list yet;
* 0.9.8: an album Plex splits that the sync merges;
* a value that stays (``left_out`` says why): a blank tag, or tag updates that are off;
* 0.9.10: an artist that only Plex artist items can change, once, and a file with another cover
  than its album: Plex has one cover for an album. Neither is ticked or sent;
* what could not be compared, with the reason: a file, a cover, a Plex artist, a folder.

The page remembers unticked fields by exact path. Only the cover rows of an album are
ticked together. A merge is a separate change. ``needs_review`` lists the read-back results.

0.9.10: the page lists the songs of its scope before anything is compared (``SyncReview.songs``),
and afterwards also those that Plex matches or that nobody compared yet. There can be 300,000 of
them, so a song without a change has no row of its own: ``places`` names it by a number below zero,
and ``row`` puts its words together when the list draws it.

No Qt here: the controller builds the rows on its worker, in the viewer's language.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from operator import invert
from pathlib import Path, PureWindowsPath
from types import MappingProxyType
from typing import Any, Final, Literal, NamedTuple

from beatneat.application.batch_planning import plan_digest
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.plex_album_joins import (
    Joined,
    album_in_plex,
    album_joins,
    expected_tags,
    release_of,
    untitled_in_plex,
)
from beatneat.application.plex_sync_reply import sync_reply
from beatneat.db.sync_tracks import ListedTracks
from beatneat.messages import Message
from beatneat.ui import messages_folder_trust as trust
from beatneat.ui import review_messages as msg
from beatneat.ui.tool_left_open import files_left_out

RowKind = Literal["field", "new", "split", "artist", "cover", "needs", "sent", "unread", "song"]

# The chips above the list. ALL is every change; what stays in Plex has a chip of its own.
ALL: Final = ""
MATCHES: Final = "matches"
NEW: Final = "new"
SPLIT: Final = "split"
ARTIST_ITEM: Final = "plex_artist"
OTHER_COVER: Final = "other_cover"
KEPT: Final = "kept"
UNREAD: Final = "unread"
NEEDS: Final = "needs"
# What a comparison names and a sync leaves alone, in the order in which the page opens on them.
STAYS: Final = (UNREAD, ARTIST_ITEM, KEPT, OTHER_COVER)
_FIELDS: Final = {
    "title": msg.FIELD_TITLE,
    "artist": msg.FIELD_ARTIST,
    "album_artist": msg.PLEX_SYNC_ALBUM_ARTIST,
    "album": msg.FIELD_ALBUM,
    "date": msg.PLEX_SYNC_DATE,
    "artwork": msg.PLEX_SYNC_COVER,
}


def sync_field_name(key: str) -> str:
    """Use the preview's field names for receipts, including Activity."""
    return _FIELDS.get(key, msg.PLEX_SYNC_SPLIT)()


CHIPS: Final = {
    ALL: msg.PLEX_SYNC_WOULD_CHANGE,
    MATCHES: msg.PLEX_SYNC_MATCHING,
    UNREAD: msg.PLEX_SYNC_UNREAD,
    NEW: msg.PLEX_SYNC_NEW,
    **_FIELDS,
    SPLIT: msg.PLEX_SYNC_SPLIT,
    ARTIST_ITEM: msg.PLEX_SYNC_APART,
    KEPT: msg.PLEX_SYNC_KEPT,
    OTHER_COVER: msg.PLEX_SYNC_OTHER_COVER,
    NEEDS: msg.PLEX_SYNC_NEEDS,
}
_ORDER: Final = {key: place for place, key in enumerate(_FIELDS)}
_FILE_COVERS: Final = {
    "present": msg.PLEX_SYNC_COVER_FILE,
    "present · media image": msg.PLEX_SYNC_COVER_FILE,
    "missing": msg.PLEX_SYNC_COVER_NONE,
}
_PLEX_COVERS: Final = {
    "present": msg.PLEX_SYNC_COVER_PLEX,
    "present · different Plex image": msg.PLEX_SYNC_COVER_OTHER,
    "missing": msg.PLEX_SYNC_COVER_NONE,
    "missing · Plex poster cannot be fetched": msg.PLEX_SYNC_COVER_LOST,
}
# {(check, reason) of ``not_compared``: the field, the reason in a few words, and in full}
_UNREAD: Final[Mapping[tuple[str, str], tuple[Message, Message, Message]]] = {
    ("tags", "unreadable"): (
        msg.PLEX_SYNC_TAGS,
        msg.PLEX_SYNC_UNREADABLE,
        msg.PLEX_SYNC_WHY_UNREADABLE,
    ),
    ("tags", "not_scanned"): (
        msg.PLEX_SYNC_TAGS,
        msg.PLEX_SYNC_UNSCANNED_FILE,
        msg.PLEX_SYNC_WHY_UNSCANNED_FILE,
    ),
    ("tags", "not_found"): (
        msg.PLEX_SYNC_TAGS,
        msg.PLEX_SYNC_NOT_FOUND,
        msg.PLEX_SYNC_WHY_NOT_FOUND,
    ),
    ("tags", "not_reached"): (
        msg.PLEX_SYNC_TAGS,
        msg.PLEX_SYNC_NOT_REACHED,
        msg.PLEX_SYNC_WHY_NOT_REACHED,
    ),
    ("artwork", "membership_unread"): (
        msg.PLEX_SYNC_COVER,
        msg.PLEX_SYNC_COVER_UNREAD,
        msg.PLEX_SYNC_WHY_ALBUM_UNREAD,
    ),
    ("artwork", "no_answer"): (
        msg.PLEX_SYNC_COVER,
        msg.PLEX_SYNC_COVER_UNREAD,
        msg.PLEX_SYNC_WHY_COVER_UNREAD,
    ),
    ("artist", "no_answer"): (
        msg.PLEX_SYNC_ARTIST_ITEM,
        msg.PLEX_SYNC_NO_ANSWER,
        msg.PLEX_SYNC_WHY_NO_ANSWER,
    ),
    ("folder", "not_scanned"): (
        msg.PLEX_SYNC_FOLDER,
        msg.PLEX_SYNC_UNSCANNED_FOLDER,
        msg.PLEX_SYNC_WHY_UNSCANNED_FOLDER,
    ),
    ("track", "not_read_back"): (
        msg.PLEX_SYNC_TAGS,
        msg.PLEX_SYNC_NOT_READ_BACK,
        msg.PLEX_SYNC_WHY_NOT_READ_BACK,
    ),
}
# {``chosen_by`` of ``album_cover``: why a file's own cover is not its album's}
_ALBUM_COVERS: Final = {
    "trusted_folder": trust.FOLDER_TRUST_EMBEDDED,
    "cover_file": msg.PLEX_SYNC_WHY_COVER_FILE,
    "plex": msg.PLEX_SYNC_WHY_COVER_PLEX,
    "first_file": msg.PLEX_SYNC_WHY_COVER_FIRST,
}


RECHECK_RETRIES: Final = 2


class Left(StrEnum):
    """Why an update goes without a ticked track."""

    CHANGED = "changed"  # its changes are not the ones that the page showed
    UNREAD = "unread"  # it could not be compared again
    AWAY = "away"  # its file could not be reached
    UNCONFIRMED = "unconfirmed"  # the remaining selection never got a stable comparison


# {why an update goes without a track: in a few words, and in full}
_LEFT: Final = {
    Left.CHANGED: (msg.PLEX_SYNC_LEFT_REASON, msg.PLEX_SYNC_WHY_LEFT),
    Left.UNREAD: (msg.PLEX_SYNC_UNREAD_AGAIN, msg.PLEX_SYNC_WHY_UNREAD_AGAIN),
    Left.AWAY: (msg.PLEX_SYNC_NOT_REACHED, msg.PLEX_SYNC_WHY_NOT_REACHED),
    Left.UNCONFIRMED: (msg.PLEX_SYNC_ROW_UNSENT, msg.PLEX_SYNC_LIST_UNSTABLE),
}
# What a comparison in parts keeps of a compared track: the technical lines of the detail pane, and
# the album of Plex that holds it.
_ITEM: Final = ("rating_key", "plex_path", "match_diagnostic", "artwork_rating_key")
_NEW_IN_PLEX: Final = {
    "several": msg.PLEX_SYNC_NEW_SEVERAL,
    "other_path": msg.PLEX_SYNC_NEW_OTHER,
}


@dataclass(frozen=True, slots=True)
class SyncTrack:
    """A compared file: its words, and the comparison the detail pane explains."""

    path: str
    title: str
    where: str = ""
    item: Mapping[str, Any] = field(default_factory=dict, compare=False, repr=False)
    # False: a request to Plex that failed for a folder or an album, not a file of yours.
    is_file: bool = True
    # Kept even in a slim part. A "new" row has no individual field values to compare.
    source_digest: str = ""
    # Display evidence for skipped fields. Never use this as a new send comparison.
    prior_values: Mapping[str, tuple[object, object]] = field(
        default_factory=dict, compare=False, repr=False
    )


@dataclass(frozen=True, slots=True)
class SyncRow:
    """One change: what it is, for which tracks, and its three values."""

    kind: RowKind
    chip: str
    tracks: tuple[int, ...]
    title: str
    where: str
    label: str
    file_value: str = ""
    plex_value: str = ""
    after: str = ""
    # Why the sync leaves this value as it is: the row is dimmed and has no tick.
    left_out: str = ""
    why: str = ""
    # The album already in Plex that the track joins with this change, in words.
    joins: str = ""
    # The file of a song that the comparison has no more to say about.
    path: str = ""
    album: str = ""

    @property
    def result(self) -> str:
        """The value after the sync, and the album that the track joins with it."""

        return f"{self.after} · {self.joins}" if self.joins else self.after


@dataclass(frozen=True, slots=True)
class Recheck:
    """What a second comparison says about the ticked tracks."""

    # The new comparison: what to ask the person about.
    review: SyncReview
    # The ticked tracks with changes that the page did not show, and those that match by now.
    changed: frozenset[int] = frozenset()
    matched: frozenset[int] = frozenset()
    # The ticked tracks whose changes the new comparison could not look at again, and the ones of
    # them whose files it could not reach.
    unread: frozenset[int] = frozenset()
    away: frozenset[int] = frozenset()
    # Other files that the new comparison would change too: never ticked, so never sent.
    unlisted: int = 0

    @property
    def left(self) -> dict[int, Left]:
        """The ticked tracks that the update goes without, with the reason."""

        reasons = ((self.changed, Left.CHANGED), (self.unread, Left.UNREAD), (self.away, Left.AWAY))
        return {track: why for tracks, why in reasons for track in tracks}


@dataclass(frozen=True, slots=True)
class SyncReview:
    """A comparison as the page lists it."""

    tracks: tuple[SyncTrack, ...] = ()
    rows: tuple[SyncRow, ...] = ()
    # {chip: indexes of its rows}, only chips that hold any (and ALL).
    chips: Mapping[str, tuple[int, ...]] = field(default_factory=dict)
    # The rows that a sync sends (all but the ones left out).
    sent: tuple[SyncRow, ...] = ()
    # Tracks affected by the changes above.
    changing: frozenset[int] = frozenset()
    # {track: every track of its split album}. A sync that has these tracks merges the album.
    merging: Mapping[int, frozenset[int]] = field(default_factory=dict)
    # Only cover rows of one album share a tick.
    omitted: Mapping[str, frozenset[str]] = field(default_factory=dict)
    linked: Mapping[int, frozenset[int]] = field(default_factory=dict)
    # {track: the tracks of the album already in Plex that it joins}
    joining: Mapping[int, tuple[int, ...]] = field(default_factory=dict)
    # {track that Plex does not list: the tracks of the album of its name}. Its row names no album,
    # so it joins none. They are compared with it, to say so once Plex lists it.
    beside: Mapping[int, tuple[int, ...]] = field(default_factory=dict)
    # {track: the artist and album it gets}, of the tracks that move and those that Plex does not
    # list.
    bound: Mapping[int, tuple[str, str]] = field(default_factory=dict)
    # The files that join no album, although this comparison finds one: their own rows did not
    # name it. Plex listed the song only after the first comparison, or the album is there only
    # because this update has begun to move it. They are sent all the same.
    unjoined: frozenset[str] = frozenset()
    # The moving tracks that Plex had no album title for: what holds them is no album.
    untitled: frozenset[int] = frozenset()
    # The albums of Plex that tracks leave: how many tracks each has, and which go where.
    parts: tuple[tuple[int, Mapping[int, tuple[str, str]]], ...] = ()
    compared: int = 0
    cancelled: bool = False
    # The compared tracks of which a part had no answer, and the files of the folders that the last
    # scan could not reach.
    unread: frozenset[int] = frozenset()
    away: frozenset[int] = frozenset()
    # How many files of the folders are no longer there: nobody has to compare them (0.9.10).
    gone: int = 0
    # The compared folders that no scan has read whole: songs can be missing here.
    unscanned: int = 0
    # The tracks for which Plex keeps a value of its own.
    kept: frozenset[int] = frozenset()
    # The tracks whose album artist only Plex artist items can change.
    apart: frozenset[int] = frozenset()
    # The folders Plex scans first, for tracks it does not list.
    folders: int = 0
    # Whether tag updates are on, and what a blank tag does.
    sends: bool = True
    merges: bool = True
    blanks: str = "preserve_plex"
    # False: rows were taken out since, so the comparison can't be confirmed as it is.
    as_compared: bool = True
    # The rows are what an update left or sent, not a comparison: the track and what became of it.
    ended: bool = False
    # The songs of the scope. Two groups of them have no row in ``rows`` (their places in
    # ``songs``): those that Plex matches, and those that nobody compared yet.
    songs: ListedTracks = field(default_factory=ListedTracks, compare=False, repr=False)
    matching: Sequence[int] = ()
    trusted_matches: frozenset[int] = frozenset()
    waiting: Sequence[int] = ()
    # A comparison made in parts: where the next part's tracks begin, one place for each part.
    # The tracks of an album are all in one part.
    cuts: tuple[int, ...] = ()
    # The folders behind ``folders``: two parts can have one in common.
    scanned: frozenset[str] = frozenset()

    def places(self, chip: str) -> Sequence[int]:
        """The rows under a chip: a place in ``rows``, or below 0 a song without a row (``~place``
        is its place in ``songs``)."""

        found = self.chips.get(chip, ())
        songs = self.matching if chip == MATCHES else self.waiting if chip == UNREAD else ()
        return (*found, *map(invert, songs)) if songs else found

    def count(self, chip: str) -> int:
        songs = self.matching if chip == MATCHES else self.waiting if chip == UNREAD else ()
        return len(self.chips.get(chip, ())) + len(songs)

    def row(self, place: int) -> SyncRow:
        """The row at a place that ``places`` gave."""

        if place >= 0:
            return self.rows[place]
        song = self.songs[~place]
        matches = self.compared > 0 and _holds(self.matching, ~place)
        where = _beside(song.artist, song.album)
        if ~place in self.trusted_matches:
            where = _trusted_where(where)
        return SyncRow(
            "song",
            MATCHES if matches else UNREAD,
            (),
            song.title or _name(song.path),
            where,
            "",
            left_out=(msg.PLEX_SYNC_MATCHING if matches else msg.PLEX_SYNC_NOT_COMPARED)(),
            why=(msg.PLEX_SYNC_WHY_MATCHES if matches else msg.PLEX_SYNC_COMPARE_FIRST)(),
            path=song.path,
        )

    def words(self, place: int) -> tuple[str, str]:
        """The title and "artist · album" of a row, to search and to sort by."""

        if place >= 0:
            return self.rows[place].title, self.rows[place].where
        songs, at = self.songs, ~place
        return songs.title[at] or _name(songs.path[at]), _beside(songs.artist[at], songs.album[at])

    def same(self, place: int) -> Sequence[SyncRow]:
        """The rows of one file: they stand side by side. ``place`` is the place of one of them."""

        rows, tracks = self.rows, self.rows[place].tracks
        first = last = place
        while first > 0 and rows[first - 1].tracks == tracks:
            first -= 1
        while last + 1 < len(rows) and rows[last + 1].tracks == tracks:
            last += 1
        return rows[first : last + 1]

    def file(self, row: SyncRow) -> str:
        """The file that a row is about ("": several, or none)."""

        if row.path or not row.tracks or row.kind in {"split", "artist"}:
            return row.path
        return self.tracks[row.tracks[0]].path

    def about(self, songs: ListedTracks) -> SyncReview:
        """This comparison of all the ``songs`` that the page lists: those it says nothing of
        match. (The file of a song that is gone since has a row.)"""

        spoken = {self.tracks[track].path for row in self.rows for track in row.tracks}
        matching = [at for at, path in enumerate(songs.path) if path not in spoken]
        trusted = {t.path for t in self.tracks if t.item.get("trusted_tag_folder")}
        return replace(
            self,
            songs=songs,
            matching=matching,
            waiting=(),
            trusted_matches=frozenset(at for at in matching if songs.path[at] in trusted),
        )

    def plus(self, part: SyncReview, places: range) -> SyncReview:
        """This comparison with the next ``part`` of it, which compared the songs at ``places``.
        Of a track that Plex matches nothing is kept but its place: that is what makes room for
        a library of any size."""

        trusted = {t.path for t in part.tracks if t.item.get("trusted_tag_folder")}
        part = part._slim()
        spoken = {track.path for track in part.tracks}
        moved, first = part._moved(len(self.tracks)), len(self.rows)
        rows, added = _with_artists(self.rows, moved.rows)
        folders = self.scanned | part.scanned
        return replace(
            self,
            tracks=self.tracks + moved.tracks,
            rows=rows + added,
            chips=_chips_with(self.chips, added, first),
            sent=self.sent + moved.sent,
            changing=self.changing | moved.changing,
            merging={**self.merging, **moved.merging},
            linked={**self.linked, **moved.linked},
            joining={**self.joining, **moved.joining},
            beside={**self.beside, **moved.beside},
            bound={**self.bound, **moved.bound},
            untitled=self.untitled | moved.untitled,
            parts=self.parts + moved.parts,
            compared=self.compared + len(places),
            unread=self.unread | moved.unread,
            away=self.away | moved.away,
            gone=self.gone + part.gone,
            unscanned=self.unscanned + part.unscanned,
            kept=self.kept | moved.kept,
            apart=self.apart | moved.apart,
            folders=len(folders),
            scanned=folders,
            sends=part.sends,
            merges=part.merges,
            blanks=part.blanks,
            matching=[*self.matching, *(at for at in places if self.songs.path[at] not in spoken)],
            trusted_matches=self.trusted_matches.union(
                at for at in places if self.songs.path[at] in trusted
            ),
            waiting=range(places.stop, len(self.songs)),
            cuts=(*self.cuts, len(self.tracks) + len(moved.tracks)),
        )

    def _slim(self) -> SyncReview:
        """This comparison without the tracks that nothing is said of, and of the others only
        what the page shows or a second comparison asks for."""

        named = {track for row in self.rows for track in row.tracks}
        there = {*self.joining.values(), *self.beside.values()}
        named.update(track for tracks in there for track in tracks)
        kept = sorted(named)
        at = {track: place for place, track in enumerate(kept)}
        tracks = tuple(
            replace(
                track,
                item={key: track.item[key] for key in _ITEM if key in track.item},
                prior_values=track.prior_values
                or {
                    key: pair
                    for key, pair in _pairs(track.item.get("differences"))
                    if key in _FIELDS
                },
            )
            for track in (self.tracks[one] for one in kept)
        )
        return replace(self._moved_to(at.__getitem__), tracks=tracks)

    def _moved(self, by: int) -> SyncReview:
        """This comparison with its tracks ``by`` places further on."""

        return self._moved_to(by.__add__) if by else self

    def _moved_to(self, place: Callable[[int], int]) -> SyncReview:
        def moved(tracks: Iterable[int]) -> tuple[int, ...]:
            return tuple(map(place, tracks))

        def group(tracks: frozenset[int]) -> frozenset[int]:
            if tracks not in groups:
                groups[tracks] = frozenset(map(place, tracks))
            return groups[tracks]

        groups: dict[frozenset[int], frozenset[int]] = {}

        def moved_row(row: SyncRow) -> SyncRow:
            pause_for_gui()
            return replace(row, tracks=moved(row.tracks))

        rows = tuple(map(moved_row, self.rows))
        return replace(
            self,
            rows=rows,
            sent=tuple(row for row in rows if not row.left_out),
            changing=frozenset(map(place, self.changing)),
            merging={place(track): group(held) for track, held in self.merging.items()},
            linked={place(track): group(held) for track, held in self.linked.items()},
            joining={place(track): moved(there) for track, there in self.joining.items()},
            beside={place(track): moved(there) for track, there in self.beside.items()},
            bound={place(track): album for track, album in self.bound.items()},
            untitled=frozenset(map(place, self.untitled)),
            parts=tuple(
                (size, {place(track): album for track, album in tracks.items()})
                for size, tracks in self.parts
            ),
            unread=frozenset(map(place, self.unread)),
            away=frozenset(map(place, self.away)),
            kept=frozenset(map(place, self.kept)),
            apart=frozenset(map(place, self.apart)),
        )

    @property
    def read(self) -> int:
        """How many tracks were compared in full."""

        return max(0, self.compared - len(self.unread))

    @property
    def unanswered(self) -> int:
        """How many tracks, files and folders could not be compared in full."""

        return len(self.unread) + len(self.away) + self.unscanned + len(self.waiting)

    @property
    def proven(self) -> bool:
        """Whether everything was compared, and Plex keeps no other value: only then can a
        comparison without changes say that Plex matches."""

        return not (self.cancelled or self.unanswered or self.kept or self.apart)

    @property
    def changes_plex(self) -> bool:
        """Whether a sync would do anything: only then can Plex not match already."""

        return bool(self.changing) or self.folders > 0

    def together(self, tracks: Iterable[int]) -> frozenset[int]:
        """``tracks`` with every track that is ticked together with one of them."""

        found = frozenset(tracks)
        return found.union(*{self.linked[track] for track in found if track in self.linked})

    def albums(self, tracks: Collection[int]) -> int:
        """How many split albums ``tracks`` are of."""

        return len({self.merging[track] for track in tracks if track in self.merging})

    def parted(self, chosen: Collection[int]) -> int:
        """How many albums of Plex a sync of ``chosen`` takes apart: only some of their tracks
        move to another album."""

        apart = 0
        for size, tracks in self.parts:
            moving = [album for track, album in tracks.items() if track in chosen]
            apart += 0 < len(moving) < size or len(set(moving)) > 1
        return apart

    def joined(self, chosen: Collection[int]) -> frozenset[int]:
        """The other tracks of the albums that ``chosen`` tracks join or belong to: compared with
        them, so that the sync sees the whole album. Nothing is sent for them, also when they have
        a change of their own: another part sends that, or nobody ticked it."""

        there = (self.joining, self.beside)
        found = (albums[track] for albums in there for track in chosen if track in albums)
        return frozenset(track for tracks in set(found) for track in tracks).difference(chosen)

    def joined_album(self, track: int) -> str:
        """The album of Plex, by its key, that the row of ``track`` says it joins ("": none)."""

        held = {album_in_plex(self.tracks[one].item) for one in self.joining.get(track, ())}
        return held.pop() if len(held) == 1 else ""

    def without_joins(self, paths: Collection[str]) -> SyncReview:
        """This comparison with the tracks of ``paths`` joining no album."""

        if not paths:
            return self
        alone = {at for at, track in enumerate(self.tracks) if track.path in paths}

        def said(row: SyncRow) -> SyncRow:
            return replace(row, joins="") if row.joins and row.tracks[0] in alone else row

        rows = tuple(map(said, self.rows))
        return replace(
            self,
            rows=rows,
            sent=tuple(map(said, self.sent)),
            joining={track: there for track, there in self.joining.items() if track not in alone},
            unjoined=self.unjoined | frozenset(paths),
        )

    def excluding(self, omitted: Mapping[str, frozenset[str]]) -> SyncReview:
        """Apply the same field choices by file name after reordering or comparing a subset."""
        if not omitted:
            return self
        sent = tuple(
            row
            for row in self.sent
            if not any(row.chip in omitted.get(self.tracks[t].path, ()) for t in row.tracks)
        )
        return replace(
            self,
            sent=sent,
            omitted=omitted,
            changing=frozenset(t for row in sent for t in row.tracks),
        )

    def scan_neighbors(self, chosen: Collection[int]) -> frozenset[int]:
        """Songs with unticked fields under a discovery scan, including partly chosen songs."""
        folders = {
            PureWindowsPath(self.tracks[row.tracks[0]].path).parent
            for row in self.sent
            if row.chip == NEW and row.tracks[0] in chosen
        }
        if not folders:
            return frozenset()
        return frozenset(
            index
            for index, track in enumerate(self.tracks)
            if (track.path in self.omitted or index in self.apart)
            and any(parent in folders for parent in PureWindowsPath(track.path).parents)
        )

    def left_fields(self) -> dict[str, list[str]]:
        """{file: the fields that a sync leaves as they are} (``leave_out`` of the service): it
        neither sends them nor waits for them."""

        left = {self.tracks[track].path: ["album_artist"] for track in sorted(self.apart)}
        if self.omitted:
            for track in self.tracks:
                if "observer" in self.omitted.get(track.path, ()):
                    left[track.path] = [*sorted(_FIELDS), "album_merge"]
                    continue
                for key in sorted(self.omitted.get(track.path, ())):
                    if key in _FIELDS or key == SPLIT:
                        left.setdefault(track.path, []).append(
                            "album_merge" if key == SPLIT else key
                        )
        for path in sorted(self.unjoined):
            if "album_merge" not in left.setdefault(path, []):
                left[path].append("album_merge")
        return left

    def without(self, tracks: Collection[int]) -> SyncReview:
        """This review without the rows of ``tracks``: Plex matches them by now."""

        gone = frozenset(tracks)
        paths = {self.tracks[track].path for track in gone}
        found = [at for at, path in enumerate(self.songs.path) if path in paths] if paths else []
        rows = tuple(row for row in self.rows if not gone.issuperset(row.tracks))
        return replace(
            self,
            rows=rows,
            chips=_by_chip(rows),
            sent=tuple(row for row in rows if not row.left_out),
            changing=self.changing - gone,
            unread=self.unread - gone,
            kept=self.kept - gone,
            apart=self.apart - gone,
            merging={track: held for track, held in self.merging.items() if track not in gone},
            linked=_linked({held - gone for held in self.linked.values() if len(held - gone) > 1}),
            parts=tuple(
                (
                    size - len(gone.intersection(tracks)),
                    {track: album for track, album in tracks.items() if track not in gone},
                )
                for size, tracks in self.parts
            ),
            matching=sorted({*self.matching, *found}) if found else self.matching,
            as_compared=False,
        )

    def recheck(
        self, chosen: Collection[int], fresh: SyncReview, begun: Collection[int] = ()
    ) -> Recheck:
        """``fresh`` is a new comparison with the ``chosen`` tracks: what to ask the person
        about, and which of the tracks have changes that this review did not show.

        One difference is no change: a track that was not found in Plex may be found now; its own
        values were always going to be sent. A change that is gone only because its cover or its
        file could not be read again says nothing: the track is unread. Nor does a file that the
        last scan could not reach (0.9.10: it counted as a match). Of a ``begun`` track Plex has
        a part of the changes already."""

        fresh = fresh.excluding(self._aside(chosen, fresh))
        was, now = _said(self, chosen), _said(fresh)
        changed: set[int] = set()
        matched: set[int] = set()
        unread: set[int] = set()
        away: set[int] = set()
        unnamed: list[str] = []
        ours = {self.tracks[index].path for index in begun}
        # The songs of named albums, and the part that compared each: its own row could not name
        # an album that another part compared, so that is no news.
        there_then = {self.tracks[one].path: one for one in (*self.joined(chosen), *chosen)}
        at = {track.path: index for index, track in enumerate(fresh.tracks)}
        for index in chosen:
            path = self.tracks[index].path
            before, after = was.get(path, {}), now.pop(path, {})
            if path in at and at[path] in fresh.away:
                away.add(index)
                continue
            if path not in at or (at[path] in fresh.unread and after.keys() < before.keys()):
                unread.add(index)
                continue
            original, current = self.tracks[index], fresh.tracks[at[path]]
            if not original.source_digest or not current.source_digest:
                unread.add(index)
                continue
            if (
                original.source_digest != current.source_digest
                or (
                    original.item.get("rating_key")
                    and original.item["rating_key"] != current.item.get("rating_key")
                )
                or (
                    any(row.chip == "artwork" for row in before.values())
                    and album_in_plex(original.item) != album_in_plex(current.item)
                )
            ):
                changed.add(index)
                continue
            if not after and before and at[path] not in fresh.kept | fresh.apart:
                if current.item.get("status") == "synchronized":
                    matched.add(index)
                else:
                    unread.add(index)
                continue
            found = any(row.kind == "new" for row in before.values()) and not any(
                row.kind == "new" for row in after.values()
            )
            joins, named = fresh.joined_album(at[path]), self.joined_album(index)
            news = joins != "" and joins != named
            if news and not named:
                there = {fresh.tracks[one].path for one in fresh.joining[at[path]]} - ours
                news = not all(
                    (then := there_then.get(one)) is not None
                    and bisect_right(self.cuts, then) != bisect_right(self.cuts, index)
                    and album_in_plex(self.tracks[then].item) == joins
                    for one in there
                )
            if any(
                news and row.joins != ""
                if key in before
                else not (
                    found
                    and row.kind == "field"
                    and row.chip != "artwork"
                    and _expected_field(current, row.chip)
                )
                for key, row in after.items()
            ) or not (found or index in begun or before.keys() <= after.keys()):
                changed.add(index)
            elif joins not in {"", named}:
                # A merge has no Undo: only the row of this very song can allow it, with the
                # album that the row meant.
                unnamed.append(path)
        # A confirmed merge must still have every member, even if only one changed.
        for row in self.sent:
            if row.kind == "split" and not changed.isdisjoint(row.tracks):
                changed.update(row.tracks)
        left = self.together(changed).intersection(chosen)
        silent = self.together(unread | away).intersection(chosen) - left
        return Recheck(
            fresh.without_joins(unnamed),
            left,
            matched=frozenset(matched) - left - silent,
            unread=silent,
            away=silent.intersection(away),
            unlisted=len(now),
        )

    def _aside(self, chosen: Collection[int], fresh: SyncReview) -> Mapping[str, frozenset[str]]:
        """What an update leaves as it is: the changes without a tick, and those that the songs
        of a joined album have got since. They are only compared along, and nobody saw them."""

        along = {self.tracks[track].path for track in self.joined(chosen)}
        aside = {path: set(chips) for path, chips in self.omitted.items()}
        # A scan can include a song dropped on the previous pass, or one whose own
        # turn is later. Keep all its fields read-only for this comparison alone.
        for track in self.scan_neighbors(chosen).difference(chosen):
            aside.setdefault(self.tracks[track].path, set()).add("observer")
        for row in fresh.sent:
            for track in row.tracks:
                excluded = aside.get(fresh.tracks[track].path)
                if excluded and "observer" in excluded:
                    excluded.add(row.chip)
        for row in fresh.sent if along else ():
            if row.kind in {"field", "cover"}:
                for track in row.tracks:
                    if (path := fresh.tracks[track].path) in along:
                        aside.setdefault(path, set()).add(row.chip)
        return {path: frozenset(chips) for path, chips in aside.items()}

    def changes(self, chosen: Collection[int]) -> tuple[SyncRow, ...]:
        """The changes that a sync of the ``chosen`` tracks sends."""

        if len(chosen) >= len(self.changing):  # only a changing track can be ticked
            return self.sent
        return tuple(row for row in self.sent if any(track in chosen for track in row.tracks))


def _with_artists(
    rows: tuple[SyncRow, ...], more: tuple[SyncRow, ...]
) -> tuple[tuple[SyncRow, ...], tuple[SyncRow, ...]]:
    """Both lists, with one row for an artist whose tracks are in several parts."""

    if not any(row.kind == "artist" for row in more):
        return rows, more
    known = {(row.title, row.plex_value): at for at, row in enumerate(rows) if row.kind == "artist"}
    held, added = list(rows), []
    for row in more:
        at = known.get((row.title, row.plex_value)) if row.kind == "artist" else None
        if at is None:
            added.append(row)
        else:
            tracks = held[at].tracks + row.tracks
            held[at] = replace(held[at], tracks=tracks, where=msg.PLEX_SYNC_TRACKS(n=len(tracks)))
    return tuple(held), tuple(added)


def _chips_with(
    chips: Mapping[str, tuple[int, ...]], rows: Sequence[SyncRow], first: int
) -> dict[str, tuple[int, ...]]:
    """``chips`` with more ``rows``, which stand from ``first`` on."""

    more = _by_chip(rows)
    keys = [key for key in CHIPS if key in chips or key in more]
    keys += [key for key in {**chips, **more} if key not in CHIPS]
    return {key: chips.get(key, ()) + tuple(first + at for at in more.get(key, ())) for key in keys}


def _expected_field(track: SyncTrack, field_name: str) -> bool:
    """A newly listed item may only take the file values already confirmed."""
    expected = track.item.get("expected")
    difference = (track.item.get("differences") or {}).get(field_name)
    return (
        isinstance(expected, Mapping)
        and field_name in expected
        and isinstance(difference, (tuple, list))
        and len(difference) == 2
        and difference[0] == expected[field_name]
    )


def _said(
    review: SyncReview, tracks: Collection[int] | None = None
) -> dict[str, dict[tuple[object, ...], SyncRow]]:
    """{file: what is sent for it}, in a form that two comparisons share."""

    said: dict[str, dict[tuple[object, ...], SyncRow]] = {}
    for row in review.sent:
        if tracks is not None and not any(track in tracks for track in row.tracks):
            continue
        key: tuple[object, ...]
        if row.kind == "split":  # its tracks, and the album of Plex that each of them is in
            held = (review.tracks[track] for track in row.tracks)
            parts = sorted((one.path, _text(one.item.get("artwork_rating_key"))) for one in held)
            key = (row.kind, row.title, row.plex_value, *parts)
        else:
            key = (row.kind, row.label, row.file_value, row.plex_value, row.after)
        for track in row.tracks:
            said.setdefault(review.tracks[track].path, {})[key] = row
    return said


def _text(value: object) -> str:
    return value.strip() if type(value) is str else "" if value is None else str(value).strip()


def _shown(value: object) -> str:
    return _text(value) or msg.TOOL_PAGE_EMPTY_VALUE()


def plex_field_value(key: str, value: object) -> str:
    """Use the same wording for a verified change as in the original comparison."""
    return _cover(value, _PLEX_COVERS) if key == "artwork" else _shown(value)


def _place(field_name: object) -> int:
    """Where a field stands in a track's rows: the known ones first."""

    return _ORDER.get(str(field_name), len(_ORDER))


def _name(path: str) -> str:
    return PureWindowsPath(path).name or path


def _trusted_where(where: str) -> str:
    return f"{where} · {trust.FOLDER_TRUST_LIBRARY()}" if where else trust.FOLDER_TRUST_LIBRARY()


def _beside(artist: str, album: str) -> str:
    """ "artist · album", or the one of them that there is."""

    return f"{artist} · {album}" if artist and album else artist or album


def _holds(places: Sequence[int], place: int) -> bool:
    """Whether ``places`` (in order) has this one."""

    at = bisect_left(places, place)
    return at < len(places) and places[at] == place


def _words(item: Mapping[str, Any]) -> tuple[str, str]:
    """A track's title and "artist · album"; its file name while it has no title."""

    path = _text(item.get("source_path"))
    tags = item.get("expected")
    if not isinstance(tags, dict):
        return _name(path) or msg.SYNC_DIALOG_UNKNOWN(), ""
    title = _text(tags.get("title")) or _name(path) or msg.SYNC_DIALOG_UNKNOWN()
    return title, _beside(_text(tags.get("artist")), _text(tags.get("album")))


class _Rows:
    """Collects the rows of one comparison."""

    def __init__(self, scope: Mapping[str, Any], apart: Collection[str] = ()) -> None:
        self.apart = frozenset(apart)  # files whose album artist waits for Plex artist items
        self.sends = scope.get("refresh_metadata") is not False
        self.blanks = _text(scope.get("empty_field_policy")) or "preserve_plex"
        self.tracks: list[SyncTrack] = []
        self.rows: list[SyncRow] = []
        self.at: dict[str, int] = {}
        self.sources = {_text(one.get("path")): one for one in _mappings(scope.get("sources"))}
        self.gone = 0  # files of the folders that are no longer there
        # Said once: a comparison can have 100,000 rows with the same words.
        self._labels = {key: message() for key, message in _FIELDS.items()}
        self._why_field = msg.PLEX_SYNC_WHY_FIELD() if self.sends else msg.PLEX_SYNC_WHY_OFF()
        self._why_album = msg.PLEX_SYNC_WHY_ALBUM()
        self._cover_after = msg.PLEX_SYNC_COVER_AFTER()
        self._left_out = "" if self.sends else msg.PLEX_SYNC_KEPT_OFF()

    def track(self, path: str, item: Mapping[str, Any] | None = None) -> int:
        """The index of the track at ``path`` (added when the comparison did not name it)."""

        if (known := self.at.get(path)) is not None:
            return known
        title, where = _words(item or {"source_path": path})
        if item and item.get("trusted_tag_folder"):
            where = _trusted_where(where)
        expected = item.get("expected") if item else None
        digest = (
            plan_digest((self.sources.get(path), expected))
            if isinstance(expected, Mapping) and (not self.sources or path in self.sources)
            else ""
        )
        self.tracks.append(SyncTrack(path, title, where, item or {}, source_digest=digest))
        self.at[path] = len(self.tracks) - 1
        return self.at[path]

    def compared(self, item: Mapping[str, Any]) -> None:
        """The rows of one compared track."""

        index = self.track(_text(item.get("source_path")), item)
        track = self.tracks[index]
        if item.get("status") == "not_in_plex":
            found = _text(item.get("plex_match"))
            why = {"several": msg.PLEX_SYNC_WHY_SEVERAL, "other_path": msg.PLEX_SYNC_WHY_OTHER}
            self.rows.append(
                SyncRow(
                    "new",
                    NEW,
                    (index,),
                    track.title,
                    track.where,
                    msg.PLEX_SYNC_NEW(),
                    "",
                    _NEW_IN_PLEX.get(found, msg.PLEX_SYNC_NEW_PLEX)(),
                    msg.PLEX_SYNC_NEW_AFTER() if self.sends else msg.PLEX_SYNC_NEW_AFTER_SCAN(),
                    why=why.get(found, msg.PLEX_SYNC_WHY_NEW)(),
                )
            )
            return
        differences = item.get("differences")
        differences = differences if isinstance(differences, dict) else {}
        for key in sorted(differences, key=_place) if len(differences) > 1 else differences:
            if key == "album_artist" and track.path in self.apart:
                continue  # said once for its artist
            values = differences[key]
            if isinstance(values, (list, tuple)) and len(values) == 2:
                if key == "album" and track.path in self.apart:
                    reason = msg.PLEX_SYNC_ALBUM_WAITS()
                    self.rows.append(
                        replace(
                            self._kept(index, key, values[1], reason),
                            file_value=_shown(values[0]),
                            why=reason,
                        )
                    )
                    continue
                row = self._field(index, str(key), values[0], values[1], item)
                if item.get("trusted_tag_folder"):
                    row = replace(row, why=f"{trust.FOLDER_TRUST_SYNC()} {row.why}")
                self.rows.append(row)
        kept = item.get("preserved_plex_fields")
        if _gaps(item).get("tags") in {"unreadable", "not_scanned"}:
            kept = None  # nobody knows yet whether the file's tags are blank
        for key, value in kept.items() if isinstance(kept, Mapping) else ():
            if key not in differences:
                self.rows.append(self._kept(index, str(key), value, msg.PLEX_SYNC_KEPT_BLANK()))
        for key, values in _pairs(item.get("left_in_plex")):
            self.rows.append(
                replace(
                    self._kept(index, key, values[1], msg.PLEX_SYNC_KEPT_UNDECIDED()),
                    file_value=_shown(values[0]),
                    why=msg.PLEX_SYNC_WHY_UNDECIDED(),
                )
            )
        if isinstance(said := item.get("album_cover"), Mapping):
            self.rows.append(self._other_cover(index, said))

    def _label(self, key: str) -> str:
        return self._labels.get(key) or key.replace("_", " ").capitalize()

    def _field(
        self, index: int, key: str, file_value: object, plex_value: object, item: Mapping[str, Any]
    ) -> SyncRow:
        """A field whose value in the file is not the one in Plex."""

        suggested = item.get("plex_import_suggestions")
        cover = key == "artwork"
        in_file = _text(file_value)
        blank = not in_file or (cover and in_file == "missing")
        policy = item.get("empty_field_policy", self.blanks)
        clears = blank and policy == "clear_plex" and key in {"album", "date"}
        if key in {"album", "album_artist"} and item.get("trusted_album_held"):
            return replace(
                self._kept(index, key, plex_value, trust.FOLDER_TRUST_PAIR()),
                file_value=_shown(file_value),
                why=trust.FOLDER_TRUST_PAIR(),
            )
        if (isinstance(suggested, dict) and key in suggested) or (blank and not clears):
            return self._kept(index, key, plex_value, msg.PLEX_SYNC_KEPT_BLANK())
        track = self.tracks[index]
        shown = _cover(file_value, _FILE_COVERS) if cover else _shown(file_value)
        return SyncRow(
            "field",
            key if self.sends else KEPT,
            (index,),
            track.title,
            track.where,
            self._label(key),
            shown,
            plex_field_value(key, plex_value),
            self._cover_after if cover else shown,
            album=_text((item.get("expected") or {}).get("album")) if cover else "",
            left_out=self._left_out,
            why=(
                msg.PLEX_SYNC_WHY_COVER()
                if cover and self.sends
                else msg.PLEX_SYNC_WHY_CLEAR()
                if clears and self.sends
                else self._why_album
                if key in {"album", "album_artist"} and self.sends
                else self._why_field
            ),
        )

    def _kept(self, index: int, key: str, plex_value: object, reason: str) -> SyncRow:
        """A blank tag: Plex keeps its value."""

        track = self.tracks[index]
        cover = key == "artwork"
        return SyncRow(
            "field",
            KEPT,
            (index,),
            track.title,
            track.where,
            self._label(key),
            msg.PLEX_SYNC_COVER_NONE() if cover else msg.TOOL_PAGE_EMPTY_VALUE(),
            plex_field_value(key, plex_value),
            left_out=reason,
            why=msg.PLEX_SYNC_WHY_KEPT(),
        )

    def _other_cover(self, index: int, said: Mapping[str, Any]) -> SyncRow:
        """A file whose album has another cover (``automation/plex_album_covers``)."""

        track = self.tracks[index]
        why = _ALBUM_COVERS.get(_text(said.get("chosen_by")))
        if said.get("chosen_by") == "trusted_conflict":
            return SyncRow(
                "cover",
                KEPT,
                (index,),
                track.title,
                track.where,
                self._label("artwork"),
                msg.PLEX_SYNC_OTHER_COVER(),
                msg.PLEX_SYNC_ALBUM_COVER(),
                left_out=msg.PLEX_SYNC_ONE_COVER(),
                why=trust.FOLDER_TRUST_CONFLICT(),
            )
        most = {"n": said.get("files_with_the_cover") or 0, "total": said.get("files") or 0}
        return SyncRow(
            "cover",
            OTHER_COVER,
            (index,),
            track.title,
            track.where,
            self._label("artwork"),
            msg.PLEX_SYNC_OTHER_COVER(),
            msg.PLEX_SYNC_ALBUM_COVER(),
            left_out=msg.PLEX_SYNC_ONE_COVER(),
            why=msg.PLEX_SYNC_WHY_COVER_MOST(**most) if why is None else why(),
        )

    def join_albums(self, joining: Mapping[int, Joined]) -> None:
        """Say which album already in Plex the moving tracks join. Only these words allow it."""

        if not joining:
            return
        words = {"": ""}  # several albums of this name: it joins none of them
        for place, row in enumerate(self.rows):
            if row.chip in {"album", "album_artist"} and (there := joining.get(row.tracks[0])):
                if there.album not in words:
                    tags = expected_tags(self.tracks[there.songs[0]].item)
                    words[there.album] = msg.PLEX_SYNC_JOINS(album=_text(tags.get("album")))
                self.rows[place] = replace(row, joins=words[there.album])

    def split_album(self, merge: Mapping[str, Any]) -> None:
        """An album that Plex shows several times and the sync merges."""

        paths = merge.get("paths")
        tracks = tuple(self.track(_text(path)) for path in paths or ())
        count = merge.get("plex_album_count")
        count = count if isinstance(count, int) else 0
        self.rows.append(
            SyncRow(
                "split",
                SPLIT,
                tracks,
                _shown(merge.get("album")),
                " · ".join(
                    part
                    for part in (
                        _text(merge.get("album_artist")),
                        msg.PLEX_SYNC_TRACKS(n=len(tracks)),
                    )
                    if part
                ),
                msg.PLEX_SYNC_SPLIT(),
                msg.PLEX_SYNC_SPLIT_ONE(),
                msg.PLEX_SYNC_SPLIT_MANY(n=count),
                msg.PLEX_SYNC_SPLIT_ONE(),
                why=msg.PLEX_SYNC_WHY_SPLIT(n=count),
            )
        )

    def artist_item(self, change: Mapping[str, Any]) -> None:
        """An artist that Plex shows under a name of its own: one row for all its tracks."""

        tracks = tuple(self.track(_text(path)) for path in change.get("paths") or ())
        if tracks:
            self.rows.append(
                SyncRow(
                    "artist",
                    ARTIST_ITEM,
                    tracks,
                    _shown(change.get("expected_album_artist")),
                    msg.PLEX_SYNC_TRACKS(n=len(tracks)),
                    msg.PLEX_SYNC_ARTIST_ITEM(),
                    _shown(change.get("expected_album_artist")),
                    _shown(change.get("plex_artist")),
                    after=_shown(change.get("expected_album_artist")),
                    left_out=msg.PLEX_SYNC_APART(),
                    why=msg.PLEX_SYNC_WHY_APART(),
                )
            )

    def unread(self, gap: Mapping[str, Any]) -> None:
        """The tracks (or folders) that could not be compared, for one reason. A file of the
        folders that is no longer there is only counted."""

        label, short, why = _unread_words(gap)
        for path in map(_text, gap.get("paths") or ()):
            if gap.get("reason") == "not_found" and path not in self.at:
                self.gone += 1
                continue
            index = self.track(path)
            track = self.tracks[index]
            if gap.get("check") == "folder":
                self.tracks[index] = track = replace(track, where=track.path, is_file=False)
            self.rows.append(
                SyncRow(
                    "unread",
                    UNREAD,
                    (index,),
                    track.title,
                    track.where,
                    label,
                    left_out=short,
                    why=why,
                )
            )


def _unread_words(gap: Mapping[str, Any]) -> tuple[str, str, str]:
    """The field, the reason in a few words, and in full. A reason that this version has no words
    for keeps the service's own."""

    words = _UNREAD.get((_text(gap.get("check")), _text(gap.get("reason"))))
    if words is None:
        return msg.PLEX_SYNC_TAGS(), msg.PLEX_SYNC_UNREAD(), _text(gap.get("message"))
    label, short, why = words
    return label(), short(), why()


def _gaps(item: Mapping[str, Any]) -> Mapping[str, Any]:
    gaps = item.get("not_compared")
    return gaps if isinstance(gaps, Mapping) else {}


def _pairs(value: object) -> Iterable[tuple[str, tuple[object, object]]]:
    for key, pair in value.items() if isinstance(value, Mapping) else ():
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            yield str(key), (pair[0], pair[1])


def _cover(value: object, words: Mapping[str, Any]) -> str:
    message = words.get(_text(value))
    return str(message()) if message is not None else _shown(value)


def _mappings(value: object) -> Iterable[Mapping[str, Any]]:
    items = value if isinstance(value, list | tuple) else ()
    return (item for item in items if isinstance(item, Mapping))


def _by_chip(rows: Sequence[SyncRow]) -> dict[str, tuple[int, ...]]:
    held: dict[str, list[int]] = {}
    for index, row in enumerate(rows):
        held.setdefault(row.chip, []).append(index)
    chips = {ALL: tuple(index for index, row in enumerate(rows) if row.chip not in STAYS)}
    order = [key for key in CHIPS if key in held]
    order += [key for key in held if key not in CHIPS]
    return chips | {key: tuple(held[key]) for key in order}


class _Albums:
    """What a sync does to whole albums in Plex: a new album or album artist moves the track to
    another album there, and a cover is one for the whole album."""

    def __init__(self, tracks: Sequence[SyncTrack], rows: Sequence[SyncRow], merges: bool) -> None:
        self._items = [track.item for track in tracks]
        # {track: the album it moves to}
        self.moving = {
            row.tracks[0]: release_of(self._items[row.tracks[0]])
            for row in rows
            if row.chip in {"album", "album_artist"}
        }
        # {track that Plex does not list yet: the album it gets}
        self.arriving = {
            row.tracks[0]: release_of(self._items[row.tracks[0]])
            for row in rows
            if row.kind == "new"
        }
        bound = self.moving | self.arriving
        found = album_joins(self._items, bound) if merges and bound else {}
        # {track: the album already in Plex that it joins}
        self.joins = {track: album for track, album in found.items() if track in self.moving}
        self.beside = {
            track: album.songs for track, album in found.items() if track in self.arriving
        }

    def untitled(self) -> frozenset[int]:
        return frozenset(track for track in self.moving if untitled_in_plex(self._items[track]))

    def bound(self) -> dict[int, tuple[str, str]]:
        """{track: the artist and album that it gets}, in the words of its file."""

        tags = {track: expected_tags(self._items[track]) for track in self.moving | self.arriving}
        return {
            track: (_text(said.get("album_artist")), _text(said.get("album")))
            for track, said in tags.items()
        }

    def covers(self, rows: Sequence[SyncRow]) -> list[frozenset[int]]:
        """Only tracks on the same confirmed album share a cover decision."""

        groups: dict[str, set[int]] = {}
        for row in rows:
            if row.chip == "artwork":
                index = row.tracks[0]
                if album := album_in_plex(self._items[index]):
                    groups.setdefault(album, set()).add(index)
        return [frozenset(group) for group in groups.values() if len(group) > 1]

    def parts(self) -> tuple[tuple[int, Mapping[int, tuple[str, str]]], ...]:
        """For each album of Plex that tracks leave: how many tracks it has, and which go where."""

        leaving: dict[str, dict[int, tuple[str, str]]] = {}
        for index, album in self.moving.items():
            if held := album_in_plex(self._items[index]):
                leaving.setdefault(held, {})[index] = album
        if not leaving:
            return ()
        sizes = Counter(held for item in self._items if (held := album_in_plex(item)) in leaving)
        return tuple((sizes[held], tracks) for held, tracks in leaving.items())


def _linked(groups: Iterable[frozenset[int]]) -> dict[int, frozenset[int]]:
    """{track: every track that is ticked with it}: groups that share a track are one."""

    held: dict[int, frozenset[int]] = {}
    for group in groups:
        joined = group.union(*(held[track] for track in group if track in held))
        held.update(dict.fromkeys(joined, joined))
    return held


def sync_review(result: Mapping[str, Any]) -> SyncReview:
    """Every row of a comparison (``plex.sync.preview`` or ``plex.folder_sync.preview``)."""

    if result.get("cancelled"):
        return SyncReview(cancelled=True, as_compared=False)
    scope = result.get("preview")
    scope = scope if isinstance(scope, Mapping) else {}
    # Before 0.9.10 the service named only the artists that it checks after the update.
    named = result.get("plex_artist_changes", result.get("artist_container_checks"))
    artists = tuple(_mappings(named))
    found = _Rows(scope, {_text(path) for one in artists for path in one.get("paths") or ()})
    for item in _mappings(scope.get("comparisons")):
        found.compared(item)
        pause_for_gui()
    # An omitted flag is the service's default; only an explicit False forbids merges.
    merges = scope.get("merge_album_splits") is not False
    albums = _Albums(found.tracks, found.rows, merges)
    found.join_albums(albums.joins)
    for merge in _mappings(result.get("album_split_merges")):
        found.split_album(merge)
    for change in artists:
        found.artist_item(change)
    in_scope = len(found.tracks)
    for gap in _mappings(result.get("not_compared")):
        found.unread(gap)
    unread = {row.tracks[0] for row in found.rows if row.kind == "unread"}
    folders_unread = {
        found.at[_text(path)]
        for gap in _mappings(result.get("not_compared"))
        if gap.get("check") == "folder"
        for path in gap.get("paths") or ()
    }
    sent = tuple(row for row in found.rows if not row.left_out)
    merging = {
        track: album
        for row in sent
        if row.kind == "split"
        for album in (frozenset(row.tracks),)
        for track in album
    }
    sources, folders = scope.get("sources"), scope.get("target_directories")
    return SyncReview(
        tracks=tuple(found.tracks),
        rows=tuple(found.rows),
        chips=_by_chip(found.rows),
        sent=sent,
        changing=frozenset(track for row in sent for track in row.tracks),
        merging=merging,
        linked=_linked(albums.covers(sent)),
        joining={track: joined.songs for track, joined in albums.joins.items()},
        beside=albums.beside,
        bound=albums.bound(),
        untitled=albums.untitled(),
        parts=albums.parts(),
        compared=len(sources) if isinstance(sources, list) else in_scope,
        unread=frozenset(track for track in unread if track < in_scope),
        away=frozenset(track for track in unread if track >= in_scope) - folders_unread,
        gone=found.gone,
        unscanned=len(folders_unread),
        kept=frozenset(track for row in found.rows if row.chip == KEPT for track in row.tracks),
        apart=frozenset(
            track for row in found.rows if row.chip == ARTIST_ITEM for track in row.tracks
        ),
        folders=len(folders) if isinstance(folders, list) else 0,
        scanned=frozenset(map(_text, folders)) if isinstance(folders, list) else frozenset(),
        sends=found.sends,
        merges=merges,
        blanks=found.blanks,
    )


def not_compared_yet(songs: ListedTracks, gaps: Iterable[Mapping[str, Any]] = ()) -> SyncReview:
    """The songs of a scope before any comparison, with what the scan already says of its folders
    (``gaps``, as ``not_compared`` names them)."""

    before = sync_review({"not_compared": list(gaps)})
    return replace(before, compared=0, songs=songs, waiting=range(len(songs)))


def found_text(review: SyncReview, *, chosen: int = 0) -> str:
    """The headline: what a sync would change, and how much was not compared. "Plex already
    matches" only when it would do nothing at all and everything was compared."""

    if review.cancelled:
        return msg.PLEX_SYNC_CANCELLED()
    if review.changing:
        found = (
            msg.PLEX_SYNC_FOUND(n=chosen)
            if chosen
            else msg.PLEX_SYNC_FOUND_IN(
                changes=msg.PLEX_SYNC_CHANGES(n=len(review.sent)),
                tracks=msg.PLEX_SYNC_TRACKS(n=len(review.changing)),
            )
        )
        return f"{found}. {unread_text(review)}" if review.unanswered else found
    if review.folders:
        scans = msg.PLEX_SYNC_SCANS_ONLY if review.proven else msg.PLEX_SYNC_SCANS_PART
        found = scans(n=review.folders)
    elif not review.sends and review.kept:
        found = msg.PLEX_SYNC_NOTHING_SENT()
    elif review.proven:
        found = msg.PLEX_SYNC_MATCHES(n=review.compared)
    elif review.kept:
        found = msg.PLEX_SYNC_NOTHING_KEPT(n=len(review.kept))
    elif review.apart:
        found = msg.PLEX_SYNC_NOTHING_LEFT()
    else:
        found = msg.PLEX_SYNC_MATCHES_PART(n=review.read) if review.read else ""
    if review.kept and review.sends and review.folders:
        found += " " + msg.PLEX_SYNC_KEEPS(n=len(review.kept))
    return f"{found} {unread_text(review)}".strip()


def beside_text(review: SyncReview) -> str:
    """What the comparison names beside the changes: the artists that need Plex artist items, and
    the files with another cover than their album ("": none)."""

    counts = (
        (ARTIST_ITEM, msg.PLEX_SYNC_APART_N),
        (OTHER_COVER, msg.PLEX_SYNC_OTHER_COVERS_N),
    )
    return " ".join(
        message(n=len(rows)) for chip, message in counts if (rows := review.chips.get(chip))
    )


def unread_text(review: SyncReview) -> str:
    """How many tracks, files and folders could not be compared ("": none), and how many a
    comparison that was stopped did not come to."""

    said = _unread_counts(len(review.unread), len(review.away), review.unscanned)
    rest = msg.PLEX_SYNC_REST_N(n=len(review.waiting)) if review.waiting else ""
    return " ".join(filter(None, (rest, said)))


def _unread_counts(tracks: int, away: int, folders: int) -> str:
    counts = (
        (tracks, msg.PLEX_SYNC_NOT_COMPARED_N),
        (away, msg.PLEX_SYNC_AWAY_N),
        (folders, msg.PLEX_SYNC_UNSCANNED_N),
    )
    return " ".join(message(n=count) for count, message in counts if count)


def left_out_text(review: SyncReview, left: Mapping[int, Left]) -> str:
    """How many tracks and split albums an update leaves out, and why ("": none)."""

    changed = frozenset(track for track, why in left.items() if why is Left.CHANGED)
    albums = review.albums(changed)
    others = sum(track not in review.merging for track in changed)
    parts = [msg.PLEX_SYNC_LEFT_TRACKS(n=others)] if others else []
    whys = Counter(left.values())
    if whys[Left.UNREAD]:
        parts.append(msg.PLEX_SYNC_LEFT_UNREAD(n=whys[Left.UNREAD]))
    if whys[Left.AWAY]:
        parts.append(msg.PLEX_SYNC_LEFT_AWAY(n=whys[Left.AWAY]))
    if whys[Left.UNCONFIRMED]:
        parts.append(msg.PLEX_SYNC_LIST_UNSTABLE())
    if albums:
        parts.append(msg.PLEX_SYNC_LEFT_ALBUMS(n=albums))
    return " ".join(parts)


class SplitAlbums(NamedTuple):
    """What became of the albums that Plex split because an update moved their songs."""

    together: int  # BeatNeat put them back together
    # {album artist, album: its files}, for the ones that are still in pieces ...
    pieces: Mapping[tuple[str, str, str], frozenset[str]]
    # ... and for the songs that are not in the album that their rows named.
    apart: Mapping[tuple[str, str], frozenset[str]]
    # The ones of both that a new comparison offers no merge for: their dates are not one.
    dated: frozenset[tuple[str, ...]] = frozenset()

    @property
    def paths(self) -> frozenset[str]:
        return frozenset[str]().union(*self.pieces.values(), *self.apart.values())

    def text(self) -> str:
        counts = [(self.together, msg.PLEX_SYNC_TOGETHER)]
        for dated in (False, True):
            words = msg.PLEX_SYNC_IN_PIECES_DATES if dated else msg.PLEX_SYNC_IN_PIECES
            counts.append((sum((album in self.dated) is dated for album in self.pieces), words))
        for dated in (False, True):
            words = msg.PLEX_SYNC_OWN_ALBUM_DATE if dated else msg.PLEX_SYNC_OWN_ALBUM
            songs = (one for name, one in self.apart.items() if (name in self.dated) is dated)
            counts.append((sum(map(len, songs)), words))
        return " ".join(message(n=count) for count, message in counts if count)

    def reasons(self) -> list[tuple[tuple[str, str], str]]:
        """``((album artist, album), why it needs the person)``, for each album."""

        pieces = (msg.PLEX_SYNC_IN_PIECES, msg.PLEX_SYNC_IN_PIECES_DATES)
        alone = (msg.PLEX_SYNC_OWN_ALBUM, msg.PLEX_SYNC_OWN_ALBUM_DATE)
        return [
            *((album[:2], pieces[album in self.dated](n=1)) for album in self.pieces),
            *((name, alone[name in self.dated](n=len(one))) for name, one in self.apart.items()),
        ]


def split_albums(result: Mapping[str, Any]) -> SplitAlbums:
    """What an update says of the albums that it took apart, also in several parts or runs.

    Each of them only knows its own songs. An album that two of them name is one again only if
    Plex, read back after the last of them, shows all of its songs in one album."""

    def release(item: Mapping[str, Any]) -> tuple[str, str]:
        tags = item.get("release")
        tags = tags if isinstance(tags, Mapping) else {}
        return _text(tags.get("album_artist")), _text(tags.get("album"))

    named: dict[tuple[str, str, str], list[Mapping[str, Any]]] = {}
    for item in _mappings(result.get("album_splits")):
        named.setdefault((*release(item), _text(item.get("album_rating_key"))), []).append(item)
    alone: dict[str, tuple[str, str]] = {}
    for item in _mappings(result.get("songs_apart")):
        album = (*release(item), _text(item.get("album_rating_key")))
        if album in named:  # a song of an album that is in pieces
            named[album].append({**item, "source_paths": [item.get("path")]})
        else:
            alone[_text(item.get("path"))] = album[:2]
    now = _albums_now(result) if any(len(items) > 1 for items in named.values()) else {}
    pieces: dict[tuple[str, str, str], frozenset[str]] = {}
    for album, items in named.items():
        paths = frozenset(_text(path) for item in items for path in item.get("source_paths") or ())
        whole = items[0].get("together") is True
        if len(items) > 1:
            held = {now.get(path, "") for path in paths}
            whole = len(held) == 1 and "" not in held
        if not whole:
            pieces[album] = paths
    apart: dict[tuple[str, str], set[str]] = {}
    for path, name in alone.items():
        apart.setdefault(name, set()).add(path)
    dated: set[tuple[str, ...]] = {
        album for album in pieces if any(item.get("needs_one_date") for item in named[album])
    }
    dated.update(
        name
        for item in _mappings(result.get("songs_apart"))
        if item.get("needs_one_date") and (name := release(item)) in apart
    )
    return SplitAlbums(
        len(named) - len(pieces),
        pieces,
        {album: frozenset(paths) for album, paths in apart.items()},
        frozenset(dated),
    )


def _albums_now(result: Mapping[str, Any]) -> dict[str, str]:
    """{file: the album of Plex that holds it}, as the update read it back in the end."""

    return {
        _text(item.get("path")): _text(item.get("after"))
        for item in _mappings(result.get("album_locations"))
    }


def still_split(
    result: Mapping[str, Any], before: SyncReview | None
) -> tuple[Mapping[str, Any], ...]:
    """The other albums that Plex still shows more than once after the update. (With merges off
    that is no news: nothing was to be merged.)"""

    if before is None or not before.merges:
        return ()
    own = split_albums(result).paths
    return tuple(
        item
        for item in _mappings(result.get("album_consolidation_skipped_items"))
        if own.isdisjoint(map(_text, item.get("source_paths") or ()))
    )


def _asked(result: Mapping[str, Any]) -> frozenset[str]:
    """The files that an update read back, in full or in part."""

    read = result.get("verification")
    items = read.get("items") if isinstance(read, Mapping) else ()
    return frozenset(_text(item.get("source_path")) for item in _mappings(items))


class _Gaps(NamedTuple):
    """What an update has no answer about: tracks of its own, files of its folders that the last
    scan could not reach, and folders that need a scan first. ``gone`` are files of its folders
    that are no longer there: they need no answer."""

    tracks: frozenset[str]
    away: frozenset[str]
    gone: frozenset[str]
    folders: frozenset[str]


def _update_gaps(result: Mapping[str, Any]) -> _Gaps:
    asked = _asked(result)
    tracks: set[str] = set()
    away: set[str] = set()
    gone: set[str] = set()
    folders: set[str] = set()
    for gap in _mappings(result.get("not_compared")):
        paths = frozenset(map(_text, gap.get("paths") or ()))
        if gap.get("check") == "folder":
            folders |= paths
        elif gap.get("reason") == "not_found":
            gone |= paths - asked
            tracks |= paths & asked
        elif gap.get("reason") == "not_reached":
            away |= paths - asked
            tracks |= paths & asked
        else:
            tracks |= paths
    return _Gaps(frozenset(tracks), frozenset(away), frozenset(gone), frozenset(folders))


def not_read_back(result: Mapping[str, Any]) -> frozenset[str]:
    """The files that an update could not read back in full."""

    return _update_gaps(result).tracks.union(result.get("album_unconfirmed") or ())


def folder_gaps_text(result: Mapping[str, Any]) -> str:
    """The files of an update's folders that it left out, and the folders that need a scan
    first."""

    gaps = _update_gaps(result)
    parts = (
        _unread_counts(0, len(gaps.away), len(gaps.folders)),
        files_left_out(0, len(gaps.gone)),
    )
    return " ".join(part for part in parts if part)


def left_of_comparison(
    result: Mapping[str, Any], before: SyncReview | None, sent: Collection[int]
) -> tuple[str, bool]:
    """What an update leaves of its comparison, in words: the changes that were not ``sent``, and
    the tracks, files and folders that nobody compared. And whether that takes the all-clear away:
    a file that is no longer there does not."""

    if before is None:
        return "", False
    asked = _asked(result) | not_read_back(result)
    # A folder scan also reads songs whose changes were never chosen.
    done = {
        index
        for index, track in enumerate(before.tracks)
        if track.path in asked and index not in before.changing
    }
    rest = before.without(done.union(sent))
    text = unread_text(rest)
    if rest.changing:
        text = f"{msg.PLEX_SYNC_UNSENT_N(n=len(rest.changing))} {text}".strip()
    return text, bool(rest.changing or rest.unanswered)


def kept_in_plex(result: Mapping[str, Any]) -> frozenset[str]:
    """The files for which Plex still has a value of its own after an update."""

    read = result.get("verification")
    items = read.get("items") if isinstance(read, Mapping) else ()
    return frozenset(
        _text(item.get("source_path"))
        for item in _mappings(items)
        if item.get("preserved_plex_fields")
        or item.get("left_in_plex")
        or item.get("folder_review_fields")
    )


class ReadBack(NamedTuple):
    """The tracks that an update read back, of which it can't say that Plex shows them as the
    files say. A track that needs you anyway is in none of these; one track can be in two."""

    unread: frozenset[str]  # not read back in full
    kept: frozenset[str]  # Plex keeps a value of its own
    artists: frozenset[str]  # its album artist waits for Plex artist items
    checked: frozenset[str]
    matched: frozenset[str]
    skipped: Mapping[str, frozenset[str]]

    @property
    def open(self) -> int:
        """How many tracks that are (0.9.10: a track in two groups was taken off twice)."""

        return len(self.unread | self.kept | self.artists | self.skipped.keys())


def read_back(result: Mapping[str, Any], before: SyncReview | None = None) -> ReadBack:
    """What an update leaves open of the tracks that it read back."""

    read = result.get("verification")
    items = read.get("items") if isinstance(read, Mapping) else ()
    right: set[str] = set()
    needing: set[str] = set()
    skipped: dict[str, frozenset[str]] = {}
    for item in _mappings(items):
        path = _text(item.get("source_path"))
        if path and item.get("status") in {"synchronized", "different", "not_in_plex"}:
            (right if item["status"] == "synchronized" else needing).add(path)
            # The service limits "synchronized" to the fields this send was allowed to
            # change. Keep the differences outside that scope from the same fresh read.
            if full := item.get("full_comparison_differences"):
                fields = (
                    frozenset(_FIELDS).intersection(full).difference(item.get("differences") or ())
                )
                if fields:
                    skipped[path] = fields
    checked = frozenset(right | needing)
    needing.update(
        _text(item.get("path"))
        for key in ("attention_items", "failed_items")
        for item in _mappings(result.get(key))
    )
    needing.update(
        _text(row.get("path"))
        for row in _mappings(result.get("sync_rows"))
        if row.get("state") != "verified"
    )
    pending = sync_reply([Path(path) for path in checked], result).pending
    silent = (not_read_back(result) | {path for path in right if Path(path) in pending}) - needing
    apart = before.apart if before is not None else ()
    waiting = {before.tracks[track].path for track in apart} if before is not None else set()
    kept = kept_in_plex(result) - needing - silent
    return ReadBack(
        silent,
        kept,
        frozenset(right.intersection(waiting)),
        checked,
        frozenset(right.difference(needing, silent, kept, waiting, skipped)),
        skipped,
    )


def needs_review(
    result: Mapping[str, Any],
    before: SyncReview | None,
    left: Mapping[int, Left] = MappingProxyType({}),
    *,
    verified: frozenset[str] | None = None,
    selected: Collection[str] | None = None,
) -> SyncReview:
    """The files that an update left for you, each with the reason in the service's words, the
    albums it did not merge, what could not be read back, and what it left out (``left``)."""

    known = {track.path: track for track in before.tracks} if before is not None else {}
    tracks: list[SyncTrack] = []
    rows: list[SyncRow] = []
    detailed = _receipt_rows(result, known, tracks, rows, before)
    listed = [(item, True) for item in _mappings(result.get("attention_items"))]
    listed += [(item, False) for item in _mappings(result.get("failed_items"))]
    for item, compared in listed:
        path, message = _text(item.get("path")), _text(item.get("message"))
        track = known.get(path)
        title, where = (track.title, track.where) if track else (_name(path), "")
        rows.append(
            SyncRow(
                "needs",
                NEEDS,
                (len(tracks),),
                title or msg.SYNC_DIALOG_UNKNOWN(),
                where,
                msg.PLEX_SYNC_NEEDS(),
                after=message,
                why=message or msg.PLEX_SYNC_WHY_NEEDS(),
            )
        )
        tracks.append(SyncTrack(path, title, where, item, is_file=compared or path in known))

    def add(
        track: SyncTrack, words: Mapping[str, str], label: Message, reason: Message, why: Message
    ) -> None:
        rows.append(
            SyncRow(
                "needs", NEEDS, (len(tracks),), **words, label=label(), after=reason(), why=why()
            )
        )
        tracks.append(track)

    needing = {track.path for track in tracks}
    unanswered = not_read_back(result) - needing
    for gap in _mappings(result.get("not_compared")):
        _label, short, why = _unread_words(gap)
        for path in map(_text, gap.get("paths") or ()):
            if path not in unanswered:
                continue
            track = known.get(path) or SyncTrack(path, _name(path))
            rows.append(
                SyncRow(
                    "needs",
                    NEEDS,
                    (len(tracks),),
                    track.title,
                    track.where,
                    msg.PLEX_SYNC_UNREAD(),
                    after=short,
                    why=why,
                )
            )
            tracks.append(track)
    for item in still_split(result, before):
        release = item.get("release")
        release = release if isinstance(release, Mapping) else {}
        words = {"title": _shown(release.get("album")), "where": _text(release.get("album_artist"))}
        add(
            SyncTrack("", words["title"], words["where"], is_file=False),
            words,
            msg.PLEX_SYNC_STILL_SPLIT,
            msg.PLEX_SYNC_STILL_SPLIT_REASON,
            msg.PLEX_SYNC_WHY_STILL_SPLIT,
        )
    own = split_albums(result)
    for (artist, name), reason in own.reasons():
        rows.append(
            SyncRow(
                "needs",
                NEEDS,
                (len(tracks),),
                name,
                artist,
                msg.PLEX_SYNC_STILL_SPLIT(),
                after=msg.PLEX_SYNC_STILL_SPLIT_REASON(),
                why=reason,
            )
        )
        tracks.append(SyncTrack("", name, artist, is_file=False))
    if before is not None:
        for row in before.rows:
            if row.kind == "artist":  # as it was: the update left it alone
                rows.append(replace(row, tracks=(len(tracks),), chip=NEEDS, after=row.left_out))
                tracks.append(replace(before.tracks[row.tracks[0]], is_file=False))
    if before is not None and left:
        for row in before.sent:
            if row.kind == "split" and row.tracks[0] in left:
                album = SyncTrack("", row.title, row.where, is_file=False)
                words = {"title": row.title, "where": row.where}
                add(album, words, msg.PLEX_SYNC_LEFT, *_LEFT[left[row.tracks[0]]])
        for index in sorted(track for track in left if track not in before.merging):
            track = before.tracks[index]
            words = {"title": track.title, "where": track.where}
            add(track, words, msg.PLEX_SYNC_LEFT, *_LEFT[left[index]])
    # Only a read-back can establish that a particular song was updated.
    named = {track.path for track in tracks if track.is_file} | detailed
    named.update(result.get("matched_before_send", ()))
    requested = selected
    if selected is None:
        selected = {before.tracks[t].path for t in before.changing} if before else set()
    read = result.get("verification")
    items = read.get("items") if isinstance(read, Mapping) else ()
    back = read_back(result, before)
    verified = back.matched if verified is None else verified
    kept = back.kept.intersection(back.checked).difference(back.artists)
    skipped = dict(back.skipped)
    if before is not None:
        for index in left:
            skipped.pop(before.tracks[index].path, None)
        # A wholly unticked song outside a scan has no fresh read. Its original
        # changes are still outstanding. A merge has its own result above.
        for row in before.sent:
            index = row.tracks[0]
            path = before.tracks[index].path
            if (
                index not in left
                and path not in selected
                and path not in back.checked
                and row.kind != "split"
            ):
                skipped[path] = skipped.get(path, frozenset()) | {row.chip}
    for path, fields in skipped.items():
        track = known.get(path) or SyncTrack(path, _name(path))
        for key in sorted(fields, key=_place):
            label = chip_text(key)
            wording = f"{label} · {msg.PLEX_SYNC_SKIPPED()}"
            rows.append(
                SyncRow(
                    "needs",
                    NEEDS,
                    (len(tracks),),
                    track.title,
                    track.where,
                    label,
                    after=wording,
                    why=wording,
                )
            )
            tracks.append(track)
        named.add(path)
    for item in _mappings(items):
        path = _text(item.get("source_path"))
        if not path or path in named or (before and path not in selected):
            continue
        named.add(path)
        track = known.get(path) or SyncTrack(path, _name(path))
        label = why = msg.PLEX_SYNC_UPDATED()
        if path in kept:  # its changes arrived, and the page says how many keep a value
            label, why = msg.PLEX_SYNC_KEPT(), msg.PLEX_SYNC_KEEPS(n=1)
        elif path in back.unread:
            label, why = msg.PLEX_SYNC_NEEDS(), msg.PLEX_SYNC_UNCONFIRMED()
        elif path not in verified:
            label, why = msg.PLEX_SYNC_NEEDS(), msg.PLEX_SYNC_WHY_NEEDS()
        rows.append(
            SyncRow(
                "sent" if path in kept or path in verified else "needs",
                NEEDS,
                (len(tracks),),
                track.title,
                track.where,
                label,
                after=label,
                why=why,
            )
        )
        tracks.append(track)
    if requested is not None:
        already = set(result.get("matched_before_send", ()))
        for path in sorted(set(requested) - {track.path for track in tracks if track.is_file}):
            track = known.get(path) or SyncTrack(path, _name(path))
            matched = path in already or path in verified
            label = (
                msg.PLEX_SYNC_MATCHING()
                if path in already
                else msg.PLEX_SYNC_UPDATED()
                if matched
                else msg.PLEX_SYNC_UNREAD()
            )
            why = label if matched else msg.PLEX_SYNC_INCOMPLETE()
            rows.append(
                SyncRow(
                    "sent" if matched else "needs",
                    NEEDS,
                    (len(tracks),),
                    track.title,
                    track.where,
                    label,
                    after=why,
                    why=why,
                )
            )
            tracks.append(track)
    return _ended(tracks, rows)


def _ended(tracks: Sequence[SyncTrack], rows: Sequence[SyncRow]) -> SyncReview:
    chips = {ALL: tuple(range(len(rows)))}
    return SyncReview(tracks=tuple(tracks), rows=tuple(rows), chips=chips, ended=True)


def receipt_text(receipt: Mapping[str, Any]) -> str:
    if receipt["state"] == "verified":
        return msg.PLEX_SYNC_VERIFIED()
    if receipt["state"] == "unsent":
        return (
            msg.PLEX_SYNC_COVER_HELD()
            if receipt.get("field") == "artwork"
            else msg.PLEX_SYNC_ROW_UNSENT()
        )
    return msg.PLEX_SYNC_UNCONFIRMED()


def _receipt_rows(
    result: Mapping[str, Any],
    known: Mapping[str, SyncTrack],
    tracks: list[SyncTrack],
    rows: list[SyncRow],
    before: SyncReview | None,
) -> set[str]:
    detailed: set[str] = set()
    for path in result.get("album_unconfirmed") or ():
        track = known.get(path) or SyncTrack(path, _name(path))
        label = sync_field_name("album")
        wording = msg.PLEX_SYNC_ALBUM_UNKNOWN()
        rows.append(
            SyncRow(
                "needs",
                NEEDS,
                (len(tracks),),
                track.title,
                track.where,
                label,
                after=f"{label} · {wording}",
                why=wording,
            )
        )
        tracks.append(track)
        detailed.add(path)
    albums = (
        {
            before.tracks[t].path: row
            for row in before.sent
            if row.kind == "split"
            for t in row.tracks
        }
        if before
        else {}
    )
    skipped = {
        path for item in still_split(result, before) for path in item.get("source_paths", ())
    }
    listed: set[int] = set()
    for receipt in _mappings(result.get("sync_rows")):
        path = _text(receipt.get("path"))
        detailed.add(path)
        track = known.get(path) or SyncTrack(path, _name(path))
        if receipt["field"] == "album_merge" and (album := albums.get(path)):
            if album.tracks[0] in listed or (path in skipped and receipt["state"] == "unsent"):
                continue
            listed.add(album.tracks[0])
            track = SyncTrack("", album.title, album.where, is_file=False)
        label = sync_field_name(receipt["field"])
        wording = receipt_text(receipt)
        rows.append(
            SyncRow(
                "sent" if receipt["state"] == "verified" else "needs",
                NEEDS,
                (len(tracks),),
                track.title,
                track.where,
                label,
                after=f"{label} · {wording}",
                why=wording,
            )
        )
        tracks.append(track)
    return detailed


def cancelled_review(result: Mapping[str, Any], before: SyncReview | None) -> SyncReview:
    """What became of each track of a cancelled update: those that Plex got nothing for first
    (0.9.10)."""

    known = {track.path: track for track in before.tracks} if before is not None else {}
    said = (
        ("unsent_paths", msg.PLEX_SYNC_ROW_UNSENT, msg.PLEX_SYNC_WHY_UNSENT),
        ("part_sent_paths", msg.PLEX_SYNC_ROW_PART, msg.PLEX_SYNC_WHY_PART),
        ("sent_paths", msg.PLEX_SYNC_ROW_SENT, msg.PLEX_SYNC_WHY_SENT),
        ("matched_before_send", msg.PLEX_SYNC_ROW_MATCHED, msg.PLEX_SYNC_WHY_MATCHES),
    )
    tracks: list[SyncTrack] = []
    rows: list[SyncRow] = []
    detailed = _receipt_rows(result, known, tracks, rows, before)
    for key, state, why in said:
        row = SyncRow("sent", NEEDS, (), "", "", state(), after=state(), why=why())
        for path in map(_text, result.get(key) or ()):
            if path in detailed:
                continue
            track = known.get(path) or SyncTrack(path, _name(path))
            rows.append(replace(row, tracks=(len(tracks),), title=track.title, where=track.where))
            tracks.append(track)
    return _ended(tracks, rows)


def cancelled_text(result: Mapping[str, Any], failure: str = "") -> str:
    """How far an update came that was cancelled, or that a ``failure`` ended, in one line."""

    counts = (
        ("sent_paths", msg.PLEX_SYNC_SENT_N),
        ("part_sent_paths", msg.PLEX_SYNC_PART_N),
        ("unsent_paths", msg.PLEX_SYNC_UNSENT_N),
        ("matched_before_send", msg.PLEX_SYNC_MATCHED_N),
    )
    doubtful = {
        row["path"] for row in _mappings(result.get("sync_rows")) if row["state"] == "unconfirmed"
    }
    parts = [
        message(n=len(paths))
        for key, message in counts
        if (paths := set(result.get(key) or ()) - doubtful)
    ]
    if doubtful:
        parts.append(msg.PLEX_SYNC_UNCONFIRMED())
    if split := split_albums(result).text():
        parts.append(split)
    first = failure[:1].upper() + failure[1:] or msg.PLEX_SYNC_CANCELLED_ONLY()
    return " ".join([first, *parts, msg.PLEX_SYNC_LOOK_AGAIN()])


def chip_text(key: str) -> str:
    """A chip's words; a field BeatNeat has no name for keeps its own."""

    message = CHIPS.get(key)
    return message() if message is not None else key.replace("_", " ").capitalize()


__all__ = [
    "ALL",
    "ARTIST_ITEM",
    "CHIPS",
    "KEPT",
    "MATCHES",
    "NEEDS",
    "NEW",
    "OTHER_COVER",
    "RECHECK_RETRIES",
    "SPLIT",
    "STAYS",
    "UNREAD",
    "Left",
    "ReadBack",
    "Recheck",
    "SyncReview",
    "SyncRow",
    "SyncTrack",
    "beside_text",
    "cancelled_review",
    "cancelled_text",
    "chip_text",
    "folder_gaps_text",
    "found_text",
    "kept_in_plex",
    "left_of_comparison",
    "left_out_text",
    "needs_review",
    "not_compared_yet",
    "not_read_back",
    "read_back",
    "receipt_text",
    "split_albums",
    "still_split",
    "sync_field_name",
    "sync_review",
    "unread_text",
]
