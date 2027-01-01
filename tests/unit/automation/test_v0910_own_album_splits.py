"""0.9.10: a confirmed Sync to Plex puts the albums together again that it took apart itself.

Plex makes a new album for every song whose album artist or album a sync changes. A merge has no
Undo there, so BeatNeat merges only what it proves by keys: an album that was not there before the
first request, with nothing but songs that this sync moved from one album. An album that was there
before takes them in only if the confirmed row of each song named it: a song that Plex listed only
after the comparison joins none. What can't be proved stays, and the result, the list and Activity
say so. They count it once, after the last request, from what Plex answers. The Plex server is the
in-process stand-in of
``test_v0749_plex_album_splits``; synthetic MP3 files only."""

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextvars import Context
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mutagen.id3 import ID3, TDRC
from tests.unit.automation import test_v0749_plex_album_splits as splits
from tests.unit.automation.test_v099d_plex_sync_merges import DatedPlex

from beatneat.application.activity_feed import read_activity, read_activity_detail
from beatneat.application.plex_integration import PlexIntegrationError, PlexTrack
from beatneat.automation.desktop_server import DesktopServerDisconnected
from beatneat.automation.plex_album_duplicate_operations import invalidate_album_catalog_cache
from beatneat.automation.plex_moved_albums import MovedAlbums
from beatneat.automation.service import AutomationService
from beatneat.ui import messages_tools_plex as msg
from beatneat.ui.plex_sync_controller import _PartCalls, _SyncService
from beatneat.ui.plex_sync_parts import Sending, send_parts
from beatneat.ui.plex_sync_rows import (
    SyncReview,
    cancelled_text,
    needs_review,
    read_back,
    split_albums,
    sync_review,
)

# The stand-in's own fixture: no waiting between the checks of a sync.
_fast = splits._fast

OTHER = "Blink feat. Someone"
JOINS = msg.PLEX_SYNC_JOINS(album="Buddha")
TOGETHER = msg.PLEX_SYNC_TOGETHER(n=1)
IN_PIECES = msg.PLEX_SYNC_IN_PIECES(n=1)
OWN_ALBUM = msg.PLEX_SYNC_OWN_ALBUM(n=1)


class WatchedPlex(DatedPlex):
    """Calls ``before`` ahead of each request, so that a test can change Plex in between."""

    before: Callable[[str, str], object] = staticmethod(lambda _method, _path: None)

    def _handle(
        self, method: str, path: str, query: dict[str, list[str]], headers: Mapping[str, str]
    ) -> bytes:
        self.before(method, path)
        return super()._handle(method, path, query, headers)

    @property
    def edits(self) -> int:
        return len(self.reparent_edits)

    def artist_of(self, path: Path) -> str:
        return str(self.albums[self.album_of(path)]["artist"])


class Library:
    """Songs of "Blink · Buddha" (their tags; four in one folder), and what Plex has of them."""

    def __init__(self, tmp_path: Path, files: dict[str, dict[str, Any]] | None = None) -> None:
        opened = splits._service(tmp_path, files or splits._buddha())
        self.service: AutomationService = opened[0]
        assert isinstance(opened[2], WatchedPlex)
        self.plex: WatchedPlex = opened[2]
        self.paths = sorted(opened[1].rglob("*.mp3"))
        self.blink = self.plex.artist("Blink")
        self.other = self.plex.artist(OTHER)

    def put(self, album: str, *paths: Path) -> str:
        for path in paths:
            self.plex.track(album, path)
        return album

    def renamed(self, path: Path, album: str) -> None:
        """As if Plex had given the song's old ``album`` the new name, and made no new one."""

        song = next(s for s in self.plex.tracks.values() if s["file"].endswith(path.name))
        self.plex.albums[album] = self.plex.albums.pop(song["album"])
        song["album"] = album

    def foreign(self, album: str, title: str = "Not in the comparison") -> str:
        """A song of Plex that the comparison does not have."""

        key = self.plex._key()
        self.plex.tracks[key] = {
            "album": album,
            "file": f"/music/Elsewhere/{key}.mp3",
            "title": title,
            "artist": "Blink",
        }
        return key

    def compare(self, paths: list[Path] | None = None) -> dict[str, Any]:
        return self.service.preview_plex_sync(paths or self.paths)

    def send(
        self, preview: dict[str, Any], paths: list[Path] | None = None, **options: Any
    ) -> dict[str, Any]:
        return self.service.execute_plex_sync(
            paths or self.paths,
            confirmation_id=str(preview["confirmation_id"]),
            merges_confirmed=True,
            **options,
        )

    def albums(self, *paths: Path) -> list[str]:
        """The albums that hold these songs, each once."""

        return sorted({self.plex.album_of(path) for path in paths or self.paths})

    def activity(self) -> tuple[str, dict[str, str]]:
        """The sync's own row in Activity, and the last line of each song under it."""

        entry = next(
            entry
            for entry in read_activity(self.service.session_factory).entries
            if entry.source == "plex_sync"
        )
        tracks = read_activity_detail(self.service.session_factory, entry).tracks or entry.tracks
        return entry.detail, {track.title: track.detail for track in tracks}


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Library]:
    monkeypatch.setattr(splits, "SplittingPlex", WatchedPlex)
    opened = Library(tmp_path)
    yield opened
    opened.service.close()
    invalidate_album_catalog_cache()


def _said(result: dict[str, Any], preview: dict[str, Any]) -> tuple[str, list[tuple[str, str]]]:
    """What the result says of split albums, and the rows that need the person."""

    listed = needs_review(result, sync_review(preview))
    return (
        split_albums(result).text(),
        [(row.title, row.why) for row in listed.rows if row.label == msg.PLEX_SYNC_STILL_SPLIT()],
    )


def test_an_album_that_the_sync_split_is_one_again(library: Library) -> None:
    whole = library.put(library.plex.album(library.other, "Buddha", year=1994), *library.paths)
    preview = library.compare()
    assert preview["album_joins"] == [], "no other album is named"

    result = library.send(preview)

    [album] = library.albums()
    assert album != whole and library.plex.edits == 4 and len(library.plex.merges) == 1
    assert _said(result, preview) == (TOGETHER, [])
    [split] = result["album_splits"]
    assert split["together"] is True and set(split["source_paths"]) == set(map(str, library.paths))
    title, songs = library.activity()
    assert "BeatNeat put it back together." in title
    assert len(songs) == 4 and all(TOGETHER in said for said in songs.values()), songs


def test_an_album_of_a_new_title_is_one_again(library: Library) -> None:
    """A changed album title moves the songs in the same way."""

    library.put(library.plex.album(library.blink, "Budda", year=1994), *library.paths)
    preview = library.compare()

    result = library.send(preview)

    assert len(library.albums()) == 1 and _said(result, preview) == (TOGETHER, [])


def test_songs_of_two_albums_are_never_put_together(library: Library) -> None:
    """Two songs from each: they were two albums, so nobody proved that they are one."""

    first = library.plex.album(library.other, "Buddha", year=1994)
    second = library.plex.album(library.plex.artist("Blink & Friends"), "Buddha", year=1994)
    library.put(first, *library.paths[:2])
    library.put(second, *library.paths[2:])
    preview = library.compare()

    result = library.send(preview)

    halves = [library.albums(*library.paths[:2]), library.albums(*library.paths[2:])]
    assert [len(half) for half in halves] == [1, 1] and halves[0] != halves[1]
    text, rows = _said(result, preview)
    assert text == msg.PLEX_SYNC_IN_PIECES(n=2) and len(rows) == 2


@pytest.mark.parametrize("stranger", ["before", "between"])
def test_a_piece_with_another_song_is_left_alone(library: Library, stranger: str) -> None:
    """A song that this sync did not move got into a piece: before the check, or between the
    check and the request."""

    library.put(library.plex.album(library.other, "Buddha", year=1994), *library.paths)
    preview = library.compare()
    reads: list[str] = []

    def before(method: str, path: str) -> None:
        if method == "GET" and path.endswith("/children") and library.plex.edits == 4:
            reads.append(path)
            # The first look at each of the four pieces comes first, then the last look.
            if len(reads) == (1 if stranger == "before" else 5):
                library.foreign(library.plex.album_of(library.paths[3]))

    library.plex.before = before
    result = library.send(preview)

    assert library.plex.merges == [] and len(library.albums()) == 4
    assert len(reads) >= (4 if stranger == "before" else 5)
    assert _said(result, preview) == (IN_PIECES, [("Buddha", IN_PIECES)])
    title, songs = library.activity()
    assert "Plex split 1 album. Compare again to put it together." in title
    assert len(songs) == 4 and all(IN_PIECES in said for said in songs.values()), songs


def test_an_album_that_was_there_is_never_a_piece(library: Library) -> None:
    """Plex files a moved song into an album that existed, although no row said so."""

    empty = library.plex.album(library.blink, "Buddha", year=1994)
    library.put(library.plex.album(library.other, "Buddha", year=1994), *library.paths)
    preview = library.compare()
    assert preview["album_joins"] == []

    def before(method: str, path: str) -> None:
        if method == "GET" and library.plex.edits == 4 and empty in library.plex.albums:
            key = next(k for k, t in library.plex.tracks.items() if "Time" in t["title"])
            library.plex.tracks[key]["album"] = empty

    library.plex.before = before
    result = library.send(preview)

    assert library.plex.merges == [] and library.plex.album_of(library.paths[3]) == empty
    assert _said(result, preview) == (IN_PIECES, [("Buddha", IN_PIECES)])


def test_a_song_that_left_its_album_before_the_sync_proves_nothing(library: Library) -> None:
    """The comparison is up to 5 minutes old; the album of each song is read once more."""

    library.put(library.plex.album(library.other, "Buddha", year=1994), *library.paths)
    preview = library.compare()
    moved = library.plex.album(library.other, "Something else", year=1994)
    next(iter(library.plex.tracks.values()))["album"] = moved

    result = library.send(preview)

    assert library.plex.merges == []
    assert _said(result, preview) == (IN_PIECES, [("Buddha", IN_PIECES)])


@pytest.mark.parametrize("silent", ["albums", "songs"])
def test_without_an_answer_of_plex_nothing_is_proved(
    library: Library, monkeypatch: pytest.MonkeyPatch, silent: str
) -> None:
    library.put(library.plex.album(library.other, "Buddha", year=1994), *library.paths)
    preview = library.compare()
    client = library.service._configured_plex()[1]
    read = client.list_tracks_by_rating_keys

    def no_answer(*args: Any, **options: Any) -> Any:
        # The songs are asked for once before the first request, and once after the last.
        if silent == "albums" or library.plex.edits == 0:
            raise PlexIntegrationError("Plex did not answer.")
        return read(*args, **options)

    name = "list_albums" if silent == "albums" else "list_tracks_by_rating_keys"
    monkeypatch.setattr(client, name, no_answer)
    result = library.send(preview)

    assert library.plex.edits == 4, "the update itself goes on"
    assert library.plex.merges == []
    assert _said(result, preview) == (IN_PIECES, [("Buddha", IN_PIECES)])


def _stopped_after(library: Library, edits: int) -> Callable[[], bool]:
    return lambda: library.plex.edits >= edits


@pytest.mark.parametrize("edits", [1, 2, 4])
def test_a_stop_says_what_is_in_pieces(library: Library, edits: int) -> None:
    """One song that left makes it two albums."""

    library.put(library.plex.album(library.other, "Buddha", year=1994), *library.paths)
    preview = library.compare()

    result = library.send(preview, is_cancelled=_stopped_after(library, edits))

    done = library.plex.edits
    assert result["cancelled"] and library.plex.merges == [] and done >= edits
    assert split_albums(result).text() == IN_PIECES
    assert cancelled_text(result).endswith(f"{IN_PIECES} {msg.PLEX_SYNC_LOOK_AGAIN()}")
    title, songs = library.activity()
    assert "Compare again to put it together" in title
    assert sum(IN_PIECES in one for one in songs.values()) == done, songs


def test_after_an_end_in_between_activity_says_it_for_each_song(library: Library) -> None:
    """BeatNeat ends after the third song: nothing after it can write the result."""

    class Ended(BaseException):
        pass

    library.put(library.plex.album(library.other, "Buddha", year=1994), *library.paths)
    preview = library.compare()

    def before(_method: str, _path: str) -> None:
        if library.plex.edits >= 3:
            raise Ended

    library.plex.before = before
    with pytest.raises(Ended):
        library.send(preview)

    library.plex.before = WatchedPlex.before
    _title, songs = library.activity()
    assert library.plex.merges == []
    assert sum(IN_PIECES in said for said in songs.values()) >= 2, songs


@pytest.mark.parametrize("interrupted", [False, True])
def test_restart_uses_the_first_listing_without_permission_to_join(
    library: Library, interrupted: bool
) -> None:
    """A new worker has only the run identifier, fresh confirmation and durable receipts."""
    old = library.plex.album(library.other, "Buddha", year=1994)
    library.plex.scanner_albums["/music/Blink 182/Buddha"] = old
    paths = list(map(str, library.paths))
    run = "a" * 32

    class Ended(BaseException):
        pass

    def execute(segment: int) -> dict[str, Any]:
        preview = library.compare()
        # A new confirmation leaves out any join into the first song's new album.
        arguments = {"paths": paths, "confirmation_id": preview["confirmation_id"]}
        if segment > 1:
            arguments["leave_out"] = {path: ["album_merge"] for path in paths}
        controls = SimpleNamespace(
            run_id="b" * 32 if interrupted and segment > 1 else run,
            segment=segment,
            resumed_from=run if interrupted and segment > 1 else None,
            # A crash must reach the next request. A cooperative stop can
            # otherwise finish the segment before the interruption fires.
            hooks=lambda _: {
                "is_cancelled": lambda: (
                    not (interrupted and segment == 1)
                    and segment < 3
                    and library.plex.edits >= segment
                )
            },
        )
        return library.service.invoke("plex.sync.execute", arguments, controls=controls)

    def stop(_method: str, _path: str) -> None:
        if library.plex.edits >= 1:
            raise Ended

    if interrupted:
        library.plex.before = stop
        with pytest.raises(Ended):
            execute(1)
        library.plex.before = WatchedPlex.before
    else:
        assert execute(1)["cancelled"]
    assert 0 < library.plex.edits < len(paths)
    first_piece = set(library.albums()) - {old}
    assert execute(2)["cancelled"]
    assert library.plex.edits >= 2
    result = execute(3)

    assert first_piece < set(library.albums())
    assert split_albums(result).paths == set(paths)
    assert {row["before"] for row in result["album_locations"]} == {old}
    assert {row["after"] for row in result["album_locations"]} == set(library.albums())
    assert len(result["album_splits"]) == 1 and not result["songs_apart"]


def test_lost_writer_reply_keeps_the_scan_listing_before_the_first_edit(library: Library) -> None:
    old = library.plex.album(library.other, "Buddha", year=1994)
    library.plex.scanner_albums["/music/Blink 182/Buddha"] = old
    review = replace(sync_review(library.compare()), cuts=(len(library.paths),))

    def run(operation: str, arguments: dict[str, Any], **options: Any) -> dict[str, Any]:
        if operation == "plex.sync.preview":
            return library.compare()
        controls = SimpleNamespace(
            run_id="c" * 32,
            hooks=lambda _: {"is_cancelled": _stopped_after(library, 1)},
        )
        options["on_document"]({"run_id": controls.run_id, "status": "running"})
        Context().run(library.service.invoke, operation, arguments, controls=controls)
        raise DesktopServerDisconnected("Lost reply")

    holder = _SyncService(
        lambda: library.service, server_factory=lambda: SimpleNamespace(run_operation=run)
    )
    holder.use_server = True
    paused = send_parts(
        Sending(review, review.changing),
        _PartCalls(holder, lambda: False),
        lambda *_: None,
        stopped=lambda: False,
    )
    assert isinstance(paused.failure, DesktopServerDisconnected)
    assert set(paused.first) == set(map(str, library.paths))
    assert {start.home for start in paused.first.values()} == {old}
    assert len(paused.stopped["part_sent_paths"]) == library.plex.edits


def test_a_song_that_plex_did_not_move_leaves_the_album_split(library: Library) -> None:
    """One request failed: the others are together, but not with that song."""

    library.put(library.plex.album(library.other, "Buddha", year=1994), *library.paths)
    preview = library.compare()
    edit = library.plex._edit

    def refused(query: dict[str, list[str]]) -> None:
        if "album.title.value" in query and query["id"][0] == list(library.plex.tracks)[-1]:
            raise PlexIntegrationError("Plex refused it.")
        edit(query)

    library.plex._edit = refused  # type: ignore[method-assign]
    result = library.send(preview)

    assert library.plex.edits == 3 and len(library.albums()) == 2
    assert _said(result, preview) == (IN_PIECES, [("Buddha", IN_PIECES)])


class _Parts:
    """The page's way to the service: one part, which ``stop`` can end."""

    def __init__(self, library: Library) -> None:
        self.library = library
        self.stop: Callable[[], bool] = lambda: False

    def compare(self, paths: Sequence[Path], _progress: Any) -> dict[str, Any]:
        return self.library.compare(list(paths))

    def list_tracks_by_rating_keys(self, keys: Sequence[str]) -> tuple[PlexTrack, ...]:
        return self.library.service._configured_plex()[1].list_tracks_by_rating_keys(keys)

    def send(
        self,
        paths: Sequence[Path],
        confirmation: str,
        leave_out: Mapping[str, Sequence[str]],
        _progress: Any,
    ) -> dict[str, Any]:
        fields = {Path(path): list(names) for path, names in leave_out.items()}
        return self.library.send(
            {"confirmation_id": confirmation},
            list(paths),
            leave_out=fields,
            is_cancelled=self.stop,
        )

    def reached(self, _failure: Exception) -> bool:
        return True


def test_continue_sends_the_rest_and_says_what_stays_in_pieces(library: Library) -> None:
    """The rest finds an album of that name: the piece that the first run left. No row named it,
    and nobody can prove any more whose it is. It is all sent, but only the rest comes together."""

    library.put(library.plex.album(library.other, "Buddha", year=1994), *library.paths)
    review = sync_review(library.compare())
    sending = Sending(replace(review, cuts=(len(review.tracks),)), review.changing)
    parts = _Parts(library)
    parts.stop = _stopped_after(library, 1)
    paused = send_parts(
        sending, parts, lambda *_args: None, stopped=lambda: library.plex.edits >= 1
    )
    begun = [path for path in library.paths if library.plex.artist_of(path) == library.blink]
    assert not paused.done and paused.outcome["cancelled"] and 0 < len(begun) < 4
    parts.stop = lambda: False

    done = send_parts(paused, parts, lambda *_args: None, stopped=lambda: False)

    assert done.done and not done.failure and library.plex.edits == 4
    # Of the rest nothing is left out. (The song that was moved lost its date with it.)
    assert {Path(review.tracks[track].path) for track in done.left} <= set(begun)
    [rest] = library.albums(*[path for path in library.paths if path not in begun])
    assert rest not in library.albums(*begun), "nothing that was there took part in a merge"
    assert split_albums(done.outcome).text() == IN_PIECES
    title, details = library.activity()
    assert "put it back together" not in title
    assert all(IN_PIECES in details[path.name] for path in library.paths), title
    # A new comparison lists the merge, for the person's own tick.
    again = library.compare()
    assert again["album_split_merges"] and sync_review(again).merging


def test_a_new_comparison_after_a_stop_names_the_piece(library: Library) -> None:
    """Now the rows say which album the rest joins, so the tick is for that one."""

    library.put(library.plex.album(library.other, "Buddha", year=1994), *library.paths)
    library.send(library.compare(), is_cancelled=_stopped_after(library, 1))
    rest = library.compare()
    assert {row.joins for row in sync_review(rest).rows if row.chip == "album_artist"} == {JOINS}

    result = library.send(rest)

    assert len(library.albums()) == 1 and _said(result, rest) == ("", [])


# -- the album that the confirmed rows name -------------------------------------------------------


def _joining(library: Library) -> tuple[str, dict[str, Any]]:
    """Two songs are in "Buddha", two come from another album, and their rows name "Buddha"."""

    there = library.put(library.plex.album(library.blink, "Buddha", year=1994), *library.paths[:2])
    library.put(library.plex.album(library.other, "Buddha", year=1994), *library.paths[2:])
    preview = library.compare()
    assert {row.joins for row in sync_review(preview).rows if row.chip == "album_artist"} == {JOINS}
    assert preview["album_joins"] == [
        {"path": str(path), "album": "Buddha", "album_rating_key": there}
        for path in library.paths[2:]
    ]
    return there, preview


def test_the_named_album_takes_the_songs_in_and_keeps_its_key(library: Library) -> None:
    there, preview = _joining(library)

    result = library.send(preview)

    assert library.albums() == [there]
    assert all(there not in duplicates for _primary, duplicates in library.plex.merges)
    assert _said(result, preview) == ("", []), "that is what the rows said"


def test_one_song_alone_joins_the_named_album(library: Library) -> None:
    there = library.put(library.plex.album(library.blink, "Buddha", year=1994), *library.paths[:3])
    library.put(library.plex.album(library.other, "Buddha", year=1994), library.paths[3])
    preview = library.compare()

    result = library.send(preview)

    assert library.albums() == [there] and _said(result, preview) == ("", [])


def test_songs_without_an_album_title_in_plex_join_the_named_album(library: Library) -> None:
    there = library.put(library.plex.album(library.blink, "Buddha", year=1994), *library.paths[:2])
    library.put(library.plex.album(library.other, "[Unknown Album]"), *library.paths[2:])
    preview = library.compare()
    assert {joined["album_rating_key"] for joined in preview["album_joins"]} == {there}

    result = library.send(preview)

    assert library.albums() == [there] and _said(result, preview) == ("", [])


def test_songs_without_an_album_title_in_plex_were_no_album(library: Library) -> None:
    """Without a named album they are only side by side: nothing proves that they are one."""

    library.put(library.plex.album(library.other, "[Unknown Album]"), *library.paths)
    preview = library.compare()

    result = library.send(preview)

    assert library.plex.merges == [] and TOGETHER not in split_albums(result).text()
    assert any(row.kind == "needs" for row in needs_review(result, sync_review(preview)).rows)


def test_a_row_without_the_sentence_never_leads_into_an_album_that_was_there(
    library: Library,
) -> None:
    """Only two songs were compared, so no row can name the album that Plex has beside them."""

    library.put(library.plex.album(library.blink, "Buddha", year=1994), *library.paths[:2])
    library.put(library.plex.album(library.other, "Buddha", year=1994), *library.paths[2:])
    there = library.albums(*library.paths[:2])
    chosen = library.paths[2:]
    preview = library.compare(chosen)
    assert preview["album_joins"] == [] and {row.joins for row in sync_review(preview).rows} == {""}

    result = library.send(preview, chosen)

    # The songs are one album again, and that one stays beside the other.
    assert library.albums(*library.paths[:2]) == there
    assert len(library.albums(*chosen)) == 1 and library.albums(*chosen) != there
    assert _said(result, preview) == (TOGETHER, [])


def test_two_albums_of_one_name_take_nothing_in(library: Library) -> None:
    """Both share the folder: the row names none, and the song stays apart from both."""

    first = library.put(library.plex.album(library.blink, "Buddha", year=1994), library.paths[0])
    second = library.put(library.plex.album(library.blink, "Buddha", year=1994), library.paths[1])
    library.put(library.plex.album(library.other, "Buddha", year=1994), *library.paths[2:])
    preview = library.compare()
    assert preview["album_joins"] == [] and not any(row.joins for row in sync_review(preview).rows)

    result = library.send(preview, leave_out={p: ["album_merge"] for p in library.paths[:2]})

    assert library.albums(*library.paths[:2]) == sorted([first, second])
    assert not {first, second}.intersection(library.albums(*library.paths[2:]))
    assert all(
        not {first, second}.intersection([primary, *duplicates])
        for primary, duplicates in library.plex.merges
    )
    text, rows = _said(result, preview)
    assert text == IN_PIECES and rows, "it does not call that one album"


def test_a_ticked_merge_goes_on_beside_songs_that_stay_apart(library: Library) -> None:
    """The person ticked the merge of the two albums. The moved songs are not part of it."""

    first = library.put(library.plex.album(library.blink, "Buddha", year=1994), library.paths[0])
    second = library.put(library.plex.album(library.blink, "Buddha", year=1994), library.paths[1])
    library.put(library.plex.album(library.other, "Buddha", year=1994), *library.paths[2:])
    preview = library.compare()
    [listed] = preview["album_split_merges"]
    assert set(listed["paths"]) == set(map(str, library.paths[:2]))

    result = library.send(preview)

    [together] = library.albums(*library.paths[:2])
    [apart] = library.albums(*library.paths[2:])
    assert together in {first, second} and apart not in {first, second}
    assert _said(result, preview) == (IN_PIECES, [("Buddha", IN_PIECES)])


def test_a_second_album_of_the_name_outside_the_comparison_keeps_them_apart(
    library: Library,
) -> None:
    second = library.plex.album(library.blink, "Buddha", year=2001)
    library.foreign(second)
    there, preview = _joining(library)

    result = library.send(preview)

    own = msg.PLEX_SYNC_OWN_ALBUM(n=2)
    assert library.albums(*library.paths[:2]) == [there]
    [apart] = library.albums(*library.paths[2:])
    assert apart not in {there, second}
    assert _said(result, preview) == (own, [("Buddha", own)])


@pytest.mark.parametrize("change", ["a new song", "a song less", "another key", "at the last look"])
def test_a_named_album_that_changed_takes_nothing_in(library: Library, change: str) -> None:
    there, preview = _joining(library)
    looks: list[str] = []

    def before(method: str, path: str) -> None:
        if method != "GET" or library.plex.edits < 2 or library.plex.before is not before:
            return
        if change == "at the last look":
            looks.append(path) if path == f"/library/metadata/{there}/children" else None
            if len(looks) < 2:
                return
        library.plex.before = WatchedPlex.before
        if change in {"a new song", "at the last look"}:
            library.foreign(there)
        elif change == "a song less":
            key = next(k for k, t in library.plex.tracks.items() if t["album"] == there)
            library.plex.tracks[key]["album"] = library.plex.album(library.blink, "Live", year=1994)
        else:
            renewed = library.plex.album(library.blink, "Buddha", year=1994)
            for track in library.plex.tracks.values():
                if track["album"] == there:
                    track["album"] = renewed
            del library.plex.albums[there]

    library.plex.before = before
    result = library.send(preview)

    assert library.plex.before is not before, "the change came"
    own = msg.PLEX_SYNC_OWN_ALBUM(n=2)
    [apart] = library.albums(*library.paths[2:])
    assert apart not in library.albums(*library.paths[:2])
    assert all(primary != there for primary, _duplicates in library.plex.merges)
    assert _said(result, preview) == (own, [("Buddha", own)])
    title, songs = library.activity()
    assert "Plex keeps 2 songs in an album of their own." in title
    assert sum(msg.PLEX_SYNC_OWN_ALBUM(n=1) in said for said in songs.values()) == 2, songs


def test_the_page_asks_again_when_the_row_would_mean_another_album(library: Library) -> None:
    """The same words, another key: the tick was for the album that was compared."""

    there, preview = _joining(library)
    shown = sync_review(preview)
    chosen = shown.changing
    assert shown.recheck(chosen, sync_review(library.compare())).changed == frozenset()
    renewed = library.plex.album(library.blink, "Buddha", year=1994)
    for track in library.plex.tracks.values():
        if track["album"] == there:
            track["album"] = renewed

    again = sync_review(library.compare())

    assert {row.joins for row in again.rows if row.chip == "album_artist"} == {JOINS}
    assert shown.recheck(chosen, again).changed == chosen


def test_with_merging_off_nothing_is_merged_or_claimed(library: Library) -> None:
    library.put(library.plex.album(library.other, "Buddha", year=1994), *library.paths)
    settings = library.service._settings().model_copy(
        update={"plex_merge_sync_album_splits": False}
    )
    _settings, client, mapper = library.service._configured_plex()
    library.service._settings = lambda: settings  # type: ignore[method-assign]
    library.service._configured_plex = lambda **_: (settings, client, mapper)  # type: ignore[method-assign]
    preview = library.compare()

    result = library.send(preview)

    assert library.plex.merges == [] and library.plex.edits == 4
    assert split_albums(result).text() == ""


# -- a song that the person did not see in that album ---------------------------------------------


def _late(library: Library) -> tuple[str, Path, SyncReview]:
    """Three songs are in "Buddha". Plex does not list the last one yet when the person compares
    and ticks it, and lists it in another album right after."""

    *known, late = library.paths
    there = library.put(library.plex.album(library.blink, "Buddha", year=1994), *known)
    review = sync_review(library.compare())
    assert [(row.kind, row.joins) for row in review.sent] == [("new", "")]
    library.put(library.plex.album(library.other, "Buddha", year=1994), late)
    [joined] = library.compare()["album_joins"]
    assert (joined["path"], joined["album_rating_key"]) == (str(late), there)
    return there, late, review


@pytest.mark.parametrize("in_parts", [True, False])
def test_a_song_that_plex_listed_after_the_comparison_joins_nothing(
    library: Library, in_parts: bool
) -> None:
    """A merge has no Undo, and no row ever said that this song goes into that album."""

    there, late, review = _late(library)

    if in_parts:
        sending = Sending(replace(review, cuts=(len(review.tracks),)), review.changing)
        done = send_parts(sending, _Parts(library), lambda *_args: None, stopped=lambda: False)
        assert done.done and not done.failure and not done.left
        result = done.outcome
    else:
        newer = library.compare()
        again = review.recheck(review.changing, sync_review(newer))
        assert not again.changed and not any(row.joins for row in again.review.sent)
        left = {Path(path): fields for path, fields in again.review.left_fields().items()}
        result = library.send(newer, leave_out=left)

    # It has its values, and an album of its own. The result says what to do about it.
    assert library.plex.artist_of(late) == library.blink
    assert library.plex.merges == [] and library.plex.album_of(late) != there
    assert split_albums(result).text() == OWN_ALBUM
    title, songs = library.activity()
    assert OWN_ALBUM in title, (title, songs)
    # What it says is true: the next comparison lists the merge, for the person's own tick.
    assert library.compare()["album_split_merges"]


@pytest.mark.parametrize("filed", ["another album", "its album"])
def test_a_song_that_plex_finds_during_the_update_joins_nothing(
    library: Library, filed: str
) -> None:
    """The scan that the update asks for lists it. If Plex files it into its album, all is well."""

    *known, late = library.paths
    there = library.put(library.plex.album(library.blink, "Buddha", year=1994), *known)
    other = library.plex.album(library.other, "Buddha", year=1994)
    library.plex.scanner_albums["/music/Blink 182/Buddha"] = (
        there if filed == "its album" else other
    )
    preview = library.compare()
    assert [row.kind for row in sync_review(preview).sent] == ["new"]

    result = library.send(preview)

    assert library.plex.merges == [] and library.plex.artist_of(late) == library.blink
    assert (library.plex.album_of(late) == there) is (filed == "its album")
    assert split_albums(result).text() == ("" if filed == "its album" else OWN_ALBUM)


def test_a_merge_that_the_person_left_out_still_leaves_the_moved_songs_one_album(
    library: Library,
) -> None:
    there, preview = _joining(library)
    everything = {path: ["album_merge"] for path in library.paths}

    result = library.send(preview, leave_out=everything)

    [apart] = library.albums(*library.paths[2:])
    assert apart != there and library.albums(*library.paths[:2]) == [there]
    assert split_albums(result).text() == IN_PIECES


# -- what the result counts -----------------------------------------------------------------------


@pytest.fixture
def discs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Library]:
    """Two songs on the first disc, one on the second, which has another folder and date."""

    monkeypatch.setattr(splits, "SplittingPlex", WatchedPlex)
    songs = [("CD1", "Carousel", "1994-01"), ("CD1", "Strings", "1994-01")]
    songs += [("CD2", "Time", "1996-05")]
    opened = Library(
        tmp_path,
        {
            f"Buddha/{disc}/{title}.mp3": {
                "title": title,
                "artist": "Blink",
                "album_artist": "Blink",
                "date": date,
            }
            for disc, title, date in songs
        },
    )
    yield opened
    opened.service.close()
    invalidate_album_catalog_cache()


def _date(path: Path, date: str) -> None:
    tags = ID3(path)
    tags.setall("TDRC", [TDRC(encoding=3, text=[date])])
    tags.save(path, v2_version=3)


def test_a_disc_that_may_not_join_is_counted_too(discs: Library) -> None:
    """The first disc's song joins "Buddha", as its row says. The second disc's row names no
    album, so that song stays apart: they were one album, and now they are two. What the result
    says to do about it is true: with one date a new comparison lists the merge."""

    first, second, third = discs.paths
    there = discs.put(discs.plex.album(discs.blink, "Buddha", year=1994), first)
    discs.put(discs.plex.album(discs.other, "Buddha", year=1994), second, third)
    preview = discs.compare()
    assert [joined["path"] for joined in preview["album_joins"]] == [str(second)]

    result = discs.send(preview)

    assert discs.albums(first, second) == [there] and discs.plex.album_of(third) != there
    dates = msg.PLEX_SYNC_IN_PIECES_DATES(n=1)
    assert _said(result, preview) == (dates, [("Buddha", dates)])
    [split] = result["album_splits"]
    assert set(split["source_paths"]) == {str(second), str(third)} and split["needs_one_date"]
    title, songs = discs.activity()
    assert dates in title and all(dates in songs[song] for song in ("Strings.mp3", "Time.mp3"))
    assert not discs.compare()["album_split_merges"], "nothing to tick: the dates differ"

    _date(third, "1994-01")
    discs.service.scan(roots=[third.parents[2]])
    again = discs.compare()
    assert again["album_split_merges"]
    discs.send(again)
    assert discs.albums() == [there]


def test_a_late_song_of_another_date_says_so(discs: Library) -> None:
    """Plex lists it after the comparison, in the folder of the album that it belongs to."""

    first, second, third = discs.paths
    _date(second, "1996-05")
    discs.service.scan(roots=[third.parents[2]])
    discs.put(discs.plex.album(discs.blink, "Buddha", year=1994), first)
    discs.plex.scanner_albums["/music/Buddha/CD1"] = discs.plex.album(discs.other, "Buddha")
    preview = discs.compare([first, second])

    result = discs.send(preview, [first, second])

    assert discs.plex.merges == [] and len(discs.albums(first, second)) == 2
    assert split_albums(result).text() == msg.PLEX_SYNC_OWN_ALBUM_DATE(n=1)
    assert not discs.compare([first, second])["album_split_merges"]


def test_a_change_of_a_song_that_was_there_does_not_undo_the_join(library: Library) -> None:
    """After the comparison one song of the named album gets another title in Plex. The others
    still join their album, and nothing is sent for that one: nobody saw the change."""

    there, preview = _joining(library)
    review = sync_review(preview)
    known = next(k for k, song in library.plex.tracks.items() if song["album"] == there)
    library.plex.tracks[known]["title"] = "Someone changed it"
    sending = Sending(replace(review, cuts=(len(review.tracks),)), review.changing)

    done = send_parts(sending, _Parts(library), lambda *_args: None, stopped=lambda: False)

    assert done.done and not done.failure and not done.left
    assert library.albums() == [there] and split_albums(done.outcome).text() == ""
    assert library.plex.tracks[known]["title"] == "Someone changed it"


def test_the_count_is_what_plex_answers_after_the_last_request(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every merge was verified, and then Plex takes a song out again."""

    library.put(library.plex.album(library.other, "Buddha", year=1994), *library.paths)
    preview = library.compare()
    merge = MovedAlbums.put_together

    def and_then(*args: Any, **options: Any) -> list[dict[str, Any]]:
        outcomes = merge(*args, **options)
        assert [outcome["outcome"] for outcome in outcomes] == ["verified"]
        assert len(library.albums()) == 1
        song = next(iter(library.plex.tracks.values()))
        song["album"] = library.plex.album(library.blink, "Buddha")
        return outcomes

    monkeypatch.setattr(MovedAlbums, "put_together", and_then)

    result = library.send(preview)

    assert len(library.albums()) == 2 and _said(result, preview) == (
        IN_PIECES,
        [("Buddha", IN_PIECES)],
    )


def test_missing_final_album_names_the_song_even_after_a_verified_merge(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    library.put(library.plex.album(library.other, "Buddha", year=1994), *library.paths)
    preview = library.compare()
    key = preview["preview"]["comparisons"][0]["rating_key"]
    client = library.service._configured_plex()[1]
    read = client.list_tracks_by_rating_keys

    def incomplete(*args: Any, **options: Any) -> Any:
        tracks = read(*args, **options)
        if library.plex.merges:
            return tuple(track for track in tracks if track.rating_key != key)
        return tracks

    monkeypatch.setattr(client, "list_tracks_by_rating_keys", incomplete)
    result = library.send(preview)
    assert result["status"] == "attention" and not split_albums(result).together
    assert result["album_unconfirmed"] == [str(library.paths[0])]
    assert str(library.paths[0]) not in read_back(result).matched
    assert msg.PLEX_SYNC_ALBUM_UNKNOWN() in library.activity()[1][library.paths[0].name]


# -- several parts of one update ------------------------------------------------------------------


@pytest.mark.parametrize("stop", [False, True])
def test_an_album_that_two_parts_compared_is_sent_with_the_first(
    library: Library, stop: bool
) -> None:
    library.put(library.plex.album(library.other, "Buddha", year=1994), *library.paths)
    review = sync_review(library.compare())
    sending = Sending(replace(review, cuts=(2, len(review.tracks))), review.changing)
    parts = _Parts(library)
    steps: list[tuple[int, int]] = []

    def progress(done: int, total: int, _text: str) -> None:
        steps.append((done, total))

    if stop:
        parts.stop = _stopped_after(library, 4)
        sending = send_parts(sending, parts, progress, stopped=lambda: library.plex.edits >= 4)
        assert not sending.done and split_albums(sending.outcome).text() == IN_PIECES
        parts.stop = lambda: False
    done = send_parts(sending, parts, progress, stopped=lambda: False)

    assert done.done and not done.failure and library.plex.edits == 4
    assert [done.part(at) for at in range(2)] == [[0, 1, 2, 3], []]
    assert steps == sorted(steps) and steps[-1] == (4, 4)
    if not stop:
        assert len(library.albums()) == 1 and split_albums(done.outcome).text() == TOGETHER


@pytest.mark.parametrize("ticked", [True, False])
def test_the_named_album_is_compared_along_also_with_changes_of_its_own(
    library: Library, ticked: bool
) -> None:
    """Two songs join "Buddha". Its own two songs have another title in Plex: the part after this
    one sends the titles, or nobody ticked them."""

    movers, known = library.paths[:2], library.paths[2:]
    there = library.put(library.plex.album(library.blink, "Buddha", year=1994), *known)
    library.put(library.plex.album(library.other, "Buddha", year=1994), *movers)
    mine = [song for song in library.plex.tracks.values() if song["album"] == there]
    for song in mine:
        song["title"] = "Someone changed it"
    review = sync_review(library.compare())
    assert [track.path for track in review.tracks] == [str(path) for path in library.paths]
    chosen = review.changing if ticked else frozenset({0, 1})
    sending = Sending(replace(review, cuts=(2, 4)), chosen)

    done = send_parts(sending, _Parts(library), lambda *_args: None, stopped=lambda: False)

    assert done.done and not done.failure and not done.left
    assert library.albums() == [there] and split_albums(done.outcome).text() == ""
    assert ("Someone changed it" in {song["title"] for song in mine}) is not ticked
    assert set(done.outcome["sent_paths"]) == {review.tracks[track].path for track in chosen}
    back = read_back(done.outcome, review)
    assert back.open == 0 and back.matched == set(done.outcome["sent_paths"])


def test_two_discs_without_a_date_are_named_whole_after_a_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first run moved the one, the second the other. Neither knew both of them."""

    monkeypatch.setattr(splits, "SplittingPlex", WatchedPlex)
    library = Library(
        tmp_path,
        {
            f"Buddha/CD{disc}/Song {disc}.mp3": {
                "title": f"Song {disc}",
                "artist": "Blink",
                "album_artist": "Blink",
                "album": "Buddha",
                "date": "",
            }
            for disc in (1, 2)
        },
    )
    try:
        library.put(library.plex.album(library.other, "Buddha"), *library.paths)
        review = sync_review(library.compare())
        parts = _Parts(library)
        parts.stop = _stopped_after(library, 1)
        paused = send_parts(
            Sending(replace(review, cuts=(2,)), review.changing),
            parts,
            lambda *_args: None,
            stopped=lambda: library.plex.edits >= 1,
        )
        assert not paused.done and library.plex.edits == 1
        parts.stop = lambda: False

        done = send_parts(paused, parts, lambda *_args: None, stopped=lambda: False)

        assert done.done and library.plex.edits == 2 and len(library.albums()) == 2
        said = split_albums(done.outcome)
        assert said.text() == msg.PLEX_SYNC_IN_PIECES_DATES(n=1)
        assert said.paths == {str(path) for path in library.paths}
        assert not library.compare()["album_split_merges"], "nothing to tick without a date"
        for path in library.paths:
            _date(path, "1994")
        library.service.scan(roots=[library.paths[0].parents[2]])
        assert library.compare()["album_split_merges"]
    finally:
        library.service.close()
        invalidate_album_catalog_cache()


def test_an_album_that_plex_renames_itself_is_not_the_named_one(library: Library) -> None:
    """The song keeps its album, which now has the name of the one that its row named."""

    there = library.put(library.plex.album(library.blink, "Buddha", year=1994), *library.paths[1:])
    old = library.put(library.plex.album(library.blink, "Demo", year=1994), library.paths[0])
    preview = library.compare()
    assert [joined["album_rating_key"] for joined in preview["album_joins"]] == [there]

    def in_place(*_request: str) -> None:
        if library.plex.edits and library.plex.album_of(library.paths[0]) != old:
            library.renamed(library.paths[0], old)

    library.plex.before = in_place  # type: ignore[method-assign, assignment]
    result = library.send(preview)

    assert library.plex.merges == [] and library.albums() == sorted([there, old])
    assert _said(result, preview) == (OWN_ALBUM, [("Buddha", OWN_ALBUM)])
    assert library.compare()["album_split_merges"], "a new comparison lists the merge"


def test_the_parts_of_an_update_never_add_up_to_a_whole_album() -> None:
    def part(together: bool, *paths: str) -> dict[str, Any]:
        release = {"album_artist": "Blink", "album": "Buddha"}
        return {
            "album_rating_key": "7",
            "release": release,
            "source_paths": list(paths),
            "together": together,
        }

    one = split_albums({"album_splits": [part(True, "a", "b")]})
    assert one.text() == TOGETHER and not one.paths
    two = split_albums({"album_splits": [part(True, "a", "b"), part(True, "c", "d")]})
    assert two.text() == IN_PIECES and two.paths == {"a", "b", "c", "d"}
    assert split_albums({}).text() == ""
