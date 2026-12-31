"""0.9.10: an update of 10,000 songs in several parts says which albums Plex has in pieces.

Each part is one confirmed sync of the service. What has to hold over all of them: an album is
sent by one part, a song joins only the album that its own row named, and what the update says of
the albums is what Plex answers at the end. ``Plex`` is a stand-in without files: it gives every
moved song an album of its own, as the real one does. The service's own way through a sync:
``test_v0910_own_album_splits.py``."""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import combinations, product
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from beatneat.application.plex_integration import PlexAlbum, PlexTrack
from beatneat.automation.plex_album_split_repair import (
    PlexAlbumDuplicateAuditor,
    PlexAlbumSplitRepair,
)
from beatneat.automation.plex_moved_albums import joined_albums, read_before
from beatneat.automation.plex_sync_notes import SyncNotes
from beatneat.db.sync_tracks import PART, ListedTracks
from beatneat.ui import messages_tools_plex as msg
from beatneat.ui.plex_sync_parts import Sending, compare_parts, send_parts
from beatneat.ui.plex_sync_rows import (
    SyncReview,
    SyncRow,
    needs_review,
    not_compared_yet,
    read_back,
    split_albums,
    sync_review,
)

SONGS = 10_000
OLD, NAMED = "10", "20"


def _song(
    number: int,
    *,
    album: str = "Set",
    held: str = OLD,
    change: str = "album",
    folder: str = "Set",
    date: str = "2020",
) -> dict[str, Any]:
    """A song of the comparison: ``held`` is its album in Plex, ``change`` what the sync sends."""

    tags = {"title": f"Song {number}", "album": album, "album_artist": "Band"}
    if date:
        tags["date"] = date
    changes = {change: [tags[change], "Before"]} if change else {}
    return {
        "status": "different" if changes else "synchronized",
        "source_path": rf"C:\Music\{folder}\{number:05}.flac",
        "plex_path": f"/music/{folder}/{number:05}.flac",
        "rating_key": str(number),
        "artwork_rating_key": held,
        "artist_rating_key": "3",
        "expected": tags,
        "effective_expected": tags,
        "differences": changes,
        "source_digest": "same",
    }


@dataclass
class Plex:
    """The server, and the page's way to it (``PartService``)."""

    rows: dict[str, dict[str, Any]]
    # The songs that Plex lists only after the first comparison.
    late: set[str] = field(default_factory=set)
    # First listed inside the scan, after the page's last comparison.
    scan: bool = False
    # A different answer to the last request for the songs' albums.
    final: dict[str, str | None] = field(default_factory=dict)
    # The songs whose move Plex accepts without doing it.
    kept: set[str] = field(default_factory=set)
    # {song: its album}, and the other way round.
    holds: dict[str, str] = field(default_factory=dict)
    members: dict[str, set[str]] = field(default_factory=dict)
    albums: dict[str, PlexAlbum] = field(default_factory=dict)
    merges: list[tuple[str, tuple[str, ...]]] = field(default_factory=list)
    sent: list[set[str]] = field(default_factory=list)
    reads: Counter[str] = field(default_factory=Counter)
    asked: int = 0
    # The songs whose album takes the new name itself: they stay in it.
    renamed: set[str] = field(default_factory=set)
    # The part that is stopped after so many songs: (part, songs). ``lost``: it only fails.
    breaks: tuple[int, int] | None = None
    lost: bool = False
    # What the parts sent besides an album: {song: its fields}, each once.
    others: list[tuple[str, frozenset[str]]] = field(default_factory=list)

    def __post_init__(self) -> None:
        for row in self.rows.values():
            held = row["artwork_rating_key"]
            self.file(row["rating_key"], held)
            title = "Before" if "album" in row["differences"] else row["expected"]["album"]
            self.albums[held] = PlexAlbum(held, title, "3", "Band", year=2020)

    def file(self, song: str, album: str) -> None:
        self.members.get(self.holds.get(song, ""), set()).discard(song)
        self.members.setdefault(album, set()).add(song)
        self.holds[song] = album

    # -- the client ---------------------------------------------------------------------------

    def list_tracks_by_rating_keys(self, keys: Sequence[str], **_: Any) -> tuple[PlexTrack, ...]:
        self.reads["songs"] += 1
        return tuple(
            PlexTrack(
                key,
                f"/music/{key}.flac",
                f"Song {key}",
                "Band",
                self.albums[self.holds[key]].title,
                "2020",
                False,
                parent_rating_key=self.holds[key],
                album_artist="Band",
                artist_rating_key="3",
            )
            for key in keys
        )

    def list_albums(self, *_: Any, **_options: Any) -> tuple[PlexAlbum, ...]:
        self.reads["albums"] += 1
        return tuple(self.albums.values())

    list_albums_of_artist = list_albums

    def read_albums(self, keys: Sequence[str]) -> tuple[PlexAlbum, ...]:
        return tuple(self.albums[key] for key in keys if key in self.albums)

    def list_album_tracks(self, album: str) -> tuple[PlexTrack, ...]:
        return self.list_tracks_by_rating_keys(sorted(self.members[album]))

    def merge_metadata_items(self, primary: str, others: Sequence[str]) -> None:
        self.merges.append((primary, tuple(others)))
        for other in others:
            del self.albums[other]
            for song in list(self.members[other]):
                self.file(song, primary)

    # -- the service ---------------------------------------------------------------------------

    def _now(self, path: str) -> dict[str, Any]:
        row = self.rows[path]
        if row["rating_key"] in self.late:
            return row | {
                "status": "not_in_plex",
                "differences": {},
                "rating_key": None,
                "artwork_rating_key": None,
            }
        return row | {"artwork_rating_key": self.holds[row["rating_key"]]}

    def compare(self, paths: Sequence[Path], _progress: Any) -> dict[str, Any]:
        return {
            "confirmation_id": "one",
            "preview": {
                "comparisons": [self._now(str(path)) for path in paths],
                "merge_album_splits": True,
                "refresh_metadata": True,
            },
        }

    def reached(self, failure: Exception) -> bool:
        return str(failure) != "refused"

    def send(
        self,
        paths: Sequence[Path],
        _confirmation: str,
        leave_out: Mapping[str, Sequence[str]],
        progress: Any,
    ) -> dict[str, Any]:
        """The steps of ``AutomationService._execute_plex_sync`` that deal with albums."""

        scope = self.compare(paths, progress)
        rows = scope["preview"]["comparisons"]
        moving = [row for row in rows if "album" in row["differences"]]
        joins = {one["path"]: one["album_rating_key"] for one in joined_albums(scope)}
        left = {path for path in joins if "album_merge" in leave_out.get(path, ())}
        notes = SyncNotes()
        notes.moved = moved = read_before(
            self,  # type: ignore[arg-type]
            "1",
            moving,
            homes={row["rating_key"]: row["artwork_rating_key"] for row in rows},
            joins={path: album for path, album in joins.items() if path not in left},
            compared=rows,
            left=left,
        )
        self.sent.append({row["rating_key"] for row in moving})
        if self.scan and self.late:
            self.late.clear()
            rows = [self._now(str(path)) for path in paths]
            moving = [row for row in rows if "album" in row["differences"]]
            moved.listed_since(moving, self.holds)
        accepted: set[str] = set()
        for number, row in enumerate(moving):
            key = row["rating_key"]
            if self.breaks == (len(self.sent), number):
                break
            with notes.request(row["source_path"], key, {"album", "album_artist"}):
                self.asked += 1
                accepted.add(key)
                if key in self.renamed:
                    held = self.holds[key]
                    self.albums[held] = replace(self.albums[held], title="Set")
                elif key not in self.kept:
                    album = str(100_000 + int(key))
                    self.file(key, album)
                    self.albums[album] = PlexAlbum(album, "Set", "3", "Band", year=2020)
        for row in rows:
            told = set(row["differences"]) - set(leave_out.get(row["source_path"], ()))
            if told and (row["rating_key"] in accepted or "album" not in told):
                self.others.append((row["rating_key"], frozenset(told)))
                left = {k: v for k, v in row["differences"].items() if k not in told}
                self.rows[row["source_path"]] = row | {
                    "status": "different" if left else "synchronized",
                    "differences": left,
                }
        stopped = self.breaks is not None and self.breaks[0] == len(self.sent)
        if stopped and self.lost:
            raise ConnectionError("no answer")
        # A stopped update has only the comparison that it began with.
        after = [row if stopped else self._now(row["source_path"]) for row in rows]
        if not stopped:
            moved.put_together(
                self._repair(),
                after,
                asked=notes.asked,
                moved=accepted,
                dispatched=lambda items, verified: notes.merged(items, verified=verified),
            )
        verified = [self._now(row["source_path"]) for row in rows]

        def last(keys: Sequence[str]) -> tuple[PlexTrack, ...]:
            for key, home in self.final.items():
                if home:
                    self.file(key, home)
            return self.list_tracks_by_rating_keys(
                [k for k in keys if self.final.get(k, "") is not None]
            )

        self.reads.clear()
        moved.count(last, after, asked=notes.asked, stopped=stopped)
        assert self.reads["songs"] <= len(moving) // 512 + 1, "it asks once for each song"
        if stopped:
            sent = [row["source_path"] for row in moving if row["rating_key"] in accepted]
            return {"cancelled": True, "sent_paths": sent, **notes.albums()}
        return {"verification": {"items": verified}, **notes.albums()}

    def _repair(self) -> PlexAlbumSplitRepair:
        return PlexAlbumSplitRepair(
            self,  # type: ignore[arg-type]
            store=SimpleNamespace(append=lambda *_args, **_options: None),  # type: ignore[arg-type]
            run_mutation=lambda call: call(),
            auditor=PlexAlbumDuplicateAuditor(
                self,  # type: ignore[arg-type]
                library_key="1",
                mapper=None,  # type: ignore[arg-type]
                session_factory=None,  # type: ignore[arg-type]
            ),
            library_key="1",
            origin="plex.sync",
            batch_id="one",
            sleep=lambda _seconds: None,
        )


def _library(special: Mapping[int, dict[str, Any]], **options: Any) -> tuple[Plex, ListedTracks]:
    """10,000 songs, each in an album of its own but the ``special`` ones. The list is sorted by
    the names that the files had at the last scan: a song's can differ from what it gets now."""

    rows = [
        special.get(number)
        or _song(number, album=f"Other {number}", held=str(300_000 + number), change="")
        for number in range(SONGS)
    ]
    paths = [row["source_path"] for row in rows]
    names = [f"Band {number:05}" for number in range(SONGS)]
    songs = ListedTracks(path=paths, title=names, artist=names, album_artist=names, album=names)
    return Plex({row["source_path"]: row for row in rows}, **options), songs


def _compared(plex: Plex, songs: ListedTracks) -> SyncReview:
    review, failure = compare_parts(
        not_compared_yet(songs),
        plex.compare,
        lambda *_args: None,
        stopped=lambda: False,
        show=lambda _review: None,
    )
    assert failure is None and review.compared == SONGS and len(review.cuts) == SONGS // PART
    return review


def _sent(plex: Plex, sending: Sending) -> Sending:
    done = send_parts(sending, plex, lambda *_args: None, stopped=lambda: False)
    assert done.failure is None and not done.left, repr(done.failure)
    return done


def _homes(plex: Plex, *songs: int) -> set[str]:
    return {plex.holds[str(song)] for song in songs}


def _small(discs: tuple[int, ...], date: str, late: tuple[bool, ...]) -> tuple[Plex, Sending]:
    rows = [_song(n, folder=f"Disc {disc}", date=date) for n, disc in enumerate(discs, 1)]
    plex = Plex(
        {row["source_path"]: row for row in rows},
        late={str(n) for n, missing in enumerate(late, 1) if missing},
        scan=True,
    )
    review = sync_review(plex.compare(list(map(Path, plex.rows)), None))
    # Every song was compared in a different part.
    review = replace(review, cuts=tuple(range(1, len(rows) + 1)))
    assert len(review.changing) == len(rows)
    return plex, Sending(review, review.changing)


@pytest.mark.parametrize("count", [2, 3])
@pytest.mark.parametrize("date", ["", "2020"])
@pytest.mark.parametrize("lost", [False, True])
def test_every_song_counts_after_every_break(count: int, date: str, lost: bool) -> None:
    for tail in product((1, 2), repeat=count - 1):
        for late in product((False, True), repeat=count):
            for times in (1, 2):
                for stops in combinations(range(1, count + 1), times):
                    case = (tail, late, stops)
                    plex, sending = _small((1, *tail), date, late)
                    for stop in stops:
                        plex.breaks, plex.lost = (len(plex.sent) + 1, stop - plex.asked), lost
                        sending = send_parts(sending, plex, lambda *_: None, stopped=lambda: False)
                        assert not sending.done and plex.asked == stop, case
                        assert (sending.failure is not None) is lost, case
                        if not lost:
                            assert len(split_albums(sending.outcome).pieces) == 1, case
                        else:
                            assert set(sending.outcome["album_unconfirmed"]) == set(plex.rows), case
                            assert not split_albums(sending.outcome).together
                    plex.breaks = None
                    done = _sent(plex, sending)
                    said = split_albums(done.outcome)
                    assert done.done and plex.asked == count, case
                    assert len(set(plex.holds.values())) >= 2, case
                    assert not said.together and not said.apart and len(said.pieces) == 1, case
                    assert said.paths == set(plex.rows), case
                    locations = done.outcome["album_locations"]
                    assert {row["before"] for row in locations} == {OLD}, case
                    assert {row["rating_key"]: row["after"] for row in locations} == plex.holds, (
                        case
                    )
                    assert all("100001" not in {key, *others} for key, others in plex.merges), case


@pytest.mark.parametrize("last", ["joined", "split", "unknown", "earlier unknown"])
def test_resume_counts_the_last_answer_including_the_first_song(last: str) -> None:
    plex, sending = _small((1, 2), "", (False, False))
    plex.breaks = (1, 1)
    paused = send_parts(sending, plex, lambda *_: None, stopped=lambda: False)
    plex.breaks = None
    if last == "joined":
        plex.final = {"2": "100001"}
    elif last == "split":
        plex.final = {"1": "100002", "2": "100001"}
        # Verification has both songs together, then Plex separates them.
        plex.file("1", "100002")
        plex.albums["100002"] = replace(plex.albums["100001"], rating_key="100002")
    else:
        plex.final = {"1" if last == "earlier unknown" else "2": None}
    done = _sent(plex, paused)
    said = split_albums(done.outcome)
    if "unknown" in last:
        path = list(plex.rows)[0 if last == "earlier unknown" else 1]
        assert not said.together and path not in read_back(done.outcome).matched
        assert any(row.why == msg.PLEX_SYNC_ALBUM_UNKNOWN() for row in _needing(done))
    elif last == "joined":
        assert said.together == 1 and not said.paths
    else:
        assert len(said.pieces) == 1 and said.paths == set(plex.rows)


def test_the_last_part_can_change_an_earlier_album() -> None:
    first, second = _song(1), _song(2)
    third = _song(3, album="Other", held="30")
    rows = [first, second, third]
    plex = Plex({row["source_path"]: row for row in rows})
    review = replace(sync_review(plex.compare(list(map(Path, plex.rows)), None)), cuts=(2, 3))

    def next_part(done: int, *_: Any) -> None:
        if done == 2:
            assert len(_homes(plex, 1, 2)) == 1
            plex.file("2", OLD)

    done = send_parts(Sending(review, review.changing), plex, next_part, stopped=lambda: False)
    assert done.done and plex.asked == 3 and len(_homes(plex, 1, 2)) == 2
    said = split_albums(done.outcome)
    assert not said.together and said.paths == {first["source_path"], second["source_path"]}


@pytest.mark.parametrize("spread", [(1, 2, 3), (1, PART + 1, SONGS - 1), (PART - 1, PART)])
def test_an_album_that_stands_in_several_parts_is_one_again(spread: tuple[int, ...]) -> None:
    plex, songs = _library({number: _song(number) for number in spread})
    review = _compared(plex, songs)

    done = _sent(plex, Sending(review, review.changing))

    assert done.done and [sent for sent in plex.sent if sent] == [set(map(str, spread))]
    assert len(_homes(plex, *spread)) == 1 and len(plex.merges) == 1
    assert split_albums(done.outcome).text() == msg.PLEX_SYNC_TOGETHER(n=1)


def test_a_song_that_plex_did_not_move_is_counted_wherever_it_stands() -> None:
    spread = (1, PART + 1, SONGS - 1)
    plex, songs = _library({number: _song(number) for number in spread}, kept={str(SONGS - 1)})
    review = _compared(plex, songs)

    done = _sent(plex, Sending(review, review.changing))

    assert len(_homes(plex, *spread)) == 2
    said = split_albums(done.outcome)
    assert said.text() == msg.PLEX_SYNC_IN_PIECES(n=1) and len(said.paths) == 3


def test_each_album_is_counted_once_over_all_parts() -> None:
    """2,000 albums of five songs. Of two of them Plex keeps one song where it was."""

    special = {
        number: _song(number, album=f"Set {number // 5}", held=str(20_000 + number // 5))
        for number in range(SONGS)
    }
    plex, songs = _library(special, kept={"7", str(PART + 2)})
    review = _compared(plex, songs)

    done = _sent(plex, Sending(review, review.changing))

    albums = [range(first, first + 5) for first in range(0, SONGS, 5)]
    assert [album[0] for album in albums if len(_homes(plex, *album)) > 1] == [5, PART]
    said = split_albums(done.outcome)
    assert said.together == 1_998 and len(said.pieces) == 2 and not said.apart
    assert said.text() == " ".join((msg.PLEX_SYNC_TOGETHER(n=1_998), msg.PLEX_SYNC_IN_PIECES(n=2)))


@pytest.mark.parametrize("after_a_break", [False, True])
def test_a_song_that_plex_lists_after_the_comparison_joins_nothing(after_a_break: bool) -> None:
    """Its row said that it is new. It is sent with its album's name, and stays beside it."""

    late, there = PART + 7, SONGS - 2
    first = {1: _song(1, album="First", held="30"), 2: _song(2, album="First", held="30")}
    plex, songs = _library(
        first | {late: _song(late), there: _song(there, held=NAMED, change="title")},
        late={str(late)},
    )
    review = _compared(plex, songs)
    assert not any(row.joins for row in review.sent)
    plex.late.clear()
    sending = Sending(review, review.changing)
    if after_a_break:
        plex.breaks = (1, 1)
        sending = send_parts(sending, plex, lambda *_args: None, stopped=lambda: False)
        assert not sending.done and plex.asked == 1
        plex.breaks = None

    done = _sent(plex, replace(sending))

    assert _homes(plex, there) == {NAMED} and _homes(plex, late) != {NAMED}
    assert all(NAMED not in {primary, *others} for primary, others in plex.merges)
    own = msg.PLEX_SYNC_OWN_ALBUM(n=1)
    first_said = msg.PLEX_SYNC_IN_PIECES if after_a_break else msg.PLEX_SYNC_TOGETHER
    assert split_albums(done.outcome).text() == f"{first_said(n=1)} {own}"


def test_two_discs_without_a_date_are_counted_as_two_pieces() -> None:
    """The row of the first disc names the album in its folder. The second disc's names none."""

    named = _song(1, held=NAMED, change="", folder="CD1", date="")
    first, second = (
        _song(number, folder=disc, date="") for number, disc in ((2, "CD1"), (PART + 2, "CD2"))
    )
    plex, songs = _library({1: named, 2: first, PART + 2: second})
    review = _compared(plex, songs)
    assert [review.tracks[track].path for track in review.joining] == [first["source_path"]]

    done = _sent(plex, Sending(review, review.changing))

    assert _homes(plex, 1, 2) == {NAMED} and _homes(plex, PART + 2) != {NAMED}
    said = split_albums(done.outcome)
    assert said.text() == msg.PLEX_SYNC_IN_PIECES_DATES(n=1), "no comparison offers that merge"
    assert said.paths == {first["source_path"], second["source_path"]}


def test_a_song_that_was_alone_and_stays_alone_needs_no_words() -> None:
    plex, songs = _library({3: _song(3)})
    review = _compared(plex, songs)

    done = _sent(plex, Sending(review, review.changing))

    assert plex.asked == 1 and not plex.merges
    assert split_albums(done.outcome).text() == ""


# -- what one part alone can't see -----------------------------------------------------------------


@pytest.mark.parametrize("change", ["title", ""])
@pytest.mark.parametrize("ticked", [True, False])
@pytest.mark.parametrize(
    ("names", "none", "there"),
    [(PART + 2, PART - 1, PART + 3), (PART - 1, PART + 2, PART - 2)],
    ids=["the album is in the second part", "the album is in the first part"],
)
def test_the_songs_of_a_named_album_come_along_also_with_a_change_of_their_own(
    names: int, none: int, there: int, ticked: bool, change: str
) -> None:
    """Two songs get one album name. The row of the one names the album that is there. The other's
    names none: another part compared that album. Both are sent with the first part."""

    plex, songs = _library(
        {
            none: _song(none),
            names: _song(names),
            there: _song(there, held=NAMED, change=change),
        }
    )
    review = _compared(plex, songs)
    at = {track.path: index for index, track in enumerate(review.tracks)}
    named = {review.tracks[row.tracks[0]].path for row in review.sent if row.joins}
    assert named == {_song(names)["source_path"]}
    chosen = review.changing - (set() if ticked else {at[_song(there)["source_path"]]})

    done = _sent(plex, Sending(review, chosen))

    assert _homes(plex, names, there) == {NAMED}, "its own row named the album"
    assert _homes(plex, none) == {str(100_000 + none)}, "no row allowed this merge"
    said = split_albums(done.outcome)
    assert said.text() == msg.PLEX_SYNC_IN_PIECES(n=1)
    assert said.paths == {_song(names)["source_path"], _song(none)["source_path"]}
    # The title goes out once, with the part that it was confirmed for, and is no loose end.
    titles = [song for song, fields in plex.others if "title" in fields]
    assert titles == ([str(there)] if ticked and change else [])
    back = read_back(done.outcome, review)
    assert back.open == 0 and _song(there)["source_path"] not in back.unread
    if change:
        assert (_song(there)["source_path"] in back.matched) is ticked
    assert not any(row.path or row.title == f"Song {there}" for row in _needing(done))


def _needing(done: Sending) -> list[SyncRow]:
    listed = needs_review(done.outcome, done.review, done.left)
    return [row for row in listed.rows if row.kind == "needs"]


@pytest.mark.parametrize("lost", [False, True])
@pytest.mark.parametrize("discs", [("CD1", "CD2"), ("CD1", "CD2", "CD2")])
def test_an_album_without_dates_keeps_all_its_songs_over_a_stop(
    discs: tuple[str, ...], lost: bool
) -> None:
    """After the first disc the update stops, or Plex stops answering. The run that goes on sends
    the others, and no later comparison offers to merge the two discs."""

    special = {n: _song(n, folder=disc, date="") for n, disc in enumerate(discs, start=1)}
    plex, songs = _library(special, breaks=(1, 1), lost=lost)
    review = _compared(plex, songs)
    sending = send_parts(
        Sending(review, review.changing), plex, lambda *_args: None, stopped=lambda: False
    )
    assert not sending.done and plex.asked == 1 and (sending.failure is not None) is lost
    if not lost:
        assert split_albums(sending.outcome).text() == msg.PLEX_SYNC_IN_PIECES_DATES(n=1)
    plex.breaks = None

    done = _sent(plex, sending)

    assert plex.asked == len(discs) and len(_homes(plex, *special)) == 2
    said = split_albums(done.outcome)
    assert said.text() == msg.PLEX_SYNC_IN_PIECES_DATES(n=1)
    assert said.paths == {row["source_path"] for row in special.values()}
    # Without a stop one run knows them all, and puts them together.
    plex, songs = _library(special)
    review = _compared(plex, songs)
    whole = split_albums(_sent(plex, Sending(review, review.changing)).outcome)
    assert whole.text() == msg.PLEX_SYNC_TOGETHER(n=1) and len(_homes(plex, *special)) == 1


def test_an_album_without_dates_keeps_all_its_songs_over_several_breaks() -> None:
    """A stop, a failure, a failure before the first request, and then the rest."""

    special = {n: _song(n, folder=f"CD{n}", date="") for n in range(1, 5)}
    plex, songs = _library(special)
    review = _compared(plex, songs)
    sending, dates = Sending(review, review.changing), msg.PLEX_SYNC_IN_PIECES_DATES(n=1)

    def go_on() -> Sending:
        return send_parts(sending, plex, lambda *_args: None, stopped=lambda: False)

    for songs_sent, lost in ((1, False), (2, False), (3, True)):
        plex.breaks, plex.lost = (songs_sent, 1), lost
        sending = go_on()
        assert not sending.done and plex.asked == songs_sent
        if not lost:
            said = split_albums(sending.outcome)
            assert said.text() == dates
            assert said.paths == {special[n]["source_path"] for n in range(1, songs_sent + 1)}

    def refuse(*_args: Any) -> dict[str, Any]:
        raise ConnectionError("refused")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(plex, "send", refuse)
        sending = go_on()
    assert sending.failure is not None and plex.asked == 3
    plex.breaks = None

    done = go_on()

    assert done.done and plex.asked == 4 and len(_homes(plex, *special)) == 4
    said = split_albums(done.outcome)
    assert said.text() == dates
    assert said.paths == {row["source_path"] for row in special.values()}


@pytest.mark.parametrize("leaves_with", [PART - 2, PART + 4])
def test_a_song_that_leaves_the_named_album_is_not_held_in_it(leaves_with: int) -> None:
    """One song joins the album, and the same part takes another song out of it. When a later part
    does that, the album holds a song that this one did not compare: it stays as it is, and the
    update says so."""

    joins, stays, leaves = PART - 1, PART - 3, leaves_with
    leaving = _song(leaves, album="Other", held=NAMED)
    leaving["differences"] = {"album": ["Other", "Set"]}
    there = _song(stays, held=NAMED, change="")
    plex, songs = _library({joins: _song(joins), stays: there, leaves: leaving})
    plex.albums[NAMED] = replace(plex.albums[NAMED], title="Set")
    review = _compared(plex, songs)

    done = _sent(plex, Sending(review, review.changing))

    assert _homes(plex, stays) == {NAMED} and _homes(plex, leaves) == {str(100_000 + leaves)}
    said = split_albums(done.outcome)
    if leaves < PART:
        assert _homes(plex, joins) == {NAMED} and said.text() == ""
    else:
        assert _homes(plex, joins) == {str(100_000 + joins)}
        assert said.text() == msg.PLEX_SYNC_OWN_ALBUM(n=1)
        assert said.paths == {_song(joins)["source_path"]}


@pytest.mark.parametrize("dates", [("2020", "2020"), ("2020", "2021")])
def test_an_album_that_plex_renames_in_place_is_not_the_named_one(dates: tuple[str, str]) -> None:
    there = _song(2, held=NAMED, change="", date=dates[1])
    plex, songs = _library({1: _song(1, date=dates[0]), 2: there}, renamed={"1"})
    review = _compared(plex, songs)
    assert [row.joins != "" for row in review.sent] == [True]

    done = _sent(plex, Sending(review, review.changing))

    assert _homes(plex, 1) == {OLD} and plex.albums[OLD].title == plex.albums[NAMED].title
    own = msg.PLEX_SYNC_OWN_ALBUM if dates[0] == dates[1] else msg.PLEX_SYNC_OWN_ALBUM_DATE
    assert split_albums(done.outcome).text() == own(n=1)
