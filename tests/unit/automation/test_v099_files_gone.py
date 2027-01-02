"""0.9.9: one rule for the files of the Library that no check opens (``db/left_out_files``).

A file that somebody deleted or moved in the file manager is gone once a complete scan has looked
into its folder: nobody has to check it, so it takes no all-clear away and is never "not checked".
A file whose drive, share or folder did not answer is unreachable, and one the scan could not read
failed: nothing is known of either. Synthetic files only, and real scans of them.
"""

from __future__ import annotations

import errno
import os
import shutil
import sys
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, update

from beatneat.application.cover_facts import (
    cover_facts_coverage,
    left_out_of_library,
    library_scope,
)
from beatneat.application.credits_audit import WriteJournal, credit_files
from beatneat.application.duplicate_service import DuplicateAnalysisService
from beatneat.application.missing_albums import artist_left_out
from beatneat.application.release_id_audit import written_files
from beatneat.application.repair_candidates import count_out_of_reach, repair_candidates
from beatneat.application.research_outcomes import read_filtered_scope
from beatneat.application.scan_service import ScanService
from beatneat.application.tool_states import read_tool_states
from beatneat.application.unchecked_files import read_unchecked_counts, unchecked_by_tool
from beatneat.audio.media import inspect_media
from beatneat.audio.synthetic_media import mp4_aac_bytes
from beatneat.automation.integrity_check_results import integrity_coverage
from beatneat.automation.musicbrainz_recheck_runs import MusicBrainzRecheckRuns
from beatneat.automation.plex_sync_coverage import folders_left_out
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db import repositories
from beatneat.db.decode_verify_repository import summary_in
from beatneat.db.inventory_scope import MISSING_FROM_SCAN_REASON, UNREACHABLE_AT_SCAN_REASON
from beatneat.db.left_out_files import UNUSABLE_STATES, LeftOut, LeftOutFiles, left_out_files
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal
from beatneat.domain.library import InventoryFilter
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.ui.tool_catalog import TOOLS_BY_KEY

_RECORD = InventoryRecordModel
_ARTIST = "Tide Pool"
_REMOVED = "Moved to the recovery folder from duplicate evidence."


class _Library:
    """Two saved folders ("a drive" each), two albums of two songs in both."""

    def __init__(self, tmp_path: Path) -> None:
        self.here, self.there = tmp_path / "Here", tmp_path / "There"
        self.roots = [self.here, self.there]
        for root in self.roots:
            for album in ("Low Tide", "High Tide"):
                folder = root / "Tide Pool" / album
                folder.mkdir(parents=True)
                for name in ("one", "two"):
                    song = mp4_aac_bytes(seconds=1.0, kbps=96, title=name)
                    (folder / f"{name}.m4a").write_bytes(song)
        self.service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
        for root in self.roots:
            self.service.add_root(root)
        self.scan()

    def scan(self) -> None:
        self.service.scan(roots=self.roots)

    def song(self, root: Path, album: str = "Low Tide", name: str = "one") -> Path:
        return root / "Tide Pool" / album / f"{name}.m4a"

    def count(self, **scope: Any) -> LeftOutFiles:
        with self.service.session_factory() as session:
            return left_out_files(session, **scope)

    def write(self, path: Path, **values: Any) -> None:
        with self.service.session_factory.begin() as session:
            session.execute(update(_RECORD).where(_RECORD.path == str(path)).values(**values))

    def reasons(self) -> dict[str, str | None]:
        """What the scan wrote down about the files it did not find."""

        with self.service.session_factory() as session:
            rows = session.execute(
                select(_RECORD.path, _RECORD.error_message).where(_RECORD.status == "unavailable")
            )
            return {str(path): message for path, message in rows}


@pytest.fixture
def library(tmp_path: Path) -> Iterator[_Library]:
    library = _Library(tmp_path)
    try:
        yield library
    finally:
        library.service.close()


def _agree(library: _Library) -> LeftOutFiles:
    """The numbers of the whole Library, the same ones from everybody who counts them."""

    counted = library.count()
    with library.service.session_factory() as session:
        rows = LeftOut.of(session)
        for row in session.execute(
            select(_RECORD.path, _RECORD.status, _RECORD.error_message).where(
                _RECORD.status.in_(UNUSABLE_STATES)
            )
        ):
            rows.add(*row)
        decode = summary_in(session)
    covers = cover_facts_coverage(library.service.session_factory)
    assert rows.numbers() == counted
    assert (rows.unread, len(rows.files)) == (counted.unread, counted.unread)
    for found in (
        (decode["gone"], decode["not_found"], decode["scan_errors"]),
        (covers.gone, covers.not_found, covers.scan_errors),
    ):
        assert found == tuple(counted)
    assert covers.unread == counted.unread  # and what is gone stands against nothing
    # Research counts them the same way, for the tracks it can't start with.
    everything = InventoryFilter(include_unavailable=False)
    research = read_filtered_scope(library.service.session_factory, everything)
    assert (research.deleted, research.missing) == (counted.gone, counted.unreachable)
    assert research.not_found == counted.unreachable
    # The files a check opens are all the others, and only they.
    with library.service.session_factory() as session:
        usable = _RECORD.status.not_in(UNUSABLE_STATES)
        others = set(session.scalars(select(_RECORD.path).where(usable)))
        opened = list(session.scalars(select(_RECORD.path).where(*library_scope(session))))
    assert len(opened) == len(others) and set(opened) == others
    assert covers.tracks_in_scope == decode["in_scope"] == len(others)
    return counted


def test_a_deleted_or_moved_file_is_gone_after_the_next_scan(library: _Library) -> None:
    assert _agree(library) == LeftOutFiles()
    library.song(library.here).unlink()
    moved = library.song(library.here, name="two")
    moved.rename(library.here / "Tide Pool" / "elsewhere.m4a")
    shutil.rmtree(library.here / "Tide Pool" / "High Tide")
    library.scan()
    assert _agree(library) == LeftOutFiles(gone=4)
    assert set(library.reasons().values()) == {MISSING_FROM_SCAN_REASON}
    library.scan()  # and it stays so
    assert _agree(library) == LeftOutFiles(gone=4)


def test_a_file_that_is_not_there_is_asked_for_once(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On a share every question costs a round trip, and a whole folder can be gone at once."""

    files = [(n, library.here / "Tide Pool" / "Low Tide" / f"gone {n}.m4a") for n in range(5)]
    asked: list[str] = []
    stat = os.stat

    def counted(path: Any, *args: Any, **options: Any) -> os.stat_result:
        asked.append(Path(path).name)
        return stat(path, *args, **options)

    monkeypatch.setattr(os, "stat", counted)
    found = repositories._absence_reasons(files, (ScanRoot(library.here),))
    monkeypatch.undo()
    assert [reason for _, reason in found] == [MISSING_FROM_SCAN_REASON] * 5
    assert sorted(name for name in asked if name.startswith("gone")) == [
        f"gone {n}.m4a" for n in range(5)
    ]
    assert asked.count("Low Tide") == 2  # before its files and after them


def test_a_drive_that_is_away_proves_nothing(library: _Library, tmp_path: Path) -> None:
    away = tmp_path / "Unplugged"
    library.there.rename(away)
    library.song(library.here).unlink()
    library.scan()
    assert _agree(library) == LeftOutFiles(gone=1, unreachable=4)
    # Its folder answers again, without one of the songs: until a scan has looked, nobody knows.
    library.song(away).unlink()
    away.rename(library.there)
    with library.service.session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(library.there), available=True)
    assert _agree(library) == LeftOutFiles(gone=1, unreachable=4)
    library.scan()
    assert _agree(library) == LeftOutFiles(gone=2)


@pytest.mark.skipif(sys.platform != "win32", reason="a junction is Windows'")
def test_a_folder_that_leads_to_a_drive_that_is_away(library: _Library, tmp_path: Path) -> None:
    import _winapi

    album, away = library.song(library.here).parent, tmp_path / "Unplugged"
    album.rename(away)
    _winapi.CreateJunction(str(away), str(album))
    library.scan()
    assert _agree(library) == LeftOutFiles()
    away.rename(tmp_path / "Pulled")
    library.scan()
    assert _agree(library) == LeftOutFiles(unreachable=2)
    os.rmdir(album)  # the person took the link away
    library.scan()
    assert _agree(library) == LeftOutFiles(gone=2)


@pytest.mark.parametrize(
    ("closed", "error", "expected"),
    [
        ("file", errno.EACCES, LeftOutFiles()),  # it can be there: a Library file as before
        ("file", errno.ELOOP, LeftOutFiles(unreachable=1)),
        ("folder", errno.EACCES, LeftOutFiles(unreachable=1)),
    ],
)
def test_a_place_nobody_may_look_into_proves_nothing(
    library: _Library,
    monkeypatch: pytest.MonkeyPatch,
    closed: str,
    error: int,
    expected: LeftOutFiles,
) -> None:
    song = library.song(library.here)
    song.unlink()
    place, asked = str(song if closed == "file" else song.parent), os.stat

    def stat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if str(path) == place:
            raise OSError(error, "Not today", place)
        return asked(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(repositories.os, "stat", stat)
        library.scan()
    assert set(library.reasons().values()) <= {UNREACHABLE_AT_SCAN_REASON}
    assert _agree(library) == expected
    library.scan()
    assert _agree(library) == LeftOutFiles(gone=1)


def test_a_stopped_scan_calls_no_file_gone(library: _Library) -> None:
    library.song(library.here).unlink()

    class _Stopped:
        def is_cancelled(self) -> bool:
            return True

    scope = OperationScope(roots=tuple(ScanRoot(root) for root in library.roots))
    settings = library.service._settings()
    ScanService.for_settings(
        library.service.session_factory, settings, inspector=inspect_media
    ).scan(scope, cancellation_token=_Stopped())
    # It is a Library file as before, so every check tries to open it and says that it can't.
    assert _agree(library) == LeftOutFiles() and library.reasons() == {}


def test_the_empty_folder_of_a_drive_that_is_not_mounted(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    shutil.rmtree(library.there / "Tide Pool")
    monkeypatch.setattr(repositories, "_MOUNTED_ON_FOLDERS", True)
    library.scan()
    assert _agree(library) == LeftOutFiles(unreachable=4)
    (library.there / "cover.txt").write_text("not empty", encoding="utf-8")
    library.scan()
    assert _agree(library) == LeftOutFiles(gone=4)
    # Windows has no such folders: an empty one was emptied.
    monkeypatch.setattr(repositories, "_MOUNTED_ON_FOLDERS", False)
    shutil.rmtree(library.here / "Tide Pool")
    library.scan()
    assert _agree(library) == LeftOutFiles(gone=8)


def _root_is_away(library: _Library, _song: Path) -> None:
    with library.service.session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(library.here), available=False)


@pytest.mark.parametrize(
    ("status", "message", "also", "expected"),
    [
        ("error", "The tags could not be read.", None, LeftOutFiles(scan_failed=1)),
        ("unavailable", None, None, LeftOutFiles(unreachable=1)),
        ("unavailable", "", None, LeftOutFiles(unreachable=1)),
        ("unavailable", UNREACHABLE_AT_SCAN_REASON, None, LeftOutFiles(unreachable=1)),
        ("unavailable", MISSING_FROM_SCAN_REASON, None, LeftOutFiles(gone=1)),
        # An older version wrote the same for a drive that was away.
        ("unavailable", MISSING_FROM_SCAN_REASON, _root_is_away, LeftOutFiles(unreachable=1)),
        ("unavailable", _REMOVED, None, LeftOutFiles()),
        ("unavailable", _REMOVED, _root_is_away, LeftOutFiles()),
    ],
)
def test_what_a_record_says(
    library: _Library,
    status: str,
    message: str | None,
    also: Callable[[_Library, Path], None] | None,
    expected: LeftOutFiles,
) -> None:
    song = library.song(library.here)
    library.write(song, status=status, error_message=message)
    if also is not None:
        also(library, song)
    assert _agree(library) == expected


def _match(library: _Library, path: Path) -> None:
    """Approve a MusicBrainz proposal and mark it applied, as an Apply leaves it."""

    service = library.service
    with service.session_factory.begin() as session:
        proposal = CandidateProposal(
            provider="musicbrainz-deep-research",
            provider_recording_id="12345678-1234-4234-9234-123456789abc",
            provider_release_id="87654321-4321-4321-8321-cba987654321",
            title=path.stem,
            artist="Tide Pool",
            album=path.parent.name,
            release_group_id=None,
            release_date="2001",
            original_release_date="2001",
            edition=None,
            source_url=None,
            confidence_score=0.97,
            rank=1,
            query_summary="Synthetic",
            retrieved_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
        candidate = IdentificationReviewRepository(session).replace_candidates(path, (proposal,))
        candidate_id = candidate[0].id
    service.approve(path, candidate_id)
    with service.session_factory.begin() as session:
        repository = IdentificationReviewRepository(session)
        decision = repository.get_latest_decision(path)
        assert decision is not None
        repository.mark_decision_applied(path, decision_id=decision.id)


# Who counts the files that a check leaves out: (gone, nothing is known of them).
def _by_the_rows(library: _Library) -> tuple[int, int]:
    with library.service.session_factory() as session:
        rows = LeftOut.of(session)
        for row in session.execute(select(_RECORD.path, _RECORD.status, _RECORD.error_message)):
            rows.add(*row)
    return rows.gone, rows.unread


def _by_full_decode(library: _Library) -> tuple[int, int]:
    with library.service.session_factory() as session:
        found = summary_in(session)
    return found["gone"], found["not_found"] + found["scan_errors"]


def _by_cover_facts(library: _Library) -> tuple[int, int]:
    found = cover_facts_coverage(library.service.session_factory)
    return found.gone, found.unread


def _by_research(library: _Library) -> tuple[int, int]:
    everything = InventoryFilter(include_unavailable=False)
    found = read_filtered_scope(library.service.session_factory, everything)
    return found.deleted, found.missing


def _by_file_endings(library: _Library) -> tuple[int, int]:
    left_out = library.service.content_mismatch_audit()["counts"]["left_out"]
    return left_out["gone"], left_out["count"]


def _by_written_files(files: Callable[..., Any]) -> Callable[[_Library], tuple[int, int]]:
    """These list the files BeatNeat wrote: here it wrote every one that is left out."""

    def count(library: _Library) -> tuple[int, int]:
        with library.service.session_factory() as session:
            unusable = _RECORD.status.in_(UNUSABLE_STATES)
            keys = session.scalars(select(_RECORD.normalized_path).where(unusable)).all()
            left_out = LeftOut.of(session)
        journal = WriteJournal(by_target={key: [] for key in keys})
        files(library.service.session_factory, journal, left_out=left_out)
        return left_out.gone, left_out.unread

    return count


def _by_musicbrainz_check(unread: str) -> Callable[[_Library], tuple[int, int]]:
    def count(library: _Library) -> tuple[int, int]:
        found = MusicBrainzRecheckRuns(library.service).status()["library"]
        assert found["matched_count"] == found["due_count"]
        left_out = found["gone_count"] + found["unavailable_count"]
        # The songs of the files BeatNeat removed itself are in no number.
        assert found["matched_count"] + left_out in {7, 8}
        return found["gone_count"], found[unread]

    return count


def _by_the_sound(away: Callable[[_Library], int]) -> Callable[[_Library], tuple[int, int]]:
    """The pages for the sound name no deleted file, so there is one number to compare."""

    return lambda library: (library.count().gone, away(library))


def _to_repair(library: _Library) -> int:
    kinds = ("mp4_container",)
    return count_out_of_reach(library.service.session_factory, kinds, flagged=False)


def _by_measuring(tool: str) -> Callable[[_Library], tuple[int, int]]:
    """0.9.10: what a measurement of the whole Library would leave out."""

    def count(library: _Library) -> tuple[int, int]:
        scope: dict[str, Any] = {"scope": {"library": True}}
        if tool == "leveling":
            scope = {"request": scope}
        found = library.service.invoke(f"library.{tool}.plan", scope)
        return found["gone_count"], found["out_of_reach_count"]

    return count


def _by_the_moods(library: _Library) -> int:
    """The saved readings of the whole Library say which songs have none."""

    found = library.service.invoke("library.mood.readings", {})["left_open"]["unread"]
    return int(found.get("unavailable", 0))


def _numbers(answer: Mapping[str, Any]) -> tuple[int, int]:
    return answer["gone_count"], answer["out_of_reach_count"]


def _by_genres(order: bool) -> Callable[[_Library], tuple[int, int]]:
    """0.9.10: both checks of the genres, and the count that their page shows before one."""

    def count(library: _Library) -> tuple[int, int]:
        library.service.update_settings({"genre_hierarchy": "prefer_specific"})
        before = _numbers(library.service.invoke("library.genres.read", {"count_only": True}))
        plan = library.service.invoke("library.genres.repair.plan", {"compare_hierarchy": order})
        assert _numbers(plan["stats"]) == before
        return before

    return count


def _by_artist_names(library: _Library) -> tuple[int, int]:
    found = library.service.invoke("library.artist_names.audit", {"refresh": True})
    return _numbers(found["sources"])


def _by_missing_albums(library: _Library) -> tuple[int, int]:
    """0.9.10: the files of one artist; here every song is theirs."""

    return _numbers(artist_left_out(library.service.session_factory, _ARTIST).document())


def _by_plex_folders(library: _Library) -> tuple[int, int]:
    """0.9.10: what a comparison of the saved folders with Plex names, file by file."""

    with library.service.session_factory() as session:
        found = folders_left_out(session, library.roots)
    return len(found["not_found"]), len(found["not_reached"])


def _by_playlist_tags(library: _Library) -> tuple[int, int]:
    """What reading the tags for the playlists says it left out."""

    with library.service.session_factory() as session:
        found = left_out_of_library(session)
    return found.gone, found.unread


def _by_the_trims(library: _Library) -> tuple[int, int]:
    return _numbers(library.service.invoke("audio.trim.findings"))


def _by_conversion(library: _Library) -> tuple[int, int]:
    """0.9.10: what the page of Format conversion says under its choice of files."""

    whole = {"request": {"scope": {"library": True}, "location": "beside"}}
    return _numbers(library.service.invoke("library.convert_formats.plan", whole))


def _by_look_alikes(library: _Library) -> tuple[int, int]:
    """0.9.10: what the page says before a check and after it, and the program's answer."""

    service = DuplicateAnalysisService(library.service.session_factory)
    before, after = service.fingerprint_coverage(), service.list_look_alikes().coverage
    found = library.service.invoke("duplicates.groups.list")
    assert before == after
    assert _numbers(found) == (after.gone, after.gaps.get("unreachable", 0))
    return _numbers(found)


def _by_changed_files(library: _Library) -> tuple[int, int]:
    """0.9.10: what the page says before a check, and the check's own answer. Together the saved
    folders say what the whole Library does."""

    def told(folder: Path | None = None) -> tuple[int, int]:
        scope = {"folder": folder and str(folder)}
        before = library.service.invoke("library.changed_files.preview", scope)
        after = library.service.invoke("library.changed_files.run", scope)
        assert _numbers(before) == _numbers(after)
        return _numbers(after)

    here, there = map(told, library.roots)
    everywhere = told()
    assert everywhere == (here[0] + there[0], here[1] + there[1])
    return everywhere


_COUNTERS: dict[str, Callable[[_Library], tuple[int, int]]] = {
    "the rule": lambda library: (library.count().gone, library.count().unread),
    "the rule, row by row": _by_the_rows,
    "Full decode check": _by_full_decode,
    "Read cover facts": _by_cover_facts,
    "Research": _by_research,
    "MusicBrainz check": _by_musicbrainz_check("unavailable_count"),
    "MusicBrainz check, due": _by_musicbrainz_check("unavailable_due_count"),
    "Credits and Comments": _by_written_files(credit_files),
    "Release IDs": _by_written_files(written_files),
    "Wrong file endings": _by_file_endings,
    "Integrity check": _by_the_sound(
        lambda library: integrity_coverage(library.service.session_factory).away
    ),
    "Repair files": _by_the_sound(_to_repair),
    "Audio leveling": _by_measuring("leveling"),
    "BPM and key": _by_measuring("tempo_key.batch"),
    "Mood": _by_measuring("mood.batch"),
    "Mood, the saved readings": _by_the_sound(_by_the_moods),
    "Genres": _by_genres(order=False),
    "Genres, their order": _by_genres(order=True),
    "Artist names": _by_artist_names,
    "Missing albums": _by_missing_albums,
    "Sync to Plex": _by_plex_folders,
    "Trim song starts and ends": _by_the_trims,
    "Plex playlists, the songs' tags": _by_playlist_tags,
    "Format conversion": _by_conversion,
    "Fingerprint look-alikes": _by_look_alikes,
    "Files that changed by themselves": _by_changed_files,
}


# 0.9.10: which counters are whose, for every tool of the catalog that checks what the Library
# knows about its songs.
_COUNTERS_OF: dict[str, tuple[str, ...]] = {
    "plex_sync": ("Sync to Plex",),
    "playlists": ("Plex playlists, the songs' tags",),
    "artist_names": ("Artist names",),
    "release_ids": ("Release IDs",),
    "credits": ("Credits and Comments",),
    "comment_frames": ("Credits and Comments",),
    "genres": ("Genres", "Genres, their order"),
    "research": ("Research",),
    "missing_albums": ("Missing albums",),
    "musicbrainz_recheck": ("MusicBrainz check", "MusicBrainz check, due"),
    "cover_facts": ("Read cover facts",),
    "integrity": ("Integrity check",),
    "decode_verify": ("Full decode check",),
    "audio_leveling": ("Audio leveling",),
    "audio_trim": ("Trim song starts and ends",),
    "tempo_key": ("BPM and key",),
    "mood": ("Mood", "Mood, the saved readings"),
    "repair_files": ("Repair files",),
    "content_mismatch": ("Wrong file endings",),
    "lossless": ("Format conversion",),
    "look_alikes": ("Fingerprint look-alikes",),
    "changed_files": ("Files that changed by themselves",),
}
# Every other tool, and why no such number belongs to it. A new tool goes here only with a reason
# that a person could read; "it was forgotten" is none.
_NO_COUNTER: dict[str, str] = {
    "plex_artists": "Checks Plex's list; a track that the Library can't tell about is named there.",
    "album_duplicates": "Checks Plex's list; a track without known tags is named there.",
    "sound_workshop": "Checks the selected source files individually before making copies.",
    "split_album": "Counts the long FLAC and WAV files among them. Its own tests check that.",
    "plex_sidecars": "Works on one song that somebody chose, and says when it is not there.",
    "media_servers": "Tells other programs to look again; it checks no song.",
    "rolled_back_approvals": "Goes through old approvals and names each file it can't look at.",
    "folder_art": "Reads the folders themselves and names each one it can't open.",
    "cover_only": "Works on songs that somebody chose, and names each one it can't open.",
    "backup_compare": "Reads the folders of the copy and of the Library, and names each away.",
}


def test_every_tool_names_what_is_out_of_reach_or_has_a_reason_not_to() -> None:
    """0.9.10: the next tool can't miss the rule. It counts like the others (a counter above), or
    its reason is written down here."""

    counted, excused = set(_COUNTERS_OF), set(_NO_COUNTER)
    assert not counted & excused
    assert counted | excused == set(TOOLS_BY_KEY), "a tool without a counter and without a reason"
    named = {name for names in _COUNTERS_OF.values() for name in names}
    assert named == {name for name in _COUNTERS if not name.startswith("the rule")}
    assert all(len(reason) > 20 for reason in _NO_COUNTER.values())


def _deleted(library: _Library, _tmp_path: Path) -> None:
    library.song(library.here).unlink()
    library.scan()


def _folder_deleted(library: _Library, _tmp_path: Path) -> None:
    shutil.rmtree(library.song(library.here).parent)
    library.scan()


def _drive_away(library: _Library, tmp_path: Path) -> None:
    library.there.rename(tmp_path / "Unplugged")
    library.scan()


def _both(library: _Library, tmp_path: Path) -> None:
    library.song(library.here).unlink()
    _drive_away(library, tmp_path)


def _marked(message: str | None) -> Callable[[_Library, Path], None]:
    def mark(library: _Library, _tmp_path: Path) -> None:
        library.write(library.song(library.here), status="unavailable", error_message=message)

    return mark


def _marked_while_away(library: _Library, tmp_path: Path) -> None:
    """An older version wrote for a drive that was away what it wrote for a deleted file."""

    _drive_away(library, tmp_path)
    for path in library.reasons():
        library.write(Path(path), error_message=MISSING_FROM_SCAN_REASON)


@pytest.mark.parametrize(
    ("happens", "expected"),
    [
        pytest.param(lambda *_: None, (0, 0), id="nothing"),
        pytest.param(_deleted, (1, 0), id="a file was deleted"),
        pytest.param(_folder_deleted, (2, 0), id="a folder was deleted"),
        pytest.param(_drive_away, (0, 4), id="its drive is away"),
        pytest.param(_both, (1, 4), id="one deleted, a drive away"),
        pytest.param(_marked(None), (0, 1), id="the record does not say why"),
        pytest.param(_marked(""), (0, 1), id="the record says nothing"),
        pytest.param(_marked_while_away, (0, 4), id="an older version's mark"),
        pytest.param(_marked(_REMOVED), (0, 0), id="BeatNeat removed it"),
    ],
)
def test_every_check_counts_a_missing_file_alike(
    library: _Library,
    tmp_path: Path,
    happens: Callable[[_Library, Path], None],
    expected: tuple[int, int],
) -> None:
    """A deleted file is only named. A file nothing is known of stands against "all right"."""

    library.service.update_settings({"musicbrainz_recheck_age": "every_match"})
    for root in library.roots:
        for album in ("Low Tide", "High Tide"):
            for name in ("one", "two"):
                _match(library, library.song(root, album, name))
                library.write(library.song(root, album, name), artist=_ARTIST)
    happens(library, tmp_path)
    found = {name: count(library) for name, count in _COUNTERS.items()}
    assert found == dict.fromkeys(_COUNTERS, expected)


def test_the_checks_of_the_sound_also_take_what_the_scan_could_not_read(library: _Library) -> None:
    """These are often the damaged files. For them only a file out of reach is not checked without
    a look at it, in the pages, the Tools list and the Library check-up alike."""

    failed, away = library.song(library.here), library.song(library.there)
    library.write(failed, status="error", error_message="Synthetic.")
    library.write(away, status="unavailable", error_message=UNREACHABLE_AT_SCAN_REASON)
    factory = library.service.session_factory
    assert library.count() == LeftOutFiles(unreachable=1, scan_failed=1)

    def unchecked(tool: str) -> tuple[int, int]:
        with factory() as session:
            return unchecked_by_tool(read_unchecked_counts(session))[tool]

    for tool in ("integrity", "repair_files"):
        assert unchecked(tool) == (1, 7)
    assert unchecked("genres")[0] == 2
    assert (integrity_coverage(factory).never_checked, integrity_coverage(factory).away) == (7, 1)
    library.service.recheck_outdated_integrity(which="never_checked")
    for tool in ("integrity", "repair_files"):
        assert unchecked(tool) == (1, 0)
    assert failed in repair_candidates(factory, ("mp4_container",), flagged=False)


def test_a_state_no_version_writes_any_more_proves_nothing(library: _Library) -> None:
    library.write(library.song(library.here), status="missing")
    assert library.count() == LeftOutFiles(unreachable=1)


def test_every_scope_counts_its_own_files(library: _Library) -> None:
    here, there = library.song(library.here), library.song(library.there)
    library.write(here, status="unavailable", error_message=MISSING_FROM_SCAN_REASON)
    library.write(there, status="unavailable", error_message=UNREACHABLE_AT_SCAN_REASON)
    failed = library.song(library.there, "High Tide", "two")
    library.write(failed, status="error")
    assert library.count() == LeftOutFiles(1, 1, 1)
    assert library.count(folder=library.here) == LeftOutFiles(gone=1)
    assert library.count(folder=there.parent) == LeftOutFiles(unreachable=1)
    assert library.count(folder=here.parent.parent / "Low") == LeftOutFiles()  # no such folder
    assert library.count(tracks=[here, str(failed), "Z:/nothing.mp3"]) == LeftOutFiles(1, 0, 1)
    assert library.count(tracks=[]) == LeftOutFiles()
    assert library.count(folder=library.there, tracks=[here, failed]) == LeftOutFiles(0, 0, 1)
    assert library.count(where=[_RECORD.filename.like("two%")]) == LeftOutFiles(0, 0, 1)
    # Out of the Library: nobody waits for its files any more.
    with library.service.session_factory.begin() as session:
        RootRepository(session).delete_root(library.there)
    assert library.count() == LeftOutFiles(gone=1)


@pytest.mark.parametrize("away", [False, True])
def test_the_tools_list_asks_for_attention_only_while_somebody_can_do_something(
    library: _Library, tmp_path: Path, away: bool
) -> None:
    service = library.service
    service.invoke("library.cover_facts.read", {})

    def row() -> tuple[str, str]:
        state = read_tool_states(service.session_factory)["cover_facts"]
        return state.state, state.text

    assert row()[0] == "applied"
    if away:
        library.there.rename(tmp_path / "Unplugged")
    else:
        library.song(library.there).unlink()
    library.scan()
    assert row()[0] == ("ready" if away else "applied")
    assert ("4 not checked" in row()[1]) is away
