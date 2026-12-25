"""0.8.14: the cover facts and the *Read cover facts* job.

Each Library track's embedded picture is read once (its tag only, never the audio): the size from
the image header, the bytes, type, SHA-256 and difference hash; facts are keyed by the inventory
record with the file's size and modification time, so a changed file is read again. The job is
stoppable between files and resumes by selecting the files still missing; it never stores facts
of a file that changed while it was read. The contract (``application/cover_facts``) summarizes
every album in one pass. Temporary synthetic files only.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3
from tests.unit.automation.cover_facts_support import picture, set_cover, track

from beatneat.application.activity_feed import read_activity
from beatneat.application.cover_fact_reader import facts_from_picture, read_cover_facts
from beatneat.application.cover_facts import (
    AlbumCoverSummary,
    CoverFactsCoverage,
    cover_facts_coverage,
    summarize_album_covers,
)
from beatneat.application.plex_poster_state import fingerprint_image
from beatneat.automation import cover_facts_runs
from beatneat.automation.cover_facts_runs import (
    ReadControls,
    read_targets,
    select_targets,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.cover_facts_repository import CoverFactsStore
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.domain.cover_facts import CoverFacts

BIG = picture(600, seed=1)
BIG_REENCODED = picture(600, seed=1, quality=55)
OTHER = picture(250, seed=2)


@pytest.fixture
def library(tmp_path: Path) -> Any:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    files = {
        "one": track(music / "Glasshouse" / "01 One.mp3", title="One", cover=BIG),
        "two": track(music / "Glasshouse" / "02 Two.mp3", title="Two", cover=BIG_REENCODED),
        "three": track(music / "Glasshouse" / "03 Three.mp3", title="Three", cover=OTHER),
        "bare": track(music / "Other" / "01 Bare.mp3", title="Bare", album="Other", cover=None),
    }
    service.add_root(music)
    # The job's tests read every file themselves (scans recording facts: test_scans_record_...).
    service.update_settings({"cover_facts_at_scan": "off"})
    service.scan(roots=[music])
    try:
        yield service, music, files
    finally:
        service.close()


def _ids(service: AutomationService) -> dict[str, int]:
    with service.session_factory() as session:
        rows = session.query(InventoryRecordModel.id, InventoryRecordModel.filename).all()
    return {str(filename): int(record_id) for record_id, filename in rows}


def _albums(service: AutomationService) -> dict[str, list[int]]:
    ids = _ids(service)
    return {
        "glasshouse": [ids["01 One.mp3"], ids["02 Two.mp3"], ids["03 Three.mp3"]],
        "other": [ids["01 Bare.mp3"]],
    }


# The reader -------------------------------------------------------------------------------------


def test_the_reader_keeps_the_header_size_the_hashes_and_never_the_bytes(tmp_path: Path) -> None:
    path = track(tmp_path / "a.mp3", title="A", cover=BIG)
    facts = read_cover_facts(path)
    expected = fingerprint_image(BIG)
    assert expected is not None
    assert facts.status == "picture"
    assert (facts.width, facts.height, facts.byte_count) == (600, 600, len(BIG))
    assert facts.mime_type == "image/jpeg" and facts.fingerprint == expected[0]
    import hashlib

    assert facts.sha256 == hashlib.sha256(BIG).hexdigest()
    assert set(facts.document()) == {
        "status",
        "width",
        "height",
        "bytes",
        "mime_type",
        "sha256",
        "fingerprint",
    }


def test_the_reader_outcomes(tmp_path: Path) -> None:
    assert read_cover_facts(track(tmp_path / "bare.mp3", title="B")).status == "no_picture"
    # A tag that names JPEG over PNG bytes is refused by the app's reader: not usable.
    png = picture(64, seed=3, kind="PNG")
    mismatch = track(tmp_path / "mismatch.mp3", title="M", cover=png, mime="image/jpeg")
    assert read_cover_facts(mismatch).status == "picture_unreadable"
    # A picture whose header does not read keeps its bytes and SHA-256, no size.
    broken = facts_from_picture(b"\xff\xd8\xff" + b"\x00" * 40, "image/jpeg")
    assert broken.status == "picture_unreadable" and broken.width is None
    assert broken.byte_count == 43 and broken.sha256 is not None
    # No ID3 tag at all: no picture.
    plain = tmp_path / "plain.mp3"
    plain.write_bytes(b"\xff\xfb\x90\x64" + b"\x00" * 400)
    assert read_cover_facts(plain).status == "no_picture"
    # A file that cannot be opened raises: nothing is known, nothing is stored.
    with pytest.raises(OSError):
        read_cover_facts(tmp_path / "missing.mp3")


def test_the_reader_reads_flac_and_m4a_pictures(tmp_path: Path) -> None:
    from mutagen.mp4 import MP4, MP4Cover

    from beatneat.audio.synthetic_media import write_flac, write_m4a

    flac = write_flac(tmp_path / "a.flac", picture=(BIG, "image/jpeg"))
    m4a = write_m4a(tmp_path / "a.m4a", seconds=1.0)
    audio = MP4(m4a)
    audio["covr"] = [MP4Cover(OTHER, imageformat=MP4Cover.FORMAT_JPEG)]
    audio.save()
    assert read_cover_facts(flac).width == 600
    assert read_cover_facts(m4a).width == 250


# The job ----------------------------------------------------------------------------------------


def test_a_read_selects_the_files_without_current_facts_and_stores_them(library: Any) -> None:
    service, _music, files = library
    counted = service.invoke("library.cover_facts.read", {"count_only": True})
    assert counted["selected"] == counted["in_scope"] == 4 and counted["read_only"]
    result = service.invoke("library.cover_facts.read", {})
    assert result["status"] == "completed" and result["stored"] == 4
    assert result["by_outcome"] == {"no_picture": 1, "picture": 3}
    assert result["media_changed"] is False
    assert result["coverage"]["tracks_with_facts"] == 4
    # Nothing is read twice.
    assert service.invoke("library.cover_facts.read", {"count_only": True})["selected"] == 0
    # A changed file is read again once the scan saw the change.
    time.sleep(0.01)
    set_cover(files["three"], BIG)
    service.scan(roots=[files["three"].parent])
    again = service.invoke("library.cover_facts.read", {"count_only": True})
    assert again["selected"] == 1
    service.invoke("library.cover_facts.read", {})
    ids = _ids(service)
    stored = CoverFactsStore(service.session_factory).get_many(ids.values())
    assert len(stored) == 4
    assert stored[ids["03 Three.mp3"]].facts.width == 600  # the new picture
    assert not summarize_album_covers(service.session_factory, _albums(service))["glasshouse"].mixed


def test_a_fact_marked_stale_is_read_once_and_current_facts_stay(library: Any) -> None:
    """Migration 0199 marks old unreadable-tag rows stale: only they are read again."""
    from sqlalchemy import text

    service, _music, _files = library
    first = service.invoke("library.cover_facts.read", {})
    assert first["stored"] > 1
    assert service.invoke("library.cover_facts.read", {"count_only": True})["selected"] == 0
    with service.session_factory.begin() as session:
        session.execute(
            text(
                "UPDATE cover_facts SET status = 'tag_unreadable', "
                "stale_at = '2026-12-23T00:00:00.000000+00:00' WHERE status = 'no_picture'"
            )
        )
    read = service.invoke("library.cover_facts.read", {})
    assert read["selected"] == read["stored"] == 1
    assert read["by_outcome"] == {"no_picture": 1}
    assert service.invoke("library.cover_facts.read", {"count_only": True})["selected"] == 0


def test_named_paths_reread_and_unreadable_retries(library: Any, tmp_path: Path) -> None:
    service, _music, files = library
    service.invoke("library.cover_facts.read", {})
    named = service.invoke(
        "library.cover_facts.read",
        {"paths": [str(files["one"]), str(tmp_path / "elsewhere.mp3")], "count_only": True},
    )
    assert named["selected"] == 0 and named["named_not_in_library"] == 1
    reread = service.invoke(
        "library.cover_facts.read", {"paths": [str(files["one"])], "reread": True}
    )
    assert reread["stored"] == 1
    assert service.invoke("library.cover_facts.read", {"limit": 1, "reread": True})["stored"] == 1
    with pytest.raises(ValueError, match="workers"):
        service.invoke("library.cover_facts.read", {"workers": 9})


def test_a_stopped_read_keeps_what_it_stored_and_resumes_by_selecting_again(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, _files = library
    monkeypatch.setattr(cover_facts_runs, "CHUNK", 1)
    seen: list[int] = []

    def cancelled() -> bool:
        return len(seen) >= 2

    first = service.read_cover_facts(
        workers=1, is_cancelled=cancelled, progress=lambda done, total, text: seen.append(done)
    )
    assert first["status"] == "stopped" and 1 <= first["stored"] < 4
    assert first["next_step"] == "Continue reading cover facts for the remaining files."
    rest = service.invoke("library.cover_facts.read", {"count_only": True})["selected"]
    assert rest == 4 - first["stored"]
    assert service.invoke("library.cover_facts.read", {})["stored"] == rest


def test_a_held_read_waits_and_a_write_holds_it_back(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, _files = library
    selection = select_targets(service.session_factory)
    writes = threading.Event()
    writes.set()
    holding = threading.Event()
    gate = threading.Event()
    waiting = threading.Event()
    polling = threading.Event()
    timed_out = threading.Event()

    def hold() -> bool:
        holding.set()
        return gate.wait(timeout=30)

    def progress(done: int, total: int, text: str) -> None:
        if "Waiting for a write" in text:
            waiting.set()

    def writes_running() -> bool:
        active = writes.is_set()
        if waiting.is_set():
            # The wait timer starts after progress returns. Let the reader observe
            # one active poll so even a coarse clock records time spent waiting.
            polling.set()
        return active

    def release() -> None:
        if not holding.wait(timeout=30):
            timed_out.set()
            return
        gate.set()
        # Opening the gate does not mean the reader has seen the write yet.
        if not polling.wait(timeout=30):
            timed_out.set()
            return
        writes.clear()

    # The result reports elapsed time rounded to tenths of a second.
    monkeypatch.setattr(cover_facts_runs, "WRITE_WAIT_POLL_SECONDS", 0.1)
    worker = threading.Thread(target=release)
    worker.start()
    try:
        result = read_targets(
            service.session_factory,
            selection.targets,
            workers=2,
            controls=ReadControls(
                is_cancelled=timed_out.is_set,
                hold=hold,
                writes_running=writes_running,
                progress=progress,
            ),
        )
    finally:
        worker.join()
    assert not timed_out.is_set()
    assert result["status"] == "completed" and result["stored"] == 4
    assert result["write_waits"] == 1 and result["write_wait_seconds"] > 0
    assert waiting.is_set()
    # A hold that says stop ends the read before it reads anything.
    stopped = read_targets(
        service.session_factory,
        selection.targets,
        workers=1,
        controls=ReadControls(hold=lambda: False),
    )
    assert stopped["status"] == "stopped" and stopped["processed"] == 0


def test_a_file_that_changes_while_read_or_is_gone_is_not_stored(library: Any) -> None:
    service, _music, files = library
    targets = select_targets(service.session_factory).targets

    def changing_reader(path: str) -> CoverFacts:
        facts = read_cover_facts(path)
        if path == str(files["one"]):
            info = os.stat(path)
            os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns + 5_000_000_000))
        return facts

    files["bare"].unlink()
    result = read_targets(service.session_factory, targets, workers=2, reader=changing_reader)
    assert result["by_outcome"]["changed_during_read"] == 1
    assert result["by_outcome"]["unavailable"] == 1
    assert result["stored"] == 2
    reasons = {Path(item["path"]).name: item["reason"] for item in result["failures"]}
    assert reasons == {"01 One.mp3": "changed_during_read", "01 Bare.mp3": "unavailable"}


def test_a_read_is_one_activity_row_under_scans(library: Any) -> None:
    service, _music, _files = library
    service.invoke("library.cover_facts.read", {})
    entries = [
        entry
        for entry in read_activity(service.session_factory).entries
        if entry.title.startswith("Reading cover facts")
    ]
    assert len(entries) == 1
    assert entries[0].title == "Reading cover facts finished"
    assert "scans" in entries[0].filters and "Nothing in the files changed" in entries[0].detail
    # A read with nothing to read records nothing.
    service.invoke("library.cover_facts.read", {})
    assert (
        len(
            [
                entry
                for entry in read_activity(service.session_factory).entries
                if entry.title.startswith("Reading cover facts")
            ]
        )
        == 1
    )


# The contract -----------------------------------------------------------------------------------


def test_coverage_counts_current_facts_in_the_library_scope(library: Any) -> None:
    service, _music, files = library
    empty = cover_facts_coverage(service.session_factory)
    assert empty == CoverFactsCoverage(0, 4, None)
    service.invoke("library.cover_facts.read", {})
    full = cover_facts_coverage(service.session_factory)
    assert full.tracks_with_facts == full.tracks_in_scope == 4
    assert full.last_read_at is not None and full.last_read_at.utcoffset() is not None
    # A file changed since its facts were read no longer counts.
    time.sleep(0.01)
    set_cover(files["two"], OTHER)
    service.scan(roots=[files["two"].parent])
    assert cover_facts_coverage(service.session_factory).tracks_with_facts == 3


def test_coverage_counts_what_no_read_knows(library: Any) -> None:
    """0.9.9: a tag nobody can read (also in an earlier read) and the files the last scan could not
    reach or could not read are counted apart; one that is gone is only named, and a file
    BeatNeat removed itself is not."""

    from sqlalchemy import text

    from beatneat.db.inventory_scope import MISSING_FROM_SCAN_REASON, UNREACHABLE_AT_SCAN_REASON

    service, _music, files = library
    clean = service.invoke("library.cover_facts.read", {})["coverage"]
    counted = ("tracks_unreadable", "scan_errors", "not_found", "gone")
    assert [clean[key] for key in counted] == [0, 0, 0, 0]
    with service.session_factory.begin() as session:
        session.execute(
            text("UPDATE cover_facts SET status = 'tag_unreadable' WHERE status = 'no_picture'")
        )
    again = service.invoke("library.cover_facts.read", {})
    assert again["selected"] == 0
    assert again["coverage"]["tracks_with_facts"] == 4 and not again["by_outcome"]
    assert [again["coverage"][key] for key in counted] == [1, 0, 0, 0]

    def in_tools() -> tuple[str, str, int]:
        from beatneat.application.tool_states import read_tool_states

        state = read_tool_states(service.session_factory)["cover_facts"]
        assert state.badge is not None
        return state.state, state.text, state.badge.unread

    # The list of tools does not say OK either.
    assert in_tools() == ("ready", "1 not checked", 1)

    def mark(name: str, status: str, reason: str | None) -> None:
        with service.session_factory.begin() as session:
            row = session.query(InventoryRecordModel).filter_by(path=str(files[name])).one()
            row.status, row.error_message = status, reason

    mark("one", "error", "Not an audio file")
    mark("two", "unavailable", UNREACHABLE_AT_SCAN_REASON)
    mark("three", "unavailable", "Moved to the Recycle Bin.")
    status = service.invoke("library.cover_facts.status", {})["coverage"]
    assert [status[key] for key in counted] == [1, 1, 1, 0]
    assert status["tracks_in_scope"] == 1
    assert in_tools() == ("ready", "3 not checked", 3)
    mark("two", "unavailable", MISSING_FROM_SCAN_REASON)
    status = service.invoke("library.cover_facts.status", {})["coverage"]
    assert [status[key] for key in counted] == [1, 1, 0, 1]
    assert in_tools() == ("ready", "2 not checked", 2)


def test_summaries_group_re_encodes_and_take_the_majority_picture(library: Any) -> None:
    service, _music, _files = library
    albums = _albums(service)
    before = summarize_album_covers(service.session_factory, albums)
    assert before == {
        "glasshouse": AlbumCoverSummary(0, 3, None, False),
        "other": AlbumCoverSummary(0, 1, None, False),
    }
    service.invoke("library.cover_facts.read", {})
    after = summarize_album_covers(service.session_factory, albums)
    # One and Two embed one picture (Two re-encoded), Three another: mixed, majority 600 px.
    assert after["glasshouse"] == AlbumCoverSummary(3, 3, 600, True)
    assert after["other"] == AlbumCoverSummary(1, 1, None, False)
    # Unknown ids and repeated ids are tolerated; no albums is no work.
    assert summarize_album_covers(service.session_factory, {"x": [10_000, 10_000]}) == {
        "x": AlbumCoverSummary(0, 1, None, False)
    }
    assert summarize_album_covers(service.session_factory, {}) == {}


def test_the_whole_table_pass_matches_the_chunked_one(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, _files = library
    service.invoke("library.cover_facts.read", {})
    albums = _albums(service)
    chunked = summarize_album_covers(service.session_factory, albums)
    from beatneat.application import cover_facts

    monkeypatch.setattr(cover_facts, "WHOLE_TABLE_THRESHOLD", 0)
    assert summarize_album_covers(service.session_factory, albums) == chunked


def test_the_summary_operation_lists_mixed_and_small_albums(library: Any) -> None:
    service, _music, _files = library
    service.invoke("library.cover_facts.read", {})
    attention = service.invoke("library.cover_facts.summary", {})
    assert attention["total"] == 1 and attention["mixed_albums"] == 1
    assert attention["albums"][0] == {
        "album": "Glasshouse",
        "album_artist": "Juniper Vale",
        "tracks": 3,
        "tracks_with_facts": 3,
        "short_side": 600,
        "mixed": True,
        "small": False,
    }
    small = service.invoke("library.cover_facts.summary", {"filter": "small", "min_pixels": 700})
    assert small["total"] == 1 and small["min_pixels"] == 700 and small["albums"][0]["small"]
    assert service.invoke("library.cover_facts.summary", {"filter": "small"})["total"] == 0
    everything = service.invoke("library.cover_facts.summary", {"filter": "all", "limit": 1})
    assert everything["total"] == 2 and everything["count"] == 1
    assert everything["library_albums"] == 2 and everything["albums_fully_read"] == 2
    with pytest.raises(ValueError, match="filter"):
        service.invoke("library.cover_facts.summary", {"filter": "odd"})


def test_start_status_and_cancel(library: Any) -> None:
    service, _music, _files = library
    status = service.invoke("library.cover_facts.status", {})
    assert status["coverage"]["tracks_without_facts"] == 4 and not status["running"]
    assert status["last_run"] is None and status["workers"] == 2
    started = service.invoke("library.cover_facts.start", {})
    # A one-shot process runs the read in the foreground to its end.
    assert started["started"] and started["run"]["status"] == "completed"
    after = service.invoke("library.cover_facts.status", {})
    assert after["coverage"]["tracks_without_facts"] == 0
    assert after["last_run"]["run_id"] == started["run"]["run_id"]
    assert after["rows"]["status.picture"] == 3 and after["rows"]["source.read"] == 4
    assert service.invoke("library.cover_facts.cancel", {}) == {"cancelled": [], "count": 0}
    with pytest.raises(ValueError, match="Unknown argument"):
        service.start_cover_facts_read({"count_only": True})


def test_the_operations_are_in_the_catalog_and_runs(library: Any) -> None:
    service, _music, _files = library
    from beatneat.automation.runs import spec_of

    names = {item["name"]: item for item in service.capabilities()["operations"]}
    for name in (
        "library.cover_facts.read",
        "library.cover_facts.start",
        "library.cover_facts.status",
        "library.cover_facts.cancel",
        "library.cover_facts.summary",
    ):
        assert name in names
    spec = spec_of("library.cover_facts.read")
    assert spec.stop == "between_items" and spec.resume == "all" and spec.hooks == "items"


def test_id3_pictures_survive_a_reread_unchanged(library: Any) -> None:
    """Reading never writes: the file's bytes are the same after a read."""

    service, _music, files = library
    before = {name: path.read_bytes() for name, path in files.items() if path.exists()}
    service.invoke("library.cover_facts.read", {"reread": True})
    assert {name: path.read_bytes() for name, path in files.items()} == before
    assert len(ID3(files["one"]).getall("APIC")) == 1
    assert normalize_path(files["one"])  # the path key the selection matches by


# The scan's inspection --------------------------------------------------------------------------


def test_scans_record_the_facts_of_the_tags_they_load(tmp_path: Path) -> None:
    from mutagen.mp4 import MP4, MP4Cover

    from beatneat.audio.synthetic_media import write_m4a

    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        music = tmp_path / "Music"
        cover = track(music / "A" / "01.mp3", title="One", cover=BIG)
        bare = track(music / "A" / "02.mp3", title="Two")
        png = picture(64, seed=3, kind="PNG")
        refused = track(music / "A" / "03.mp3", title="Three", cover=png, mime="image/jpeg")
        m4a = write_m4a(music / "A" / "04.m4a", seconds=1.0)
        audio = MP4(m4a)
        audio["covr"] = [MP4Cover(OTHER, imageformat=MP4Cover.FORMAT_JPEG)]
        audio.save()
        service.add_root(music)
        assert service._settings().cover_facts_at_scan == "record"  # the default
        service.scan(roots=[music])
        ids = _ids(service)
        stored = CoverFactsStore(service.session_factory).get_many(ids.values())
        by_name = {name: stored.get(record_id) for name, record_id in ids.items()}
        scanned = by_name["01.mp3"]
        assert scanned is not None and scanned.source == "scan"
        assert scanned.facts == read_cover_facts(cover)  # the same facts as the job's
        assert scanned.current_for(cover.stat().st_size, cover.stat().st_mtime_ns)
        assert by_name["02.mp3"] is not None and by_name["02.mp3"].facts.status == "no_picture"
        assert by_name["03.mp3"] is not None
        assert by_name["03.mp3"].facts.status == "picture_unreadable"
        # Another format's picture is not in the inspection: the job reads it.
        assert by_name["04.m4a"] is None
        left = service.invoke("library.cover_facts.read", {"count_only": True})
        assert left["selected"] == 1 and left["already_current"] == 3
        assert bare.exists() and refused.exists()
        # A rescan of unchanged files records nothing new; a changed file is recorded again.
        time.sleep(0.01)
        set_cover(cover, OTHER)
        service.scan(roots=[music])
        again = CoverFactsStore(service.session_factory).get_many([ids["01.mp3"]])
        assert again[ids["01.mp3"]].facts.width == 250
    finally:
        service.close()


def test_scans_record_nothing_with_the_setting_off(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        music = tmp_path / "Music"
        track(music / "01.mp3", title="One", cover=BIG)
        service.add_root(music)
        service.update_settings({"cover_facts_at_scan": "off"})
        service.scan(roots=[music])
        assert CoverFactsStore(service.session_factory).counts() == {"rows": 0, "stale": 0}
    finally:
        service.close()


def test_the_inspection_keeps_the_cover_only_when_asked(tmp_path: Path) -> None:
    from beatneat.audio.media import inspect_media

    path = track(tmp_path / "a.mp3", title="A", cover=BIG)
    plain = inspect_media(path)
    kept = inspect_media(path, keep_front_cover=True)
    assert plain.front_cover is None and kept.front_cover is not None
    assert kept.front_cover.data == BIG and kept.front_cover.mime_type == "image/jpeg"
    assert plain == kept  # transient: never compared, never persisted
    assert "front_cover" not in kept.to_record()


def test_a_file_changed_since_its_scan_waits_for_the_scan(library: Any) -> None:
    """Facts are stored only for the inventory's current identity: a file that changed after
    its scan is left (changed_since_scan) until a scan records the change."""

    service, _music, files = library
    time.sleep(0.01)
    set_cover(files["one"], OTHER)
    result = service.invoke("library.cover_facts.read", {})
    assert result["by_outcome"]["changed_since_scan"] == 1 and result["stored"] == 3
    assert service.invoke("library.cover_facts.read", {"count_only": True})["selected"] == 1
    service.scan(roots=[files["one"].parent])
    assert service.invoke("library.cover_facts.read", {})["stored"] == 1
    stored = CoverFactsStore(service.session_factory).get_many([_ids(service)["01 One.mp3"]])
    assert next(iter(stored.values())).facts.width == 250
