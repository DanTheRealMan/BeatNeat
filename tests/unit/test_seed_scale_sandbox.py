"""``scripts/seed_scale_sandbox.py`` (0.8.35, part QC): a large, fully synthetic sandbox.

Small builds (a few dozen tracks) in a temporary folder: the schema stays exactly what
``create_database`` made, every stored path is inside the sandbox (the path guard also finds a
path outside it, in a compressed journal payload too), the rows describe the files on disk, the
history passes the application's own validators, and the same seed gives the same sandbox with
one worker or two.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest
from scripts import seed_scale_sandbox as scale

from beatneat.config import AppPaths
from beatneat.db.compressed_text import decode, encode
from beatneat.db.file_transaction_repository import validate_file_transaction_payload
from beatneat.db.inventory_scope import normalize_path

_TRACKS = 60


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[str, object]]:
    root = tmp_path_factory.mktemp("scale") / "mp3-cleaner-uat-scale-test"
    report = scale.build(root, tracks=_TRACKS, seed=7, workers=1, guarded=5)
    return root, report


def _database(root: Path) -> Path:
    return AppPaths.from_base(root).database_path


def test_the_sandbox_keeps_the_schema_and_every_path_inside_it(
    built: tuple[Path, dict[str, object]],
) -> None:
    root, report = built

    assert report["schema_identical_to_seeded"] is True
    assert report["schema_matches_fresh"] is True
    guard = scale.scan_sandbox_paths(_database(root), root)
    assert guard["outside"] == []
    assert guard["paths_checked"] > _TRACKS
    assert "file_transaction_events.payload_compressed" in guard["columns"]
    assert json.loads((root / "scale-sandbox.json").read_text(encoding="utf-8"))["seed"] == 7


def test_the_rows_describe_the_files_on_disk(built: tuple[Path, dict[str, object]]) -> None:
    root, _report = built
    connection = sqlite3.connect(_database(root))
    try:
        rows = connection.execute(
            "SELECT path, size_bytes, modified_time_ns, status, normalized_path "
            "FROM inventory_records "
            "WHERE path LIKE ?",
            (f"%{scale.LIBRARY}%",),
        ).fetchall()
        candidates = connection.execute(
            "SELECT COUNT(*) FROM inventory_records WHERE candidate_count > 0"
        ).fetchone()[0]
        waiting = connection.execute(
            "SELECT COUNT(*) FROM inventory_records WHERE review_state = 'required'"
        ).fetchone()[0]
    finally:
        connection.close()
    present = [row for row in rows if row[3] != "unavailable"]
    gone = [row for row in rows if row[3] == "unavailable"]
    assert len(present) >= _TRACKS and gone
    library = root / "media" / scale.LIBRARY
    for path, size, mtime, _, normalized_path in present:
        file = Path(path)
        assert len(file.relative_to(library).parts) == 3
        assert normalized_path == normalize_path(file)
        stat = file.stat()
        assert (stat.st_size, stat.st_mtime_ns) == (size, mtime)
    assert not any(Path(row[0]).exists() for row in gone)
    # Production's shape: about 57 % of the tracks have candidates, about 42 % wait in Review.
    assert candidates > 0.3 * _TRACKS and 0.2 * _TRACKS < waiting < candidates


def test_the_history_passes_the_applications_own_validators(
    built: tuple[Path, dict[str, object]],
) -> None:
    root, report = built
    counts = report["counts"]
    assert isinstance(counts, dict)
    assert counts["file_transaction_events"] > 0 and counts["artwork_transaction_events"] > 0
    connection = sqlite3.connect(_database(root))
    try:
        stored = connection.execute(
            "SELECT payload_document, payload_compressed, transaction_kind FROM "
            "file_transaction_events ORDER BY sequence DESC LIMIT 20"
        ).fetchall()
    finally:
        connection.close()
    for text, compressed, kind in stored:
        validate_file_transaction_payload(text if text is not None else decode(compressed), kind)


def test_the_same_seed_gives_the_same_sandbox_with_any_worker_count(
    built: tuple[Path, dict[str, object]], tmp_path: Path
) -> None:
    root, _report = built
    other = tmp_path / "mp3-cleaner-uat-scale-two-workers"
    scale.build(other, tracks=_TRACKS, seed=7, workers=2, guarded=5)

    def content(base: Path) -> tuple[list[tuple[object, ...]], list[tuple[str, str]]]:
        connection = sqlite3.connect(_database(base))
        try:
            rows = connection.execute(
                "SELECT replace(path, ?, ''), title, artist, album, size_bytes, review_state, "
                "candidate_count FROM inventory_records ORDER BY id",
                (str(base),),
            ).fetchall()
        finally:
            connection.close()
        media = base / "media" / scale.LIBRARY
        files = sorted(
            (str(path.relative_to(media)), hashlib.sha256(path.read_bytes()).hexdigest())
            for path in media.rglob("*")
            if path.is_file()
        )
        return rows, files

    assert content(root) == content(other)


def test_the_path_guard_finds_a_path_outside_the_sandbox(
    built: tuple[Path, dict[str, object]], tmp_path: Path
) -> None:
    root, _report = built
    copy = tmp_path / "copy.sqlite3"
    source = sqlite3.connect(_database(root))
    target = sqlite3.connect(copy)
    source.backup(target)
    source.close()
    outside = r"M:\Library\Some Artist\Some Song.mp3"
    payload = json.dumps({"source": outside, "padding": "x" * 2_000})
    stored = encode(payload)
    assert isinstance(stored, bytes)
    # The copy's guards forbid changing history; this copy plants a bad path on purpose.
    for (name,) in target.execute(
        "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name IN "
        "('file_transaction_events', 'workflow_activity_events')"
    ).fetchall():
        target.execute(f'DROP TRIGGER "{name}"')
    target.execute(
        "UPDATE workflow_activity_events SET source_path = ? WHERE sequence = 1", (outside,)
    )
    target.execute(
        "UPDATE file_transaction_events SET payload_compressed = ? WHERE sequence = 1", (stored,)
    )
    target.commit()
    target.close()

    guard = scale.scan_sandbox_paths(copy, root)

    found = {item["column"] for item in guard["outside"]}
    assert "workflow_activity_events.source_path" in found
    assert "file_transaction_events.payload_compressed" in found


def test_every_planned_path_is_unique_at_scale() -> None:
    # Album titles repeat at scale (a compilation called "Horizon" twice): each album has its
    # own folder, compared without letter case as Windows does.
    plan = scale.plan_library(40_000, seed=835)

    assert all(len(track.relative.parts) == 3 for track in plan.tracks)
    old_paths = [track.moved_from for track in plan.tracks if track.moved_from is not None]
    assert old_paths and all(len(path.parts) == 3 for path in old_paths)
    keys = [track.relative.as_posix().casefold() for track in plan.tracks]

    assert len(plan.tracks) > 40_000
    assert len(keys) == len(set(keys))


def test_a_root_outside_the_allowed_folder_or_without_the_prefix_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The release matrix's own temporary folder lies inside the real allowed folder, so the test
    # names an allowed folder of its own that the root is outside of.
    monkeypatch.setattr(scale, "ALLOWED_PARENT", tmp_path / "allowed")
    with pytest.raises(SystemExit, match="mp3-cleaner-uat-"):
        scale._validate_root(tmp_path / "library", allow_anywhere=True)
    with pytest.raises(SystemExit, match="must be inside"):
        scale._validate_root(tmp_path / "mp3-cleaner-uat-x", allow_anywhere=False)
