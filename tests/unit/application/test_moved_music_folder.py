"""Evidence for a moved music folder, using only synthetic facts."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from beatneat.application import moved_music_folder as moves
from beatneat.application.library_manifest import ManifestEntry, export_manifest, read_manifest
from beatneat.db.inventory_scope import (
    MISSING_FROM_SCAN_REASON,
    UNREACHABLE_AT_SCAN_REASON,
    SavedFolder,
    normalize_path,
)
from beatneat.db.left_out_files import GONE, SCAN_FAILED, UNREACHABLE, LeftOut, SavedFolders
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import retired_path_key
from beatneat.filesystem.path_identity import DriveRoots

OLD = "M:/Records/Before"
NEW = "N:/Music/After"
FIRST = ManifestEntry(OLD, "Album A/01.flac", 1432, 23, "a" * 64)
SECOND = ManifestEntry(OLD, "Album B/01.flac", 1432, 23, "b" * 64)
A, B = replace(FIRST, root=NEW, mtime_ns=45), replace(SECOND, root=NEW, mtime_ns=67)
BEFORE = moves.FolderSnapshot(OLD, (SECOND, FIRST), 2, True, 0, 0)
AFTER = moves.FolderSnapshot(NEW, (A, B), 2, True, 0, 0)
RECORDS = (
    moves.FolderRecord(7, f"{OLD}/Album B/01.flac", 1432, 23, GONE),
    moves.FolderRecord(9, f"{OLD}/Album A/01.flac", 1432, 23, GONE),
)


def compare(
    before: moves.FolderSnapshot = BEFORE,
    after: moves.FolderSnapshot = AFTER,
    records: tuple[moves.FolderRecord, ...] = RECORDS,
    *,
    scope_complete: bool = True,
    drive_roots: DriveRoots = (),
) -> tuple[moves.TrackMatch, ...]:
    return moves.compare_moved_folder(
        before, after, inventory=records, scope_complete=scope_complete, drive_roots=drive_roots
    )


def test_nested_tracks_keep_their_ids_despite_reordering_and_timestamp_changes() -> None:
    matches = compare()
    assert [(m.inventory_record_id, m.before, m.after) for m in matches] == [
        (9, FIRST, A),
        (7, SECOND, B),
    ]
    assert compare(after=replace(AFTER, entries=(B, A)), records=RECORDS[::-1]) == matches


@pytest.mark.parametrize("reason", [None, UNREACHABLE, SCAN_FAILED, "unavailable"])
def test_only_confirmed_absence_of_every_original_counts(reason: str | None) -> None:
    assert not compare(records=(replace(RECORDS[0], reason=reason), RECORDS[1]))


def test_no_partial_result_for_a_gap_in_either_scan_or_inventory() -> None:
    assert not compare(scope_complete=False)
    assert not compare(records=RECORDS[:1])
    assert not compare(after=replace(AFTER, entries=(A,), files=1))
    third = replace(B, relative="Album C/01.flac")
    assert not compare(after=replace(AFTER, entries=(A, B, third), files=3))


@pytest.mark.parametrize(
    "changes",
    [{"files": 3}, {"complete": False}, {"error_count": 1}, {"reused_entries": 1}],
)
def test_a_finished_export_can_still_be_incomplete_or_stale(changes: dict[str, int]) -> None:
    assert not compare(before=replace(BEFORE, **changes))
    assert not compare(after=replace(AFTER, **changes))


@pytest.mark.parametrize(
    "record",
    [
        replace(RECORDS[0], inventory_record_id=9),
        replace(RECORDS[0], inventory_record_id=0),
        replace(RECORDS[0], path=RECORDS[1].path),
        replace(RECORDS[0], size_bytes=23),
        replace(RECORDS[0], modified_time_ns=42),
        replace(RECORDS[0], path=f"{NEW}/Album B/01.flac"),
    ],
)
def test_the_old_entry_must_belong_to_one_known_record(record: moves.FolderRecord) -> None:
    assert not compare(records=(record, RECORDS[1]))


def test_only_positive_sqlite_record_numbers_can_identify_a_track() -> None:
    largest = replace(RECORDS[0], inventory_record_id=2**63 - 1)
    assert compare(records=(largest, RECORDS[1]))[1].inventory_record_id == 2**63 - 1
    assert not compare(records=(replace(largest, inventory_record_id=2**63), RECORDS[1]))


def test_a_destination_with_its_own_history_cannot_be_claimed() -> None:
    occupied = moves.FolderRecord(10, f"{NEW}/Album A/01.flac", 1432, 45, GONE)
    assert not compare(records=(*RECORDS, occupied))


@pytest.mark.parametrize(
    "entry",
    [
        replace(B, root=OLD),
        replace(B, relative=A.relative),
        replace(B, relative="Album C/01.flac"),
        replace(B, size=1433),
        replace(B, mtime_ns=23, sha256="f" * 64),
    ],
)
def test_one_mismatch_blocks_every_song(entry: ManifestEntry) -> None:
    assert not compare(after=replace(AFTER, entries=(A, entry)))


@pytest.mark.parametrize("digest", [None, "", "e" * 63, "z" * 64])
def test_two_equal_but_unproven_hashes_are_no_match(digest: str | None) -> None:
    before = replace(BEFORE, entries=(FIRST, replace(SECOND, sha256=digest)))
    after = replace(AFTER, entries=(A, replace(B, sha256=digest)))
    assert not compare(before, after)


def test_an_empty_file_proves_nothing_even_with_an_equal_hash() -> None:
    before = replace(BEFORE, entries=(FIRST, replace(SECOND, size=0)))
    after = replace(AFTER, entries=(A, replace(B, size=0)))
    assert not compare(before, after, (replace(RECORDS[0], size_bytes=0), RECORDS[1]))


@pytest.mark.parametrize(
    "relative",
    [
        "album a/01.FLAC",
        "../01.flac",
        "/01.flac",
        "D:/01.flac",
        "Disc/C:01.flac",
        r"Disc\01.flac",
        "Disc//01.flac",
        "Disc./01.flac",
        "NUL/01.flac",
        "CONIN$.flac",
        "COM¹.flac",
        "one\ud800.flac",
        "one\u202e.flac",
        ".hidden/01.flac",
        "Disc/.01.flac",
        "Disc/bbbbbbbbbbbbbbbb.stage.mp3",
        "Disc/cover.jpg",
    ],
)
def test_ambiguous_or_unsafe_names_do_not_match_even_on_both_sides(relative: str) -> None:
    before = replace(BEFORE, entries=(FIRST, replace(SECOND, relative=relative)))
    after = replace(AFTER, entries=(A, replace(B, relative=relative)))
    assert not compare(before, after, (replace(RECORDS[0], path=f"{OLD}/{relative}"), RECORDS[1]))


@pytest.mark.parametrize(
    ("file", "child"),
    [
        ("one.flac", "one.flac/two.flac"),
        ("Café.flac", "CAFE\u0301.FLAC/disc/two.flac"),
    ],
)
def test_a_file_cannot_also_be_a_folder_in_either_order(file: str, child: str) -> None:
    entries = (replace(FIRST, relative=file), replace(SECOND, relative=child))
    records = (
        replace(RECORDS[1], path=f"{OLD}/{file}"),
        replace(RECORDS[0], path=f"{OLD}/{child}"),
    )
    for pair in (entries, entries[::-1]):
        before = replace(BEFORE, entries=pair)
        after = replace(AFTER, entries=tuple(replace(entry, root=NEW) for entry in pair))
        assert not compare(before, after, records)


@pytest.mark.parametrize(
    "root",
    [
        "relative",
        "C:/Records/../Other",
        OLD.lower(),
        OLD + "/Nested",
        "M:/Records",
        "//nas/share/Records/Before",
        "P:/Records/Before",
    ],
)
def test_the_roots_must_be_safe_and_disjoint_even_through_an_alias(root: str) -> None:
    drives = (("\\\\nas\\share\\", "M:\\"), ("\\\\nas\\share\\", "P:\\"))
    entries = tuple(replace(entry, root=root) for entry in AFTER.entries)
    assert not compare(after=replace(AFTER, root=root, entries=entries), drive_roots=drives)


def test_conflicting_evidence_about_a_mapped_drive_is_not_settled_by_input_order() -> None:
    drives = (("\\\\nas\\share\\", "M:\\"), ("\\\\nas\\other\\", "M:\\"))
    assert not compare(drive_roots=drives)
    assert not compare(drive_roots=drives[::-1])


def test_posix_inventory_backslashes_do_not_stand_for_directory_separators() -> None:
    old, new = "/music/Old", "/music/Older"
    before = replace(BEFORE, root=old, files=1, entries=(replace(FIRST, root=old),))
    after = replace(AFTER, root=new, files=1, entries=(replace(A, root=new),))
    track = replace(RECORDS[1], path="/music/Old/Album A/01.flac")
    assert len(compare(before, after, (track,))) == 1
    assert not compare(before, after, (replace(track, path=r"/music/Old/Album A\01.flac"),))


@pytest.mark.parametrize("relative", ["CONIN$.flac", "COM¹/track.flac"])
def test_a_share_with_posix_roots_still_excludes_windows_device_names(relative: str) -> None:
    first = replace(FIRST, root="/music/Old", relative=relative)
    second = replace(A, root="/music/New", relative=relative)
    before = replace(BEFORE, root=first.root, files=1, entries=(first,))
    after = replace(AFTER, root=second.root, files=1, entries=(second,))
    track = replace(RECORDS[1], path=f"{first.root}/{relative}")
    assert not compare(before, after, (track,))


@pytest.mark.parametrize("number", [True, 1.0])
def test_booleans_and_floats_do_not_identify_records_or_bytes(number: object) -> None:
    before = replace(BEFORE, entries=(FIRST, replace(SECOND, size=1)))
    after = replace(AFTER, entries=(A, replace(B, size=1)))
    track = replace(RECORDS[0], size_bytes=1)
    records = (track, RECORDS[1])
    assert compare(before, after, records)
    invalid = replace(track, inventory_record_id=number)
    assert not compare(before, after, (invalid, RECORDS[1]))
    assert not compare(before, after, (replace(track, size_bytes=number), RECORDS[1]))
    assert not compare(
        replace(before, entries=(FIRST, replace(SECOND, size=number))), after, records
    )
    assert not compare(before, replace(after, entries=(A, replace(B, size=number))), records)


def _gone(path: Path, record_id: int = 17) -> InventoryRecordModel:
    return InventoryRecordModel(
        id=record_id,
        path=str(path),
        normalized_path=normalize_path(path),
        size_bytes=1432,
        modified_time_ns=23,
        status="unavailable",
        error_message=MISSING_FROM_SCAN_REASON,
    )


def _export(root: Path, output: Path) -> moves.FolderSnapshot:
    export_manifest([root], output, scope="audio_only", decode_lossless=False, ffmpeg=None)
    header, entries, summary = read_manifest(output)
    assert summary is not None
    return moves.FolderSnapshot(
        header["roots"][0],
        tuple(entries),
        summary["files"],
        summary["complete"],
        summary["error_count"],
        summary["reused_entries"],
    )


def test_exported_manifests_and_an_inventory_row_still_need_scope_evidence(tmp_path: Path) -> None:
    library = tmp_path / "Library"
    old, new = library / "Album", library / "Renamed"
    old.mkdir(parents=True)
    track = old / "01.flac"
    track.write_bytes(b"synthetic bytes for a manifest, not decoded")
    before = _export(old, tmp_path / "before.jsonl")
    old.rename(new)
    after = _export(new, tmp_path / "after.jsonl")

    row = _gone(track)
    row.size_bytes, row.modified_time_ns = before.entries[0].size, before.entries[0].mtime_ns
    left_out = LeftOut(SavedFolders(reached=(SavedFolder.of(library),)))
    records = moves.folder_records([row], left_out=left_out)
    assert not left_out.gone and not left_out.unread
    assert not compare(before, after, records, scope_complete=False)
    assert compare(before, after, records) == (
        moves.TrackMatch(17, before.entries[0], after.entries[0]),
    )


@pytest.mark.parametrize("state", ["away", "unknown", "unrelated", "nonrecursive"])
def test_a_saved_folder_must_have_reached_each_old_path(tmp_path: Path, state: str) -> None:
    library = SavedFolder.of(tmp_path, recursive=state != "nonrecursive")
    folders = {
        "away": SavedFolders(away=(library,)),
        "unknown": SavedFolders(),
        "unrelated": SavedFolders(reached=(SavedFolder.of(tmp_path / "Elsewhere"),)),
        "nonrecursive": SavedFolders(reached=(library,)),
    }[state]
    row = _gone(tmp_path / "Album" / "01.flac")
    assert not moves.folder_records([row], left_out=LeftOut(folders))


@pytest.mark.parametrize(
    "state", ["available", "unknown", "unreachable", "error", "retired", "other_path", "unloaded"]
)
def test_one_unproven_row_blocks_the_entire_inventory(tmp_path: Path, state: str) -> None:
    first = _gone(tmp_path / "01.flac")
    second = _gone(tmp_path / "02.flac", 18)
    if state == "available":
        second.status = "ok"
    elif state == "unknown":
        second.error_message = None
    elif state == "unreachable":
        second.error_message = UNREACHABLE_AT_SCAN_REASON
    elif state == "error":
        second.status = "error"
    elif state == "retired":
        second.normalized_path = retired_path_key(second.normalized_path, second.id)
    elif state == "other_path":
        second.normalized_path = first.normalized_path
    elif state == "unloaded":
        del second.modified_time_ns
    left_out = LeftOut(SavedFolders(reached=(SavedFolder.of(tmp_path),)))
    assert not moves.folder_records([first, second], left_out=left_out)
