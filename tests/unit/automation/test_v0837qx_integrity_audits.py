"""0.8.37 part QX: the library integrity audits.

* Genres an older write lost: a FLAC write that kept only the first genre is found from its
  journal before-state, proposed by the genre repair (reason ``lost``) and written back.
* Compare with backup copies: a synthetic mirror's missing, emptied and changed files are
  classified from the app's records, and a managed-recovery removal is restorable through the
  recovery's own restore.
* The scheduled Library manifest check: an incremental manifest, the findings against the
  previous check, a stopped check that goes on, and the schedule's decisions.

Synthetic seeds only; nothing outside the temporary folders is read or written.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from mutagen.flac import FLAC

from beatneat.application import manifest_schedule as schedule
from beatneat.application.backup_comparison import (
    ListedFile,
    _Present,
    classify_changed,
    classify_missing,
    compare,
)
from beatneat.application.genre_loss import COLLAPSED, REPLACED, judge, normalised_genres
from beatneat.application.genre_repair import EarliestWrite, before_state_genres
from beatneat.application.library_history import (
    KnownFile,
    LibraryHistory,
    Removal,
    Write,
    path_key,
)
from beatneat.application.library_manifest import ManifestEntry
from beatneat.application.manifest_check import diff
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.domain.genre_policy import GenrePolicy
from beatneat.domain.genre_restore import parse_mirror_root

# -- genres an older write lost ------------------------------------------------------------------


def _write(
    genres: tuple[str, ...], *, system: str = "vorbis", listed: bool = True
) -> EarliestWrite:
    return EarliestWrite(
        sequence=1,
        occurred_at="2026-10-01 12:00:00",
        operation_id="a" * 32,
        source="M:\\Music\\Artist\\Album\\01 Title.flac",
        backup=None,
        before_genre=genres[0] if genres else None,
        has_before_state=listed,
        before_genres=genres,
        tag_system=system,
    )


def test_a_write_that_kept_the_first_genre_lost_the_rest() -> None:
    policy = GenrePolicy()
    found = judge(_write(("Rock", "Blues", "Soul")), ["Rock"], policy)
    assert found is not None
    kind, before, now, lost = found
    assert kind == COLLAPSED and before == ("Rock", "Blues", "Soul") and now == ("Rock",)
    assert lost == ("Blues", "Soul")


def test_a_changed_first_genre_is_replaced_not_collapsed() -> None:
    found = judge(_write(("Rock", "Blues")), ["Jazz"], GenrePolicy())
    assert found is not None and found[0] == REPLACED and found[3] == ("Rock", "Blues")


def test_junk_spellings_and_kept_genres_are_never_lost() -> None:
    policy = GenrePolicy()
    # The junk second genre does not count; one real genre is nothing a write could drop.
    assert judge(_write(("Rock", "BadMusic")), ["Rock"], policy) is None
    # Every genre still there (another spelling, another order): nothing lost.
    assert judge(_write(("rock", "Blues")), ["Blues", "Rock"], policy) is None
    assert normalised_genres(["Rock/Pop", "Pop Rock"], policy) == ("Pop Rock",)


def test_the_before_state_lists_every_stored_value() -> None:
    state = {
        "tag_system": "vorbis",
        "items": [
            ["vorbis:TITLE", '"Title"', "title"],
            ["vorbis:GENRE", '"Rock"', "genre"],
            ["vorbis:GENRE", '"Blues"', "genre"],
        ],
    }
    assert before_state_genres(state) == (True, ("Rock", "Blues"))
    # An MP4 gnre atom holds an ID3v1 number plus one.
    assert before_state_genres(
        {"items": [["MP4:gnre", "[18]", "genre"], ["MP4:\u00a9gen", '"Soul"', "genre"]]}
    ) == (True, ("Rock", "Soul"))
    assert before_state_genres({"items": [["vorbis:TITLE", '"x"', "title"]]}) == (False, ())


@pytest.fixture
def flac_library(tmp_path: Path) -> Iterator[tuple[UatSeedResult, AutomationService]]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-qx-genres", media_format="flac")
    service = AutomationService.open(seeded.app_paths)
    try:
        yield seeded, service
    finally:
        service.close()


def _genres(path: Path) -> list[str]:
    return [str(value) for value in FLAC(path).get("genre") or []]


def _set_genres(service: AutomationService, path: Path, genres: list[str]) -> None:
    audio = FLAC(path)
    audio["genre"] = genres
    audio.save()
    service.scan(selected_files=[path])


def _lost_flac(seeded: UatSeedResult, service: AutomationService, folder: str) -> Path:
    """A FLAC written once by the app (its journal recorded Rock, BadMusic and Blues), then left
    with Rock alone, as the writers before multi-value genres left it."""

    copy = seeded.media_directory / folder / "Synthetic Source.flac"
    copy.parent.mkdir(parents=True)
    shutil.copyfile(seeded.source_path, copy)
    _set_genres(service, copy, ["Rock", "BadMusic", "Blues"])
    plan = service.plan_genre_repair(paths=[copy])
    preview = service.preview_genre_repair(plan_id=plan["plan_id"])
    assert preview["file_count"] == 1
    service.execute_genre_repair(confirmation_id=preview["confirmation_id"], synchronize_plex=False)
    assert _genres(copy) == ["Rock", "Blues"]
    _set_genres(service, copy, ["Rock"])
    return copy


def test_the_audit_finds_a_flac_write_that_lost_genres_and_the_repair_restores_them(
    flac_library: tuple[UatSeedResult, AutomationService],
) -> None:
    seeded, service = flac_library
    copy = _lost_flac(seeded, service, "Lost")
    audit = service.invoke("library.genres.loss_audit", {"read_backups": False})
    (row,) = [item for item in audit["rows"] if Path(item["path"]) == copy]
    assert row["kind"] == "collapsed" and row["lost_genres"] == ["Blues"]
    assert row["before_genres"] == ["Rock", "Blues"] and row["origin"] == "journal"
    assert row["write"]["tag_system"] == "vorbis"
    assert audit["counts"]["by_kind"] == {"collapsed": 1}
    assert audit["proposed_by_the_genre_repair"] is True
    plan = service.plan_genre_repair(paths=[copy])
    (lost,) = [item for item in plan["rows"] if item["reason"] == "lost"]
    assert lost["values"] == ["Rock", "Blues"] and lost["held"] is None
    assert lost["evidence"]["lost"] == ["Blues"]
    preview = service.preview_genre_repair(plan_id=plan["plan_id"], reasons=["lost"])
    assert preview["file_count"] == 1
    result = service.execute_genre_repair(
        confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    assert result["written"] == 1
    assert _genres(copy) == ["Rock", "Blues"]
    again = service.invoke("library.genres.loss_audit", {})
    assert not [item for item in again["rows"] if Path(item["path"]) == copy]


def test_a_changed_first_genre_is_listed_and_proposed_only_under_all(
    flac_library: tuple[UatSeedResult, AutomationService],
) -> None:
    seeded, service = flac_library
    copy = _lost_flac(seeded, service, "Replaced")
    _set_genres(service, copy, ["Jazz"])
    plan = service.plan_genre_repair(paths=[copy])
    (row,) = [item for item in plan["rows"] if item["reason"] == "lost"]
    assert row["held"] == "replaced" and plan["counts"]["replaced"] == 1
    service.update_settings({"genre_loss_restore": "all"})
    plan = service.plan_genre_repair(paths=[copy])
    (row,) = [item for item in plan["rows"] if item["reason"] == "lost"]
    assert row["held"] is None and row["values"] == ["Rock", "Blues", "Jazz"]
    service.update_settings({"genre_loss_restore": "off"})
    plan = service.plan_genre_repair(paths=[copy])
    assert not [item for item in plan["rows"] if item["reason"] == "lost"]
    # The audit lists them whatever the setting says.
    audit = service.invoke("library.genres.loss_audit", {"kinds": ["replaced"]})
    assert audit["rows_total"] == 1 and audit["proposed_by_the_genre_repair"] is False


def test_one_genre_per_track_proposes_no_lost_genres(
    flac_library: tuple[UatSeedResult, AutomationService],
) -> None:
    seeded, service = flac_library
    copy = _lost_flac(seeded, service, "Single")
    service.update_settings({"genre_values": "single"})
    plan = service.plan_genre_repair(paths=[copy])
    assert not [item for item in plan["rows"] if item["reason"] == "lost"]


# -- compare with backup copies ------------------------------------------------------------------


def _removal(path: str, **values: Any) -> Removal:
    fields: dict[str, Any] = {
        "operation_id": "b" * 32,
        "sequence": 1,
        "kind": "library_delete",
        "path": path,
        "reason": "deleted",
        "detail": None,
        "destination": "managed_recovery",
        "recovery_path": None,
        "size_bytes": 10,
        "kept_path": None,
        "run_id": None,
        "occurred_at": "2026-11-01T00:00:00+00:00",
    }
    fields.update(values)
    return Removal(**fields)


def test_each_missing_file_gets_the_class_its_records_give(tmp_path: Path) -> None:
    library = tmp_path / "Music"
    kept = library / "Artist" / "Album" / "01 Title.flac"
    moved = library / "Artist" / "Album" / "02 Renamed.mp3"
    for path in (kept, moved):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * 10)
    recovery = tmp_path / "recovery" / "03 Removed.mp3"
    recovery.parent.mkdir()
    recovery.write_bytes(b"y" * 10)
    present = _Present(
        {
            str(library): {
                "artist/album/01 title.flac": ListedFile("Artist/Album/01 Title.flac", 10, 1),
                "artist/album/02 renamed.mp3": ListedFile("Artist/Album/02 Renamed.mp3", 10, 1),
            }
        }
    )
    history = LibraryHistory()
    album = library / "Artist" / "Album"
    gone_moved = str(album / "02 Title.mp3")
    history.moves[path_key(gone_moved)] = path_key(str(moved))
    history.current[path_key(str(kept))] = 1
    history.record_path[1] = str(kept)
    history.discovered[1] = datetime(2026, 1, 1, tzinfo=UTC)
    history.known[path_key(str(kept))] = KnownFile(
        10, modified_time_ns=1, read="2026-10-01 00:00:00.000000"
    )
    duplicate = str(album / "01 Title.mp3")
    history.removals[path_key(duplicate)] = [
        _removal(duplicate, reason="duplicate", kept_path=str(kept), detail="same_recording")
    ]
    removed = str(album / "03 Removed.mp3")
    history.removals[path_key(removed)] = [_removal(removed, recovery_path=str(recovery))]
    orphan = str(album / "04 Orphan.mp3")
    history.removals[path_key(orphan)] = [
        _removal(orphan, reason="duplicate", kept_path=str(album / "gone.mp3"))
    ]
    seen = str(album / "05 Seen.mp3")
    history.seen.add(path_key(seen))
    mirror = ListedFile("x", 10, 1)

    def klass(path: str) -> str:
        outcome = classify_missing(0, path, mirror, "D:\\mirror\\x", history, present)
        return outcome if isinstance(outcome, str) else outcome.klass

    assert klass(gone_moved) == "moved_by_app"
    assert klass(duplicate) == "poorer_duplicate"
    assert klass(removed) == "removed_by_app"
    assert klass(orphan) == "unexpected"
    assert klass(seen) == "unexpected"
    assert klass(str(album / "06 Never.mp3")) == "before_first_scan"
    restorable = classify_missing(0, removed, mirror, "m", history, present)
    assert not isinstance(restorable, str)
    assert restorable.recovery == "present" and restorable.restore_operation_id == "b" * 32


def test_a_changed_file_is_written_by_the_app_or_unexpected(tmp_path: Path) -> None:
    history = LibraryHistory()
    path = str(tmp_path / "Music" / "01 Title.mp3")
    mirror = ListedFile("01 Title.mp3", 100, 1)
    empty = classify_changed(0, path, ListedFile("01 Title.mp3", 0, 1), mirror, "m", history)
    assert not isinstance(empty, str) and (empty.kind, empty.klass) == ("zero_length", "unexpected")
    later = ListedFile(
        "01 Title.mp3", 120, int(datetime(2026, 11, 1, tzinfo=UTC).timestamp() * 1e9)
    )
    assert classify_changed(0, path, later, mirror, "m", history) != "written_by_app"
    history.current[path_key(path)] = 7
    history.discovered[7] = datetime(2026, 10, 1, tzinfo=UTC)
    changed = classify_changed(0, path, later, mirror, "m", history)
    assert not isinstance(changed, str) and changed.klass == "unexpected"
    history.discovered[7] = datetime(2026, 12, 1, tzinfo=UTC)
    history.known[path_key(path)] = KnownFile(120)
    before = classify_changed(0, path, later, mirror, "m", history)
    assert not isinstance(before, str) and before.klass == "before_first_scan"
    history.written.add(path_key(path))
    history.writes = lambda _trail: [Write("2026-11-01", "metadata", 1, 100, None, 120, None, None)]
    assert classify_changed(0, path, later, mirror, "m", history) == "written_by_app"


@pytest.mark.skipif(os.name != "nt", reason="Windows path spellings")
def test_journal_spellings_of_one_file_share_a_key() -> None:
    plain = path_key("M:\\Music\\Artist\\01 Title.mp3")
    assert path_key("\\\\?\\M:\\Music\\Artist\\01 TITLE.mp3") == plain
    assert path_key("\\\\?\\UNC\\server\\share\\a.mp3") == path_key("\\\\server\\share\\a.mp3")


def test_an_unreachable_folder_is_left_out_instead_of_every_file_missing(tmp_path: Path) -> None:
    library = tmp_path / "Music"
    library.mkdir()
    pair = parse_mirror_root(f"{library}={tmp_path / 'not-there'}")
    result = compare([pair], LibraryHistory())
    assert result.findings == [] and result.counts["mirror_unreachable"] == 1


@pytest.fixture
def mp3_library(tmp_path: Path) -> Iterator[tuple[UatSeedResult, AutomationService, Path]]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-qx-compare")
    service = AutomationService.open(seeded.app_paths)
    try:
        yield seeded, service, tmp_path / "mirror"
    finally:
        service.close()


def _track(seeded: UatSeedResult, service: AutomationService, name: str) -> Path:
    path = seeded.media_directory / "Artist" / "Album" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(seeded.source_path, path)
    service.scan(selected_files=[path])
    return path


def _mirror_of(seeded: UatSeedResult, mirror: Path, path: Path) -> Path:
    target = mirror / path.relative_to(seeded.media_directory)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, target)
    return target


def test_the_comparison_classifies_a_synthetic_mirror_and_restores_through_recovery(
    mp3_library: tuple[UatSeedResult, AutomationService, Path],
) -> None:
    seeded, service, mirror = mp3_library
    unchanged = _track(seeded, service, "01 Unchanged.mp3")
    emptied = _track(seeded, service, "02 Emptied.mp3")
    lost = _track(seeded, service, "03 Lost.mp3")
    deleted = _track(seeded, service, "04 Deleted.mp3")
    for path in (unchanged, emptied, lost, deleted):
        _mirror_of(seeded, mirror, path)
    never = mirror / "Artist" / "Album" / "05 Never Scanned.mp3"
    shutil.copyfile(seeded.source_path, never)
    emptied.write_bytes(b"")
    lost.unlink()
    preview = service.preview_library_delete([deleted])
    service.execute_library_delete([deleted], confirmation_id=str(preview["confirmation_id"]))
    assert not deleted.exists()
    service.update_settings({"backup_compare_mirror_roots": [f"{seeded.media_directory}={mirror}"]})
    result = service.invoke("library.backup_compare.audit", {})
    by_name = {Path(row["library_path"]).name: row for row in result["rows"]}
    assert by_name["02 Emptied.mp3"]["kind"] == "zero_length"
    assert by_name["02 Emptied.mp3"]["class"] == "unexpected"
    assert by_name["03 Lost.mp3"]["class"] == "unexpected"
    assert by_name["04 Deleted.mp3"]["class"] == "removed_by_app"
    assert by_name["05 Never Scanned.mp3"]["class"] == "before_first_scan"
    assert "01 Unchanged.mp3" not in by_name
    assert result["counts"]["unchanged"] >= 1
    assert result["pairs_from"] == "backup_compare_mirror_roots"
    # The kept report pages again, filtered by class.
    page = service.invoke(
        "library.backup_compare.audit",
        {"report_id": result["report_id"], "classes": ["unexpected"]},
    )
    assert page["rows_total"] == 2
    restore = by_name["04 Deleted.mp3"]["restore_operation_id"]
    if by_name["04 Deleted.mp3"]["recovery"] == "present":
        assert restore in result["restore_operation_ids"]
        planned = service.invoke("library.recovery.restore.preview", {"operation_ids": [restore]})
        assert planned["restorable_count"] == 1


@pytest.mark.parametrize("depth", ["sizes", "hashes"])
def test_a_song_the_app_wrote_is_checked_against_the_write_itself(
    flac_library: tuple[UatSeedResult, AutomationService], tmp_path: Path, depth: str
) -> None:
    seeded, service = flac_library
    song = _lost_flac(seeded, service, "Written")
    _set_genres(service, song, ["Rock", "BadMusic", "Blues"])
    mirror = tmp_path / "mirror"
    _mirror_of(seeded, mirror, song)
    plan = service.plan_genre_repair(paths=[song])
    preview = service.preview_genre_repair(plan_id=plan["plan_id"])
    service.execute_genre_repair(confirmation_id=preview["confirmation_id"], synchronize_plex=False)
    service.update_settings(
        {
            "backup_compare_mirror_roots": [f"{seeded.media_directory}={mirror}"],
            "backup_compare_depth": depth,
        }
    )
    written = song.read_bytes()

    def audit() -> tuple[int, list[tuple[str, str]]]:
        result = service.invoke("library.backup_compare.audit", {"fresh": True})
        counted = sum(result["counts"].get(key, 0) for key in ("unchanged", "written_by_app"))
        return counted, [(row["class"], row["note"]) for row in result["rows"]]

    assert audit() == (1, [])
    song.write_bytes(written[:500])
    assert audit() == (0, [("unexpected", "Changed since the write")])
    # A scan that saw the short file does not make it whole.
    service.scan(selected_files=[song])
    assert audit() == (0, [("unexpected", "Changed since the write")])
    song.write_bytes(written)
    service.scan(selected_files=[song])
    assert audit() == (1, [])


def test_a_stopped_comparison_goes_on_where_it_stopped(
    mp3_library: tuple[UatSeedResult, AutomationService, Path],
) -> None:
    seeded, service, mirror = mp3_library
    for index in range(4):
        path = _track(seeded, service, f"0{index} Track.mp3")
        _mirror_of(seeded, mirror, path)
        path.unlink()
    service.update_settings({"genre_restore_mirror_roots": [f"{seeded.media_directory}={mirror}"]})
    calls = {"count": 0}

    def stop_soon() -> bool:
        calls["count"] += 1
        return calls["count"] > 2

    stopped = service.backup_compare_audit(fresh=True, is_cancelled=stop_soon)
    assert stopped["status"] == "stopped" and stopped["next_offset"] is not None
    first = int(stopped["next_offset"])
    finished = service.backup_compare_audit()
    assert finished["status"] == "completed"
    assert finished["pairs_from"] == "genre_restore_mirror_roots"
    assert finished["findings_total"] == 4
    assert sorted(row["index"] for row in finished["rows"]) == [0, 1, 2, 3]
    assert first <= 4


@pytest.mark.parametrize("change", ["backup", "library"])
def test_a_continued_comparison_starts_over_when_its_files_changed(
    mp3_library: tuple[UatSeedResult, AutomationService, Path], change: str
) -> None:
    """0.9.10: a file that came or went moves the place it stopped at: nothing is skipped."""

    seeded, service, mirror = mp3_library
    tracks = [_track(seeded, service, f"0{index} Track.mp3") for index in range(4)]
    copies = [_mirror_of(seeded, mirror, path) for path in tracks]
    tracks[1].unlink()
    service.update_settings({"backup_compare_mirror_roots": [f"{seeded.media_directory}={mirror}"]})
    compared: list[str] = []

    def progress(_done: int, _total: int, text: str) -> None:
        if text.startswith("Comparing with"):
            compared.append(text)

    stopped = service.backup_compare_audit(
        fresh=True, is_cancelled=lambda: bool(compared), progress=progress
    )
    assert stopped["status"] == "stopped" and stopped["next_offset"] == 1
    if change == "backup":
        copies[0].unlink()  # every later file moves one place up
    else:
        tracks[0].unlink()  # a file that was compared already is missing now
    finished = service.backup_compare_audit()
    missing = {Path(row["library_path"]).name for row in finished["rows"]}
    assert missing == {"01 Track.mp3"} | ({"00 Track.mp3"} if change == "library" else set())
    assert finished["listed"] == (3 if change == "backup" else 4)


def test_only_the_restored_files_are_compared_again(
    mp3_library: tuple[UatSeedResult, AutomationService, Path],
) -> None:
    """0.9.10: after a restore and after its Undo only their files are read, with the same
    answer as a whole comparison."""

    from beatneat.automation.integrity_operations import IntegrityOperations

    seeded, service, mirror = mp3_library
    deleted = _track(seeded, service, "04 Deleted.mp3")
    lost = _track(seeded, service, "03 Lost.mp3")
    for path in (deleted, lost):
        _mirror_of(seeded, mirror, path)
    lost.unlink()
    preview = service.preview_library_delete([deleted])
    service.execute_library_delete([deleted], confirmation_id=str(preview["confirmation_id"]))
    service.update_settings({"backup_compare_mirror_roots": [f"{seeded.media_directory}={mirror}"]})
    found = service.backup_compare_audit(fresh=True)["rows"]
    assert len(found) == 2
    again = IntegrityOperations(service)

    def without_source(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{key: row.get(key) for key in row if key != "source"} for row in rows]

    # Nothing changed: the same findings, word for word.
    assert without_source(again.backup_compare_again(found)) == without_source(found)

    shutil.copyfile(seeded.source_path, deleted)
    assert [Path(row["library_path"]) for row in again.backup_compare_again(found)] == [lost]
    shutil.copyfile(seeded.source_path, lost)
    assert again.backup_compare_again(found) == []
    lost.write_bytes(b"")
    (emptied,) = again.backup_compare_again(found)
    assert emptied["kind"] == "zero_length" and emptied["class"] == "unexpected"
    # Without its Library folder nothing is called missing.
    seeded.media_directory.rename(seeded.media_directory.with_name("away"))
    with pytest.raises(OSError, match="does not answer"):
        again.backup_compare_again(found)


def test_the_comparison_needs_a_mirror(
    mp3_library: tuple[UatSeedResult, AutomationService, Path],
) -> None:
    _seeded, service, _mirror = mp3_library
    with pytest.raises(ValueError, match="Set the comparison mirror folders"):
        service.backup_compare_audit()


# -- the Library manifest check -------------------------------------------------------------------


def _entry(relative: str, size: int, sha: str | None = "a" * 64, root: str = "M:\\Music") -> Any:
    return ManifestEntry(root=root, relative=relative, size=size, mtime_ns=1, sha256=sha)


def test_the_check_reports_emptied_missing_and_changed_files(tmp_path: Path) -> None:
    history = LibraryHistory()
    root = str(tmp_path / "Music")
    previous = [
        _entry("A/01 Empty.mp3", 10, root=root),
        _entry("A/02 Gone.mp3", 10, root=root),
        _entry("A/03 Changed.mp3", 10, root=root),
        _entry("A/04 Removed.mp3", 10, root=root),
        _entry("A/05 Written.mp3", 10, root=root),
        _entry("A/folder.jpg", 10, root=root),
    ]
    current = [
        _entry("A/01 Empty.mp3", 0, root=root),
        _entry("A/03 Changed.mp3", 10, "b" * 64, root=root),
        _entry("A/05 Written.mp3", 12, "c" * 64, root=root),
    ]
    removed = str(tmp_path / "Music" / "A" / "04 Removed.mp3")
    history.removals[path_key(removed)] = [_removal(removed)]
    history.written.add(path_key(str(tmp_path / "Music" / "A" / "05 Written.mp3")))
    history.writes = lambda _trail: [Write("2026-11-01", "metadata", 1, 10, None, 12, None, None)]
    findings, counts = diff(previous, current, history)
    kinds = {Path(item["path"]).name: item["kind"] for item in findings}
    assert kinds == {
        "01 Empty.mp3": "zero_length",
        "02 Gone.mp3": "missing",
        "03 Changed.mp3": "changed",
    }
    assert counts["removed_by_app_deleted"] == 1 and counts["written_by_app"] == 1
    assert counts["other_files_missing"] == 1
    assert next(item for item in findings if item["kind"] == "zero_length")["since_previous"]


def test_the_manifest_check_is_incremental_and_goes_on_after_a_stop(
    mp3_library: tuple[UatSeedResult, AutomationService, Path],
) -> None:
    seeded, service, _mirror = mp3_library
    first = _track(seeded, service, "01 First.mp3")
    second = _track(seeded, service, "02 Second.mp3")
    status = service.invoke("library.manifest.check", {"status_only": True})
    assert status["latest"] is None and status["schedule"]["schedule"] == "weekly"
    baseline = service.invoke("library.manifest.check", {})
    assert baseline["status"] == "completed" and baseline["baseline"] is True
    second.write_bytes(b"")
    first.unlink()
    calls = {"count": 0}

    def stop_once() -> bool:
        calls["count"] += 1
        return calls["count"] == 2

    stopped = service.check_library_manifest(is_cancelled=stop_once)
    assert stopped["status"] == "stopped"
    checked = service.invoke("library.manifest.check", {})
    assert checked["status"] == "completed" and checked["baseline"] is False
    kinds = {Path(item["path"]).name: item["kind"] for item in checked["findings"]}
    assert kinds["02 Second.mp3"] == "zero_length"
    assert kinds["01 First.mp3"] == "missing"
    assert checked["reused_entries"] >= 1
    report = json.loads(Path(checked["report"]).read_text(encoding="utf-8"))
    assert report["finding_count"] == len(checked["findings"])
    # The comparison joins the latest check's findings.
    mirror = Path(seeded.app_paths.data_dir).parent / "mirror-empty"
    mirror.mkdir()
    service.update_settings({"backup_compare_mirror_roots": [f"{seeded.media_directory}={mirror}"]})
    compared = service.backup_compare_audit()
    sources = {row["source"] for row in compared["rows"]}
    assert sources == {"manifest_check"} and compared["counts"]["manifest_check_findings"] >= 2


def test_a_check_refuses_while_a_library_root_does_not_answer(
    mp3_library: tuple[UatSeedResult, AutomationService, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seeded, service, _mirror = mp3_library
    monkeypatch.setattr(
        service, "_library_root_paths", lambda: [Path(service.paths.data_dir) / "no-such-root"]
    )
    with pytest.raises(ValueError, match="not reachable"):
        service.check_library_manifest()


# -- the schedule ---------------------------------------------------------------------------------

_LOCAL = datetime(2026, 11, 22, 3, 30).astimezone()  # a Sunday


def test_a_weekly_check_is_due_from_its_time_for_two_hours() -> None:
    settings = schedule.ScheduleSettings("weekly", "sunday", "03:00", "next_time")
    moment = schedule.latest_moment(settings, _LOCAL)
    assert moment is not None and moment.weekday() == 6 and (moment.hour, moment.minute) == (3, 0)
    assert schedule.decide(settings, moment - timedelta(days=7), _LOCAL).due
    assert not schedule.decide(settings, moment, _LOCAL).due
    late = _LOCAL + timedelta(hours=3)
    missed = schedule.decide(settings, moment - timedelta(days=7), late)
    assert not missed.due and missed.skip and missed.reason == "missed"
    catch_up = schedule.ScheduleSettings("weekly", "sunday", "03:00", "after_start")
    started = late - timedelta(minutes=30)
    assert schedule.decide(catch_up, moment - timedelta(days=7), late, started_at=started).due
    assert not schedule.decide(schedule.ScheduleSettings("off"), None, _LOCAL).due


def test_a_new_install_waits_for_the_next_scheduled_time() -> None:
    settings = schedule.ScheduleSettings("daily", time="01:00")
    first = schedule.decide(settings, None, _LOCAL)
    assert first.skip and first.reason == "baseline"
    following = schedule.next_moment(settings, _LOCAL)
    assert following is not None and following.hour == 1 and following > _LOCAL


def test_the_monitor_submits_a_due_check_once(tmp_path: Path) -> None:
    store = schedule.ManifestCheckStateStore(tmp_path / schedule.STATE_FILE_NAME)
    store.record(last_handled=_LOCAL - timedelta(days=7, minutes=30))
    submitted: list[datetime] = []
    monitor = schedule.ManifestCheckMonitor(
        read_settings=lambda: schedule.ScheduleSettings(),
        store=store,
        submit=lambda moment: submitted.append(moment) or "c" * 32,
        now=lambda: _LOCAL,
    )
    monitor.started_at = _LOCAL - timedelta(hours=1)
    assert cast(schedule.Decision, monitor.step()).due
    monitor.step()
    assert len(submitted) == 1 and store.load()["last_run_id"] == "c" * 32
    busy = schedule.ManifestCheckMonitor(
        read_settings=lambda: schedule.ScheduleSettings(),
        store=schedule.ManifestCheckStateStore(tmp_path / "other.json"),
        submit=lambda moment: None,
        now=lambda: _LOCAL,
        paused=lambda: False,
    )
    (tmp_path / "other.json").write_text(
        json.dumps(
            {
                "format": "mp3-cleaner-manifest-check-state-v1",
                "last_handled": (_LOCAL - timedelta(days=7)).isoformat(),
            }
        ),
        encoding="utf-8",
    )
    busy.started_at = _LOCAL - timedelta(hours=1)
    assert cast(schedule.Decision, busy.step()).reason == "busy"


def test_the_api_server_starts_and_stops_the_schedule(
    mp3_library: tuple[UatSeedResult, AutomationService, Path],
) -> None:
    _seeded, service, _mirror = mp3_library
    service.update_check_start_delay_seconds = 3600.0
    service.start_update_scheduler()
    try:
        assert service.manifest_check_monitor is not None
        assert service.manifest_check_monitor.running
    finally:
        assert service.stop_update_scheduler(timeout=5.0)


# -- settings, profiles and the desktop adapter ---------------------------------------------------


def test_a_v81_profile_predates_the_integrity_settings(tmp_path: Path) -> None:
    from beatneat.application import settings_profile
    from beatneat.application.settings_profile import PROFILE_SCHEMA, SettingsProfileService
    from beatneat.config import UserSettings

    fields = settings_profile.V0837QX_PROFILE_FIELDS
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    # One v82 for the 0.8.37 parts: a v81 profile names none of their settings.
    assert fields <= settings_profile.V0837_PROFILE_FIELDS
    assert set(settings_profile._V81_PORTABLE_FIELDS) == set(
        settings_profile._V82_PORTABLE_FIELDS
    ) - set(settings_profile.V0837_PROFILE_FIELDS)
    assert "backup_compare_mirror_roots" in settings_profile._MACHINE_LOCAL_FIELDS
    defaults = UserSettings()
    assert (defaults.library_manifest_check_schedule, defaults.library_manifest_check_day) == (
        "weekly",
        "sunday",
    )
    assert defaults.library_manifest_check_time == "03:00"
    assert defaults.genre_loss_restore == "collapsed" and defaults.backup_compare_depth == "sizes"
    chosen = UserSettings(library_manifest_check_schedule="daily", genre_loss_restore="all")
    target = tmp_path / "profile.json"
    SettingsProfileService().export(chosen, target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["settings"]["library_manifest_check_schedule"] == "daily"
    assert "backup_compare_mirror_roots" not in document["settings"]
    # As 0.8.36 wrote it: v81, without the 0.8.37 settings (these among them), the preserved
    # list without 0.8.37's machine-local settings (the mirrors among them).
    document["schema"] = "mp3-cleaner-settings-profile-v81"
    for field in (
        settings_profile.V0838_PROFILE_FIELDS
        | settings_profile.V0839_PROFILE_FIELDS
        | settings_profile.V0840_PROFILE_FIELDS
        | settings_profile.V0841CXQ_PROFILE_FIELDS
        | settings_profile.V0842CXY_PROFILE_FIELDS
        | settings_profile.V0843_PROFILE_FIELDS
        | settings_profile.V0844_PROFILE_FIELDS
        | settings_profile.V0845LV_PROFILE_FIELDS
        | settings_profile.V0846TP_PROFILE_FIELDS
        | settings_profile.V0846DW_PROFILE_FIELDS
        | settings_profile.V0847GT_PROFILE_FIELDS
        | settings_profile.V0849TK_PROFILE_FIELDS
        | settings_profile.V0850PN_PROFILE_FIELDS
        | settings_profile.V0851SS_PROFILE_FIELDS
        | settings_profile.V0852_HOME_PROFILE_FIELDS
        | settings_profile.V0852_TOOLS_PROFILE_FIELDS
        | settings_profile.V0853_PROFILE_FIELDS
        | settings_profile.V0854_PROFILE_FIELDS
        | settings_profile.V0856_PROFILE_FIELDS
        | settings_profile.V0858_PROFILE_FIELDS
        | settings_profile.V0859_PROFILE_FIELDS
        | settings_profile.V0860_PROFILE_FIELDS
        | settings_profile.V0861_PROFILE_FIELDS
        | settings_profile.V0862_PROFILE_FIELDS
        | settings_profile.V0863_PROFILE_FIELDS
        | settings_profile.V0864_PROFILE_FIELDS
        | settings_profile.V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | settings_profile.V0910_PROFILE_FIELDS
        | settings_profile.V0920_PROFILE_FIELDS
        | settings_profile.V0940_PROFILE_FIELDS
        | settings_profile.V0950_PROFILE_FIELDS
        | settings_profile.V0960_PROFILE_FIELDS
        | settings_profile.V0980_PROFILE_FIELDS
        | settings_profile.V0990_PROFILE_FIELDS
        | settings_profile.V09100_PROFILE_FIELDS
        | settings_profile.V0911_PROFILE_FIELDS
        | settings_profile.V0913_PROFILE_FIELDS
    ):
        document["settings"].pop(field)
    document["settings"]["duplicate_copies_analysis_workers"] = 3
    for field in settings_profile.V0837_PROFILE_FIELDS:
        document["settings"].pop(field)
    document["preserved_on_import"] = sorted(
        set(document["preserved_on_import"])
        - settings_profile.V0837_MACHINE_LOCAL_FIELDS
        - settings_profile.V0838CXA_MACHINE_LOCAL_FIELDS
        - settings_profile.V0838CXB_MACHINE_LOCAL_FIELDS
        - settings_profile.V0839_MACHINE_LOCAL_FIELDS
        - settings_profile.V0844CV_MACHINE_LOCAL_FIELDS
        - settings_profile.V0848MS_MACHINE_LOCAL_FIELDS
        - settings_profile.MOOD_MACHINE_LOCAL_FIELDS
        - settings_profile.LOCAL_REMOVAL_MACHINE_LOCAL_FIELDS
        - settings_profile.V0854_MACHINE_LOCAL_FIELDS
    )
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = SettingsProfileService().preview_import(target, chosen)
    assert kept.settings.library_manifest_check_schedule == "daily"
    assert not any(change.field in fields for change in kept.changes)


@pytest.mark.parametrize("value", ["3:00", "24:00", "03:60", "noon"])
def test_the_check_time_is_a_24_hour_time(value: str) -> None:
    from beatneat.config import UserSettings

    with pytest.raises(ValueError):
        UserSettings(library_manifest_check_time=value)


_RESTORED = {"operation_id": "e" * 32, "path": "M:\\Music\\Artist\\Album\\02 Title.mp3"}


class _FakeService:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def backup_compare_audit(self, **values: Any) -> dict[str, Any]:
        self.calls.append(values)
        if values.get("report_id"):
            return {"rows": []}
        return {
            "report_id": "d" * 32,
            "rows_total": 2,
            "listed": 10,
            "counts": {"unchanged": 8},
            "by_class": {"unexpected": 1, "removed_by_app": 1},
            "rows": [
                {
                    "index": 3,
                    "kind": "zero_length",
                    "class": "unexpected",
                    "library_path": "M:\\Music\\Artist\\Album\\01 Title.mp3",
                    "note": "The Library file is empty",
                },
                {
                    "index": 5,
                    "kind": "missing",
                    "class": "removed_by_app",
                    "library_path": "M:\\Music\\Artist\\Album\\02 Title.mp3",
                    "note": "Removed by the app",
                    "removal": {"operation_id": "e" * 32},
                    "recovery": "present",
                    "restore_operation_id": "e" * 32,
                },
            ],
        }

    def preview_recovery_restore(
        self, *, operation_ids: list[str], retry_refused: bool = False
    ) -> dict[str, Any]:
        assert retry_refused  # a restore that failed once may be tried again at once
        self.calls.append({"preview": operation_ids})
        return {
            "confirmation_id": "f" * 64,
            "restorable": [_RESTORED],
            "refused": [],
        }

    def execute_recovery_restore(self, **values: Any) -> dict[str, Any]:
        self.calls.append({"execute": values})
        return {"restored": [_RESTORED], "failed": []}


def test_the_desktop_adapter_lists_restorable_rows_and_restores_through_recovery() -> None:
    from beatneat.ui.backup_compare_tool import BackupCompareTool

    tool = BackupCompareTool()
    service = _FakeService()
    outcome = tool.audit(
        service, lambda *_args: None, lambda: False, query={"manifest_check": True}
    )
    assert [row.payload["class"] for row in outcome.rows] == ["unexpected", "removed_by_app"]
    assert [row.cells[3] for row in outcome.rows] == [
        "No copy found",
        "Yes, from the recovery folder",
    ]
    # Only what nothing explains counts as missing.
    assert outcome.found == 1 and outcome.counts["removed_by_app"] == 1
    empty, removed = outcome.rows
    assert not empty.selectable and removed.selectable and removed.needs_choice
    assert service.calls[0]["fresh"] is True and service.calls[0]["manifest_check"] is True
    assert service.calls[1] == {"preview": ["e" * 32]}
    continued = tool.audit(service, lambda *_args: None, lambda: False, offset=4)
    # A continued comparison returns everything it found, and the page replaces its list.
    assert tool.continue_replaces and [row.payload["index"] for row in continued.rows] == [3, 5]
    assert len(service.calls) == 4
    assert service.calls[2]["fresh"] is False and service.calls[2]["manifest_check"] is False
    assert service.calls[3] == {"preview": ["e" * 32]}
    preview = tool.preview(service, [removed])
    assert len(service.calls) == 5 and service.calls[-1] == {"preview": ["e" * 32]}
    assert preview.spec is not None and preview.count == 1
    applied = tool.apply(service, preview, lambda *_args: None)
    assert applied.count == 1 and applied.undo_operation_id is None
    assert applied.written == (removed.key,)
    assert service.calls[-1]["execute"]["operation_ids"] == ["e" * 32]
