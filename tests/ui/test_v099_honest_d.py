"""Sync to Plex says "Plex already matches" only of what was really compared (0.9.9).

One table: every way a track can go uncompared, times every scope of the page. The service is the
real one, over synthetic MP3 files and the in-process Plex of ``test_v0749_plex_album_splits``."""

from __future__ import annotations

import io
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import APIC, ID3
from PIL import Image
from tests.ui import test_v099d_plex_sync as sync
from tests.ui.test_v099d_plex_sync import _item, _page, _path, _result, _Server
from tests.unit.automation import test_v0749_plex_album_splits as splits

from beatneat.application.home_overview import plural
from beatneat.application.plex_integration import PlexIntegrationError, PlexUnavailableError
from beatneat.application.scan_service import ScanService
from beatneat.application.tool_states import ToolState, read_tool_states
from beatneat.automation.desktop_server import (
    DesktopServerDisconnected,
    DesktopServerRefused,
    DesktopServerUnavailable,
)
from beatneat.automation.plex_album_duplicate_operations import invalidate_album_catalog_cache
from beatneat.automation.plex_sync_coverage import not_compared
from beatneat.db.inventory_scope import (
    MISSING_FROM_SCAN_REASON,
    UNREACHABLE_AT_SCAN_REASON,
    normalize_path,
)
from beatneat.db.library_coverage_repository import LIBRARY_SCAN_COVERAGE_KEY
from beatneat.db.models import AppSettingModel, InventoryRecordModel, ScanJobModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.db.writer_lease import LeaseHolder
from beatneat.messages import display_date
from beatneat.ui import review_messages as msg
from beatneat.ui.journal_time import journal_time_text
from beatneat.ui.plex_sync_controller import _SyncService
from beatneat.ui.plex_sync_form import FOLDERS
from beatneat.ui.plex_sync_rows import KEPT, NEW, UNREAD, found_text, sync_review
from beatneat.ui.plex_sync_table import AFTER, TRACK
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW
from beatneat.ui.tools_open_plex import _count_left_out, _count_tracks

# The stand-in's own fixture: no waiting between the checks of a sync.
_fast = splits._fast
opened = sync.opened
_ALL_CLEAR = ("already match", "tags already")


def _cover() -> bytes:
    data = io.BytesIO()
    picture = Image.linear_gradient("L").resize((64, 64)).convert("RGB")
    picture.save(data, "JPEG")
    return data.getvalue()


class CoverPlex(splits.SplittingPlex):
    """Every album shows the files' cover, and Plex can stop answering for a part of it."""

    # How many albums' posters and how many artists it answers for, and the posters' version.
    posters = artists_told = 99
    poster_version = 1

    def __init__(self, library: Path) -> None:
        super().__init__(library)
        self.cover = _cover()

    def _track_item(self, key: str) -> dict[str, Any]:
        item = super()._track_item(key)
        album = self.tracks[key]["album"]
        year = self.albums[album]["year"]
        return item | {
            "parentThumb": f"/library/metadata/{album}/thumb/{self.poster_version}",
            **({"originallyAvailableAt": f"{year}-01-01"} if year else {}),
        }

    def _handle(self, method: str, path: str, query: Any, headers: Any) -> bytes:
        parts = path.split("/")
        if "/thumb/" in path:
            if sorted(self.albums).index(parts[3]) >= self.posters:
                raise PlexIntegrationError("Plex did not answer in time.")
            return self.cover
        asked = parts[3].split(",") if path.startswith("/library/metadata/") else []
        if method == "GET" and len(parts) == 4 and asked and set(asked) <= self.artists.keys():
            answered = [key for key in asked if sorted(self.artists).index(key) < self.artists_told]
            if not answered:
                raise PlexIntegrationError("Plex did not answer in time.")
            return self._container([self._artist_item(key) for key in answered])
        return super()._handle(method, path, query, headers)


class Library:
    """Two tracks of two artists, in two saved folders, that Plex shows as the files say."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **settings: Any) -> None:
        monkeypatch.setattr(splits, "SplittingPlex", CoverPlex)
        songs = (("Mara Quill", "Lantern Song"), ("Edda Stone", "Pier"))
        files = {
            f"{artist}/{title}.mp3": {
                "title": title,
                "artist": artist,
                "album_artist": artist,
                "album": f"{title} Album",
                "date": "1994-01-01",
            }
            for artist, title in songs
        }
        self.service, self.root, plex = splits._service(tmp_path, files, **settings)
        assert isinstance(plex, CoverPlex)
        self.plex = plex
        self.paths = [self.root / name for name in files]
        for path in self.paths:
            tags = ID3(path)
            tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="", data=plex.cover))
            tags.save(path, v2_version=4)
        self.service.scan(roots=[self.root])
        for (artist, title), path in zip(songs, self.paths, strict=True):
            plex.track(plex.album(plex.artist(artist), f"{title} Album", year=1994), path)

    @property
    def second(self) -> Path:
        return self.paths[1]

    def record(self, change: Callable[[InventoryRecordModel], None]) -> None:
        with self.service.session_factory() as session, session.begin():
            row = session.query(InventoryRecordModel).filter_by(
                normalized_path=normalize_path(self.second)
            )
            change(row.one())

    def plex_track(self) -> dict[str, Any]:
        file = splits.Mapper(self.root).to_plex(self.second)
        return next(track for track in self.plex.tracks.values() if track["file"] == file)

    def compare(self, scope: str) -> dict[str, Any]:
        if scope == "tracks":
            return self.service.preview_plex_sync(self.paths)
        return self.service.preview_plex_folder_sync([self.root])


def _nothing(_library: Library) -> None:
    """Everything can be compared."""


def _unreadable(library: Library) -> None:
    """The last scan could not read the file."""

    with library.service.session_factory() as session, session.begin():
        ScanService._persist_file_error(
            InventoryRepository(session), library.second, 0, 0, "The file could not be read."
        )


def _unscanned(library: Library) -> None:
    library.record(lambda row: setattr(row, "status", "pending"))


def _gone(library: Library) -> None:
    with library.service.session_factory() as session, session.begin():
        InventoryRepository(session).mark_source_unavailable(
            path=library.second, reason=MISSING_FROM_SCAN_REASON
        )


def _away(library: Library) -> None:
    """0.9.10: the last scan could not look into the file's folder, so nothing is known of it."""

    with library.service.session_factory() as session, session.begin():
        InventoryRepository(session).mark_source_unavailable(
            path=library.second, reason=UNREACHABLE_AT_SCAN_REASON
        )


def _no_poster(library: Library) -> None:
    library.plex.posters = 1


def _new_poster_unread(library: Library) -> None:
    """The update made Plex build its poster again, and the new one can't be read."""

    library.plex.poster_version = 2
    _no_poster(library)


def _no_cover_read(library: Library) -> None:
    """The library knows of a cover, but the file does not open any more."""

    library.second.unlink()


def _no_artists(library: Library) -> None:
    library.plex.artists_told = 0


def _one_artist(library: Library) -> None:
    library.plex.artists_told = 1


def _blank(library: Library) -> None:
    library.record(lambda row: setattr(row, "album", None))


def _undecided(library: Library) -> None:
    """Raw compilation tags that nobody decided stay where Plex has the track."""

    library.record(lambda row: setattr(row, "album_artist", "Various Artists"))


def _new(library: Library) -> None:
    library.plex.tracks = {
        key: track
        for key, track in library.plex.tracks.items()
        if track is not library.plex_track()
    }


def _folder_not_scanned(library: Library) -> None:
    """Its scan was cancelled: what it had read by then is in the library."""

    with library.service.session_factory() as session, session.begin():
        session.query(ScanJobModel).update({"status": "cancelled"})
        session.query(AppSettingModel).filter_by(key=LIBRARY_SCAN_COVERAGE_KEY).delete()


_WAYS: list[Any] = [
    # what is missing, what the headline says of tracks and of folders, the row that names it
    pytest.param(_unreadable, UNREAD, "File not readable", id="a file that can't be read"),
    pytest.param(_unscanned, UNREAD, "Not scanned yet", id="a file not scanned yet"),
    pytest.param(_away, UNREAD, "File out of reach", id="a file out of reach"),
    pytest.param(_no_poster, UNREAD, "Cover not compared", id="a poster Plex won't give"),
    pytest.param(_no_cover_read, UNREAD, "Cover not compared", id="a cover not readable"),
    pytest.param(_no_artists, UNREAD, "No answer from Plex", id="no answer about any artist"),
    pytest.param(_one_artist, UNREAD, "No answer from Plex", id="an answer about one artist"),
    pytest.param(_blank, KEPT, "Kept: blank in your file", id="a blank tag that Plex fills"),
    pytest.param(_undecided, KEPT, "Kept: not decided yet", id="Various Artists, not decided"),
    pytest.param(_new, NEW, "", id="a track Plex doesn't have"),
]


@pytest.mark.parametrize("scope", ["tracks", "folders"])
@pytest.mark.parametrize(("way", "chip", "said"), _WAYS)
def test_no_all_clear_while_something_was_not_compared(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    qtbot: Any,
    way: Callable[[Library], None],
    chip: str,
    said: str,
    scope: str,
) -> None:
    library = Library(tmp_path, monkeypatch)
    try:
        way(library)
        result = library.compare(scope)
    finally:
        library.service.close()
        invalidate_album_catalog_cache()

    review = sync_review(result)
    headline = found_text(review)
    assert not any(words in headline for words in _ALL_CLEAR), headline
    count = 2 if way is _no_artists else 1
    assert str(count) in headline, "it is counted"
    rows = [review.rows[index] for index in review.chips[chip]]
    missing = library.paths if way is _no_artists else [library.second]
    assert [review.tracks[row.tracks[0]].path for row in rows] == list(map(str, missing)), "named"
    assert said in rows[0].left_out
    # What was compared and what was not make up the scope.
    named = len(review.unread) + len(review.away)
    assert review.read + named == 2

    page, _controller = _page(qtbot)
    page.show_comparison(review)
    texts = f"{page.summary.headline_label.text()} {page.summary.note_label.text()}"
    assert not any(words in texts for words in _ALL_CLEAR), texts
    assert page.table.model().rowCount() == count, "the page opens on what it names"
    assert page.table.model().index(count - 1, TRACK).data() in {"Pier", "Pier.mp3"}
    assert page.steps.partial == (set() if chip == NEW else {PAGE_CHECK, PAGE_REVIEW})
    assert page.steps.fact(PAGE_REVIEW) != msg.TOOL_PAGE_FACT_NOTHING()


@pytest.mark.parametrize("scope", ["tracks", "folders"])
def test_everything_compared_is_the_all_clear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scope: str
) -> None:
    library = Library(tmp_path, monkeypatch)
    try:
        result = library.compare(scope)
    finally:
        library.service.close()
        invalidate_album_catalog_cache()

    assert result["not_compared"] == []
    review = sync_review(result)
    assert review.proven and not review.rows
    assert any(words in found_text(review) for words in _ALL_CLEAR)


def test_a_file_that_is_no_longer_there_is_only_a_quiet_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot: Any
) -> None:
    """0.9.10: a person deleted or moved it, so a comparison of its folder has nothing to ask. A
    track that somebody chose is named as not compared all the same."""

    library = Library(tmp_path, monkeypatch)
    try:
        _gone(library)
        folders, tracks = library.compare("folders"), library.compare("tracks")
    finally:
        library.service.close()
        invalidate_album_catalog_cache()

    [gap] = folders["not_compared"]
    assert (gap["reason"], gap["paths"]) == ("not_found", [str(library.second)])
    review = sync_review(folders)
    assert (review.proven, review.gone, review.rows) == (True, 1, ())
    page, _controller = _page(qtbot)
    page.show_comparison(review)
    assert any(words in page.summary.headline_label.text() for words in _ALL_CLEAR)
    assert page.summary.note_label.text().endswith(". 1 file is no longer there.")
    assert not page.steps.partial
    chosen = sync_review(tracks)
    assert (chosen.unanswered, chosen.gone) == (1, 0)


def test_the_page_counts_the_files_out_of_reach_before_it_compares(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot: Any
) -> None:
    library = Library(tmp_path, monkeypatch)
    try:
        _away(library)
        factory = library.service.session_factory
        page, _controller = _page(
            qtbot,
            count_tracks=lambda roots: _count_tracks(factory, roots),
            count_left_out=lambda roots: _count_left_out(factory, roots),
        )
        page.set_scope(0, (library.root,), (library.root,))
        page.scope_cards.set_value(FOLDERS)
        said = f"1 track · {library.root}. 1 file could not be reached at the last scan."
        qtbot.waitUntil(lambda: "last scan" in page.coverage.text(), timeout=10_000)
        assert page.coverage.text() == said
        with factory() as session, session.begin():
            InventoryRepository(session).mark_source_unavailable(
                path=library.paths[0], reason=UNREACHABLE_AT_SCAN_REASON
            )
        page.set_scope(0, (library.root,), (library.root,))
        page.scope_cards.set_value(FOLDERS)
        # Nothing to compare: the drive is away, so "Scan them first" would not tell the whole.
        qtbot.waitUntil(lambda: "2 files" in page.coverage.text(), timeout=10_000)
        assert page.coverage.text().startswith(msg.PLEX_SYNC_NO_TRACKS())
    finally:
        library.service.close()
        invalidate_album_catalog_cache()


def test_a_folder_that_no_scan_read_whole_takes_the_all_clear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = Library(tmp_path, monkeypatch)
    try:
        _folder_not_scanned(library)
        folders, tracks = library.compare("folders"), library.compare("tracks")
    finally:
        library.service.close()
        invalidate_album_catalog_cache()

    review = sync_review(folders)
    assert found_text(review) == (
        f"{msg.PLEX_SYNC_SCANS_PART(n=1)} {msg.PLEX_SYNC_UNSCANNED_N(n=1)}"
    )
    [row] = review.rows
    assert (row.label, row.left_out) == ("Folder", "Needs a scan first")
    assert review.tracks[row.tracks[0]].path == str(library.root)
    assert (review.read, review.unanswered) == (2, 1)
    assert sync_review(tracks).proven, "these exact tracks were compared"


def test_an_unread_file_never_clears_a_value_in_plex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its empty tags in the library say nothing of the file, so "Clear blank values" waits."""

    library = Library(tmp_path, monkeypatch, plex_empty_field_policy="clear_plex")
    try:
        _unreadable(library)
        result = library.compare("tracks")
    finally:
        library.service.close()
        invalidate_album_catalog_cache()

    review = sync_review(result)
    assert not review.changes_plex and not review.kept
    assert [(row.kind, row.label) for row in review.rows] == [("unread", "Tags")]


# The second comparison, before the question -------------------------------------------------------


def _gap(check: str, reason: str, *names: str) -> dict[str, Any]:
    paths = [_path(name) for name in names]
    return {"check": check, "reason": reason, "count": len(paths), "paths": paths, "message": ""}


_COVER_GAP = {"artwork": "no_answer"}


def _silent_covers(opened: Any, monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    """From now on Plex gives no cover of these tracks."""

    plain = opened.plex.preview_plex_sync

    def preview(paths: list[Path], **options: Any) -> dict[str, Any]:
        result = plain(paths, **options)
        items = result["preview"]["comparisons"]
        silent = [item for item in items if Path(item["source_path"]).stem in names]
        for item in silent:
            item |= {"status": "synchronized", "differences": {}, "not_compared": _COVER_GAP}
        stems = [Path(item["source_path"]).stem for item in silent]
        return dict(result, not_compared=[_gap("artwork", "no_answer", *stems)] if stems else [])

    monkeypatch.setattr(opened.plex, "preview_plex_sync", preview)


def test_a_track_that_cannot_be_compared_again_neither_changed_nor_matches(
    opened: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _silent_covers(opened, monkeypatch, "Pier")
    opened.page.apply_button.click()
    opened.ended()

    left = msg.PLEX_SYNC_LEFT_UNREAD(n=1)
    assert opened.specs[0].problems == (left,)
    assert [paths for paths, _id in opened.plex.sent] == [["Lantern Song", "Cinder"]]
    said = opened.page.outcome.message_label.text()
    assert left in said and msg.PLEX_SYNC_LEFT_TRACKS(n=1) not in said
    assert opened.page.table.model().index(0, AFTER).data() == msg.PLEX_SYNC_UNREAD_AGAIN()


def test_when_none_can_be_compared_again_nothing_matches(
    opened: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _silent_covers(opened, monkeypatch, "Lantern Song", "Cinder", "Pier")
    opened.page.apply_button.click()
    opened.ended()

    assert opened.specs == [] and opened.plex.sent == []
    headline = opened.page.summary.headline_label.text()
    assert headline == msg.PLEX_SYNC_NOT_COMPARED_N(n=3)
    assert opened.page.table.model().rowCount() == 3


# After an update ----------------------------------------------------------------------------------


def _finished(qtbot: Any, **result: Any) -> Any:
    page, _controller = _page(qtbot)
    names = ("Lantern Song", "Cinder", "Pier")
    page.show_comparison(
        sync_review(_result(*(_item(name, {"title": (name, "Old")}) for name in names)))
    )
    page.table.rows.tick_all(True)
    page.begin("execute")
    done = {"track_count": 3, "attention_count": 0, "failed_count": 0} | result
    page.show_result("Finished", verified=True, ending="done", result=done)
    return page


_READ = [_item("Lantern Song"), _item("Cinder"), _item("Pier")]
_ENDS: list[Any] = [
    pytest.param(_READ, [_gap("artist", "no_answer", "Pier")], 2, id="an artist without answer"),
    pytest.param(_READ, [_gap("artwork", "no_answer", "Pier")], 2, id="a cover without answer"),
    pytest.param(_READ[:1], [_gap("track", "not_read_back", "Cinder", "Pier")], 1, id="stopped"),
    pytest.param([], [_gap("track", "not_read_back", "Lantern Song", "Cinder", "Pier")], 0, id="x"),
]


@pytest.mark.parametrize(("items", "gaps", "shown"), _ENDS)
def test_done_counts_only_what_was_read_back(
    qtbot: Any, items: list[Any], gaps: list[Any], shown: int
) -> None:
    page = _finished(qtbot, verification={"items": items}, not_compared=gaps)

    said = page.outcome.message_label.text()
    assert page.outcome.tone == "neutral"
    assert msg.PLEX_SYNC_DONE_UNREAD(n=3 - shown) in said
    assert (msg.PLEX_SYNC_DONE_PART(confirmed=shown, n=3) in said) == bool(shown)
    assert msg.PLEX_SYNC_DONE_NONE() not in said, "nobody knows what Plex shows"
    assert ("Read back from Plex" in said) == bool(shown)
    assert page.table.model().rowCount() == 3
    assert sum(row.label == "Updated" for row in page.review.rows) == shown
    assert msg.PLEX_SYNC_DONE_CLEAR() not in page.summary.headline_label.text()


def test_a_value_that_plex_keeps_is_not_as_the_file_says(qtbot: Any) -> None:
    kept = _item("Pier", preserved_plex_fields={"date": "1990"})
    page = _finished(qtbot, verification={"items": [*_READ[:2], kept]})

    said = page.outcome.message_label.text()
    assert msg.PLEX_SYNC_DONE_PART(confirmed=2, n=3) in said and msg.PLEX_SYNC_KEEPS(n=1) in said
    assert page.outcome.tone == "neutral"
    assert page.summary.headline_label.text() == msg.PLEX_SYNC_KEEPS(n=1)
    labels = {row.title: (row.kind, row.label) for row in page.review.rows}
    assert labels["Pier"] == ("sent", msg.PLEX_SYNC_KEPT())
    assert labels["Cinder"] == ("sent", msg.PLEX_SYNC_UPDATED())


def test_an_update_read_back_in_full_is_the_all_clear(qtbot: Any) -> None:
    page = _finished(qtbot, verification={"items": _READ}, not_compared=[])

    assert page.outcome.tone == "ok"
    assert page.outcome.message_label.text().startswith(msg.PLEX_SYNC_DONE(n=3))
    assert page.summary.headline_label.text() == msg.PLEX_SYNC_DONE_CLEAR()


@pytest.mark.parametrize("way", [_no_artists, _new_poster_unread])
def test_the_service_names_what_an_update_could_not_read_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, way: Callable[[Library], None]
) -> None:
    library = Library(tmp_path, monkeypatch)
    try:
        library.plex_track()["title"] = "Old"
        preview = library.compare("tracks")
        assert preview["not_compared"] == []
        way(library)
        WorkflowActivityEventStore(library.service.session_factory).append(
            operation_kind="plex_sync",
            event_type="FAILED",
            source_path="Synthetic",
            operation_id="0" * 32,
            message="Plex synchronization request failed; media files were unchanged.",
        )
        result = library.service.execute_plex_sync(
            library.paths, confirmation_id=preview["confirmation_id"]
        )
        events = WorkflowActivityEventStore(library.service.session_factory).list_recent(limit=9)
        [ended] = [event.message for event in events if event.event_type == "COMPLETED"]
        badge = read_tool_states(library.service.session_factory)["plex_sync"]
    finally:
        library.service.close()
        invalidate_album_catalog_cache()

    assert library.plex_track()["title"] == "Pier", "the update itself went through"
    unread = {path for gap in result["not_compared"] for path in gap["paths"]}
    assert str(library.second) in unread
    assert ended.endswith(
        f" {plural(len(unread), 'track')} could not be read back from Plex in full."
    )
    # The Tools list: an update speaks for its own tracks only, never for the library.
    assert badge.text.startswith("Last update · ")


def _ended(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, way: str
) -> tuple[int, str, str, ToolState]:
    """How many of two new titles Plex has after an update that lost its answers, and how
    Activity's row (its kind and its words) and the Tools list tell it."""

    library = Library(tmp_path, monkeypatch)
    try:
        for track in library.plex.tracks.values():
            track["title"] = "Old"
        preview = library.compare("tracks")
        answer, edits = library.plex._handle, 0

        def handle(method: str, path: str, query: Any, headers: Any) -> bytes:
            nonlocal edits
            edits += method == "PUT"
            if edits == 2 and way != "cancelled":
                if way == "one answer lost" and method == "PUT":
                    answer(method, path, query, headers)
                if way == "silent" or method == "PUT":
                    raise PlexUnavailableError("Plex did not answer.", cause="timeout")
            return answer(method, path, query, headers)

        monkeypatch.setattr(library.plex, "_handle", handle)
        monkeypatch.setattr(time, "sleep", lambda _seconds: None)
        try:
            library.service.execute_plex_sync(
                library.paths,
                confirmation_id=preview["confirmation_id"],
                is_cancelled=lambda: way == "cancelled" and edits == 2,
            )
        except ValueError:
            assert way == "silent"
        has = sum(track["title"] != "Old" for track in library.plex.tracks.values())
        sessions = library.service.session_factory
        events = WorkflowActivityEventStore(sessions).list_recent(limit=9)
        [row] = [event for event in events if event.event_type != "STARTED"]
        return (
            has,
            row.event_type,
            row.message,
            read_tool_states(sessions)["plex_sync"],
        )
    finally:
        library.service.close()
        invalidate_album_catalog_cache()


def test_activity_and_tools_say_what_plex_has_when_it_goes_silent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    has, kind, said, tools = _ended(tmp_path, monkeypatch, "silent")
    assert (has, kind, tools.state) == (1, "FAILED", "failed")
    assert "Before that Plex accepted 1 direct metadata update." in said
    assert "1 request to Plex failed. Compare again to see what is left." in said
    assert tools.tooltip == said


def test_activity_and_tools_count_a_request_whose_answer_was_lost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    has, kind, said, tools = _ended(tmp_path, monkeypatch, "one answer lost")
    assert (has, kind) == (2, "COMPLETED")
    # 0.9.10: in plain words, without the counts that are 0.
    assert said == "Plex accepted 1 change. 1 request to Plex failed."
    assert tools.tooltip == said


def test_a_cancelled_update_says_what_plex_has(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    has, kind, said, tools = _ended(tmp_path, monkeypatch, "cancelled")
    assert (has, kind) == (2, "CANCELLED")
    assert "Before that Plex accepted " in said
    assert tools.tooltip == said


def test_the_service_names_the_tracks_that_a_stopped_read_back_left(
    tmp_path: Path,
) -> None:
    items = [{"source_path": str(tmp_path / "Lantern Song.mp3"), "status": "synchronized"}]
    asked = [tmp_path / "Lantern Song.mp3", tmp_path / "Pier.mp3"]
    [gap] = not_compared(items, asked=asked)
    assert (gap["check"], gap["reason"], gap["count"]) == ("track", "not_read_back", 1)
    assert gap["paths"] == [str(tmp_path / "Pier.mp3")]
    assert not_compared(items, asked=asked[:1]) == []


# An update that ended early -----------------------------------------------------------------------

_CHANGED = "Plex synchronization confirmation_id does not match the current exact preview."


@pytest.mark.parametrize(
    ("error", "said"),
    [
        ("Plex did not answer (synthetic).", msg.PLEX_SYNC_STOPPED_PART),
        (_CHANGED, msg.SYNC_DIALOG_CHANGED),
    ],
)
def test_a_failed_update_says_what_plex_may_have(
    opened: Any, monkeypatch: pytest.MonkeyPatch, error: str, said: Any
) -> None:
    def fail(_paths: list[Path], **_options: Any) -> dict[str, Any]:
        raise RuntimeError(error)

    monkeypatch.setattr(opened.plex, "execute_plex_sync", fail)
    opened.page.apply_button.click()
    opened.ended()

    assert opened.page.outcome.message_label.text() == said()
    assert opened.page.outcome.tone == "danger" and opened.page.steps.stopped
    assert opened.page.outcome.buttons[0].text() == msg.PLEX_SYNC_TRY_AGAIN()


class _FailingServer(_Server):
    """The background server, whose update ends with ``error`` after it was seen as ``seen``."""

    def __init__(self, plex: Any, error: Exception, seen: str) -> None:
        super().__init__(plex)
        self.error, self.seen = error, seen

    def run_operation(
        self, operation: str, arguments: dict[str, Any], *, resume_id: Any = None, **options: Any
    ) -> dict[str, Any]:
        if operation.endswith("execute") and self.error is not None:
            if self.seen:
                options["on_document"]({"status": self.seen})
            raise self.error
        return super().run_operation(operation, arguments, resume_id=resume_id, **options)


def _through_server(opened: Any, monkeypatch: pytest.MonkeyPatch, server: Any) -> None:
    holder = LeaseHolder("Synthetic server", 1, "synthetic:1:token")
    monkeypatch.setattr(opened.window.writer_lease_controller, "tool_server_holder", lambda: holder)
    monkeypatch.setattr(
        opened.controller,
        "_new_sync_service",
        lambda: _SyncService(lambda: opened.plex, server_factory=lambda: server),
    )
    opened.page.compare_button.click()
    opened.ended()


@pytest.mark.parametrize(
    ("error", "seen", "said"),
    [
        (DesktopServerDisconnected("No answer."), "running", msg.PLEX_SYNC_SERVER_LOST),
        (DesktopServerDisconnected("No answer."), "", msg.PLEX_SYNC_SERVER_LOST),
        (DesktopServerRefused("Restarted.", status=401), "running", msg.PLEX_SYNC_SERVER_LOST),
        (DesktopServerUnavailable("Ended: failed."), "failed", msg.PLEX_SYNC_STOPPED_PART),
        (ValueError("Refused before any work."), "refused", msg.PLEX_SYNC_LEFT_NOTHING),
        (DesktopServerRefused("Not allowed.", status=403), "", msg.PLEX_SYNC_LEFT_NOTHING),
    ],
)
def test_a_lost_server_may_have_gone_on(
    opened: Any, monkeypatch: pytest.MonkeyPatch, error: Exception, seen: str, said: Any
) -> None:
    _through_server(opened, monkeypatch, _FailingServer(opened.plex, error, seen))
    opened.page.apply_button.click()
    opened.ended()

    assert opened.page.outcome.message_label.text() == said()
    assert str(error) in opened.page.log.toPlainText()


@pytest.mark.parametrize("end", ["cancel", "cancel while comparing", "pause, cancel", "failure"])
def test_a_paused_update_never_says_that_nothing_was_sent(
    opened: Any, monkeypatch: pytest.MonkeyPatch, end: str
) -> None:
    """Pause left it part-way. Continue compares again, and that comparison ends early."""

    _through_server(opened, monkeypatch, _Server(opened.plex))
    opened.page.apply_button.click()
    opened.ended()
    assert opened.page.paused

    if end == "cancel":
        assert opened.controller.sync_job.cancel()
        assert opened.page.outcome.message_label.text() == msg.PLEX_SYNC_CANCELLED_SENT()
        return

    def held(_paths: Any, *, is_cancelled: Any = None, **_options: Any) -> dict[str, Any]:
        if end != "failure":
            while not opened.controller.sync_job.cancellation.is_cancelled():
                time.sleep(0.01)
        raise RuntimeError("Plex did not answer (synthetic).")

    monkeypatch.setattr(opened.plex, "preview_plex_sync", held)
    opened.page.run_line.continue_button.click()
    if end == "pause, cancel":
        opened.page.run_line.pause_button.click()
        opened.ended()
        assert opened.page.paused
    if end != "failure":
        assert opened.controller.sync_job.cancel()
    opened.ended()
    said = msg.PLEX_SYNC_STOPPED_PART if end == "failure" else msg.PLEX_SYNC_CANCELLED_SENT
    assert opened.page.outcome.message_label.text() == said()


def test_an_old_comparison_shows_its_date(qtbot: Any) -> None:
    page, _controller = _page(qtbot)
    page.show_comparison(sync_review(_result(_item("Pier"))))
    today = page.summary.note_label.text()
    made = datetime.now(UTC) - timedelta(days=2)
    page._compared = made
    page.refresh()

    assert journal_time_text(made) in page.summary.note_label.text()
    assert display_date(datetime.now().astimezone().date()) not in today
