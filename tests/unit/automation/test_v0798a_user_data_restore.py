"""0.7.98 part A: the user data past duplicate removals lost, read from a Plex
database backup and restored to the retained copies (audit, preview, execute, undo, journal).

Example: Plex's autoEmptyTrash deleted the removed items with their ratings and
plays; the only copy is in Plex's own database backups (com.plexapp.plugins.library.db-YYYY-MM-DD),
whose full-text tables use Plex's "collating" tokenizer, so ``pragma quick_check`` and any FTS query
fail. The backups here are tiny synthetic Plex-like SQLite files (with such a tokenizer written into
the schema); the Plex server is the in-process fake of the removal tests. Nothing real is read.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path, PureWindowsPath
from typing import Any

import pytest
from tests.unit.automation.test_v0798a_duplicate_user_data import _Library, make_library

from beatneat.application.plex_backup_user_data import (
    PlexBackupError,
    read_backup_user_data,
)
from beatneat.application.plex_integration import PlexPathMapper
from beatneat.audio.user_frames import read_user_frames
from beatneat.db import sqlite_library

_SCHEMA = (
    "CREATE TABLE accounts (id INTEGER PRIMARY KEY, name TEXT)",
    "CREATE TABLE metadata_items (id INTEGER PRIMARY KEY, guid TEXT, title TEXT, "
    "metadata_type INTEGER, user_fields TEXT)",
    "CREATE TABLE media_items (id INTEGER PRIMARY KEY, metadata_item_id INTEGER)",
    "CREATE TABLE media_parts (id INTEGER PRIMARY KEY, media_item_id INTEGER, file TEXT)",
    "CREATE TABLE metadata_item_settings (id INTEGER PRIMARY KEY, account_id INTEGER, "
    "guid TEXT, rating REAL, view_offset INTEGER, view_count INTEGER, last_viewed_at INTEGER, "
    "skip_count INTEGER, last_skipped_at INTEGER)",
    "CREATE TABLE tags (id INTEGER PRIMARY KEY, tag TEXT, tag_type INTEGER)",
    "CREATE TABLE taggings (id INTEGER PRIMARY KEY, metadata_item_id INTEGER, tag_id INTEGER, "
    '"index" INTEGER)',
    "CREATE VIRTUAL TABLE fts4_metadata_titles USING fts4(title)",
)
_TAG_TYPES = {"genre": 1, "collection": 2, "label": 11, "mood": 300, "style": 301}


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Library]:
    yield from make_library(tmp_path, monkeypatch)


def plex_backup(path: Path, items: list[dict[str, Any]]) -> Path:
    """A Plex-like library database: tracks, their parts, user data per account and tags, and a
    full-text table whose tokenizer only Plex has (any query of it fails, as with a real backup)."""

    connection = sqlite_library.connect(path)
    try:
        for statement in _SCHEMA:
            connection.execute(statement)
        connection.execute("INSERT INTO accounts VALUES (1, 'owner'), (2, 'guest')")
        tag_ids: dict[tuple[str, str], int] = {}
        for number, item in enumerate(items, start=1):
            item_id = int(item["id"])
            connection.execute(
                "INSERT INTO metadata_items VALUES (?, ?, ?, 10, '')",
                (item_id, item["guid"], item.get("title", "High Hopes")),
            )
            connection.execute("INSERT INTO media_items VALUES (?, ?)", (item_id, item_id))
            connection.execute(
                "INSERT INTO media_parts VALUES (?, ?, ?)", (item_id, item_id, item["file"])
            )
            for account, values in item.get("settings", {}).items():
                connection.execute(
                    "INSERT INTO metadata_item_settings (account_id, guid, rating, view_count, "
                    "last_viewed_at, skip_count) VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        account,
                        item["guid"],
                        values.get("rating"),
                        values.get("view_count", 0),
                        values.get("last_viewed_at"),
                        values.get("skip_count", 0),
                    ),
                )
            for kind, values in item.get("tags", {}).items():
                for index, value in enumerate(values):
                    key = (kind, value)
                    if key not in tag_ids:
                        tag_ids[key] = len(tag_ids) + 1
                        connection.execute(
                            "INSERT INTO tags VALUES (?, ?, ?)",
                            (tag_ids[key], value, _TAG_TYPES[kind]),
                        )
                    connection.execute(
                        'INSERT INTO taggings (metadata_item_id, tag_id, "index") VALUES (?, ?, ?)',
                        (item_id, tag_ids[key], index),
                    )
            del number
        connection.commit()
        connection.execute("PRAGMA writable_schema=ON")
        connection.execute(
            "UPDATE sqlite_master SET sql = 'CREATE VIRTUAL TABLE fts4_metadata_titles USING "
            "fts4(title, tokenize=collating)' WHERE name = 'fts4_metadata_titles'"
        )
        connection.commit()
    finally:
        connection.close()
    return path


def _past_removal(library: _Library) -> dict[str, Any]:
    """A removal before 0.7.98 (no user-data carry); then Plex emptied its trash."""

    library.service.update_settings({"duplicate_copies_carry_user_data": "off"})
    result = library.remove()
    assert result["files_removed"] == 1
    library.service.update_settings({"duplicate_copies_carry_user_data": "carry_or_refuse"})
    del library.plex.tracks["104"]
    del library.plex.user["104"]
    return result


def _backup(library: _Library, tmp_path: Path, **overrides: Any) -> Path:
    removed = {
        "id": 104,
        "guid": "local://104",
        "file": "/music/Device Copies/iPod-1/High Hopes.mp3",
        "settings": {
            1: {"rating": 8.0, "view_count": 7, "last_viewed_at": 1792537644, "skip_count": 1}
        },
        "tags": {
            "collection": ["Road Trip"],
            "label": ["Party"],
            "mood": ["Upbeat"],
            "style": ["Pop/Rock"],
        },
    }
    removed.update(overrides)
    kept = {"id": 101, "guid": "local://101", "file": "/music/Main Library/Panic/High Hopes.mp3"}
    folder = tmp_path / f"plex-db-{len(list(tmp_path.glob('plex-db-*')))}"
    folder.mkdir()
    return plex_backup(folder / "com.plexapp.plugins.library.db-2026-10-28", [removed, kept])


def _invoke(library: _Library, operation: str, **arguments: Any) -> dict[str, Any]:
    return library.service.invoke(operation, arguments)


def test_the_audit_finds_the_lost_rating_plays_tags_and_frames(
    library: _Library, tmp_path: Path
) -> None:
    removal = _past_removal(library)
    backup = _backup(library, tmp_path)

    audit = _invoke(library, "library.duplicates.user_data.audit", backup_path=str(backup))

    assert audit["read_only"] is True
    assert audit["counts"]["restorable"] == 1
    assert audit["counts"]["rated"] == 1 and audit["counts"]["played"] == 1
    (item,) = audit["items"]
    assert item["removed_path"] == str(library.removed)
    assert item["run_id"] == removal["run_id"]
    assert item["target_path"] == str(library.kept)
    assert item["removed_plex"]["user_rating"] == 8.0
    assert item["removed_plex"]["view_count"] == 7
    assert item["plex_plan"]["rating"] == {"before": None, "after": 8.0}
    assert item["plex_plan"]["plays_to_add"] == 7
    # From a backup Plex cannot say which mood a listener added: collections and labels only.
    assert item["plex_plan"]["tags_to_add"] == {"collection": ["Road Trip"], "label": ["Party"]}
    assert item["plex_plan"]["tags_not_carried"] == {"mood": ["Upbeat"]}
    assert item["styles_not_carried"] == ["Pop/Rock"]
    assert item["frames_source"] == "managed_recovery"
    assert item["frames_plan"]["plan"]["tag_system"] == "id3"
    assert audit["backup"]["accounts"] == [
        {"id": 1, "name": "owner"},
        {"id": 2, "name": "guest"},
    ]
    assert "scrobble" in audit["limitations"]
    assert library.plex.writes() == []


def test_the_restore_carries_journals_and_is_undone(library: _Library, tmp_path: Path) -> None:
    _past_removal(library)
    backup = _backup(library, tmp_path)
    preview = _invoke(
        library, "library.duplicates.user_data.restore.preview", backup_path=str(backup)
    )
    assert preview["target_count"] == 1 and preview["confirmation_id"]
    with pytest.raises(ValueError, match="changed since the preview"):
        _invoke(
            library,
            "library.duplicates.user_data.restore.execute",
            backup_path=str(backup),
            confirmation_id="0" * 64,
        )

    result = _invoke(
        library,
        "library.duplicates.user_data.restore.execute",
        backup_path=str(backup),
        confirmation_id=preview["confirmation_id"],
    )

    assert result["status"] == "completed", result
    kept = library.plex.user["101"]
    assert kept["userRating"] == 8.0 and kept["viewCount"] == 7
    assert kept["tags"] == {"collection": ["Road Trip"], "label": ["Party"]}
    frames = read_user_frames(library.kept)
    assert frames is not None
    assert {frame.identity for frame in frames.frames} == {"id3:popm:no@email", "id3:pcnt"}
    journal = _invoke(library, "library.duplicates.user_data.journal", run_id=result["run_id"])
    (entry,) = journal["entries"]
    assert entry["state"] == "CARRIED"
    assert entry["started"]["origin"] == "restore"
    assert entry["started"]["removed"][0]["plex"]["user_rating"] == 8.0
    again = _invoke(library, "library.duplicates.user_data.audit", backup_path=str(backup))
    assert again["counts"]["already_restored"] == 1 and again["counts"]["restorable"] == 0

    undo = _invoke(
        library,
        "library.duplicates.user_data.restore.undo",
        operation_id=result["undo"]["operation_id"],
    )

    assert undo["status"] == "completed", undo
    kept = library.plex.user["101"]
    assert kept["userRating"] is None and kept["viewCount"] == 0
    assert kept["tags"] == {"collection": [], "label": []}
    frames = read_user_frames(library.kept)
    assert frames is not None and frames.frames == ()
    assert (
        _invoke(library, "library.duplicates.user_data.audit", backup_path=str(backup))["counts"][
            "restorable"
        ]
        == 1
    )


def test_statuses_for_shared_identity_missing_items_and_other_accounts(
    library: _Library, tmp_path: Path
) -> None:
    library.service.update_settings({"duplicate_copies_user_data_file_frames": "off"})
    _past_removal(library)
    shared = _backup(library, tmp_path, guid="plex://track/5d07cdcf403c640290f61d67", tags={})
    library.plex.tracks["101"]["guid"] = "plex://track/5d07cdcf403c640290f61d67"

    audit = _invoke(library, "library.duplicates.user_data.audit", backup_path=str(shared))
    assert [item["status"] for item in audit["items"]] == ["shared_identity"]

    library.plex.tracks["101"]["guid"] = "local://101"
    guest = _backup(library, tmp_path, settings={2: {"rating": 6.0, "view_count": 2}}, tags={})
    owner = _invoke(library, "library.duplicates.user_data.audit", backup_path=str(guest))
    assert [item["status"] for item in owner["items"]] == ["nothing_lost"]
    other = _invoke(
        library, "library.duplicates.user_data.audit", backup_path=str(guest), account_id=2
    )
    assert [item["status"] for item in other["items"]] == ["restorable"]

    missing = _backup(library, tmp_path, file="/music/elsewhere/High Hopes.mp3")
    gone = _invoke(library, "library.duplicates.user_data.audit", backup_path=str(missing))
    assert [item["status"] for item in gone["items"]] == ["not_in_backup"]


def test_a_retained_copy_outside_plex_is_reported_not_restored(
    library: _Library, tmp_path: Path
) -> None:
    library.service.update_settings({"duplicate_copies_user_data_file_frames": "off"})
    _past_removal(library)
    backup = _backup(library, tmp_path)
    del library.plex.tracks["101"]

    audit = _invoke(library, "library.duplicates.user_data.audit", backup_path=str(backup))

    assert [item["status"] for item in audit["items"]] == ["target_not_in_plex"]
    preview = _invoke(
        library, "library.duplicates.user_data.restore.preview", backup_path=str(backup)
    )
    assert preview["confirmation_id"] is None


def test_a_backup_with_a_write_ahead_log_or_another_file_is_refused(
    library: _Library, tmp_path: Path
) -> None:
    _past_removal(library)
    backup = _backup(library, tmp_path)
    backup.with_name(backup.name + "-wal").write_bytes(b"x" * 32)

    with pytest.raises(PlexBackupError, match="write-ahead log"):
        _invoke(library, "library.duplicates.user_data.audit", backup_path=str(backup))

    not_plex = tmp_path / "other.db"
    connection = sqlite_library.connect(not_plex)
    connection.execute("CREATE TABLE x (id INTEGER)")
    connection.commit()
    connection.close()
    with pytest.raises(PlexBackupError, match="not a Plex library database"):
        _invoke(library, "library.duplicates.user_data.audit", backup_path=str(not_plex))


def test_the_reader_maps_the_qnap_alias_and_never_touches_the_fts_tables(tmp_path: Path) -> None:
    backup = plex_backup(
        tmp_path / "library.db-2026-10-25",
        [
            {
                "id": 245341,
                "guid": "local://245341",
                "file": "/share/CACHEDEV1_DATA/Media/Music/Unfiled/"
                "Panic! At the Disco - High Hopes.mp3",
                "settings": {1: {"view_count": 7, "last_viewed_at": 1792537644}},
            }
        ],
    )
    mapper = PlexPathMapper("M:\\Music", "/share/Media/Music")
    wanted = str(PureWindowsPath("M:\\Music\\Unfiled\\Panic! At the Disco - High Hopes.mp3"))

    read = read_backup_user_data(backup, [wanted], to_windows=mapper.to_windows)

    (data,) = read.user_data.values()
    assert data.view_count == 7 and data.last_viewed_at == 1792537644
    assert data.guid == "local://245341" and data.source == "backup"
    assert read.facts["tracks"] == 1
    # The backup is untouched (immutable read: no journal or lock files beside it).
    assert sorted(path.name for path in tmp_path.iterdir()) == ["library.db-2026-10-25"]


def test_an_older_backup_fills_the_gaps_of_the_newer_one(library: _Library, tmp_path: Path) -> None:
    """Example: the newer backup lacks the copies removed and purged before it; the older
    backup still has them (the reference script read both, newest first)."""

    library.service.update_settings({"duplicate_copies_user_data_file_frames": "off"})
    _past_removal(library)
    newer = _backup(library, tmp_path, file="/music/purged/High Hopes.mp3")
    older = _backup(library, tmp_path)

    alone = _invoke(library, "library.duplicates.user_data.audit", backup_path=str(newer))
    both = _invoke(
        library,
        "library.duplicates.user_data.audit",
        backup_path=str(newer),
        fallback_backup_paths=[str(older)],
    )

    assert [item["status"] for item in alone["items"]] == ["not_in_backup"]
    (item,) = both["items"]
    assert item["status"] == "restorable" and item["backup"] == older.name
    assert both["fallback_backups"][0]["found"] == 1
    preview = _invoke(
        library,
        "library.duplicates.user_data.restore.preview",
        backup_path=str(newer),
        fallback_backup_paths=[str(older)],
    )
    assert preview["target_count"] == 1


def test_a_wal_mode_backup_with_an_empty_log_is_read_and_left_as_it_was(tmp_path: Path) -> None:
    """Plex's backups can be WAL-mode files with an empty
    -wal and a -shm beside them; the immutable read reads them and changes none of the three."""

    backup = plex_backup(
        tmp_path / "library.db-2026-10-28",
        [
            {
                "id": 64706,
                "guid": "local://64706",
                "file": "/music/Billboard Hot 100 Singles 1980/92 Broken Hearted Me.mp3",
                "settings": {1: {"view_count": 1, "last_viewed_at": 1753117754}},
            }
        ],
    )
    connection = sqlite_library.connect(backup)
    try:
        assert connection.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    finally:
        connection.close()
    backup.with_name(backup.name + "-wal").write_bytes(b"")
    backup.with_name(backup.name + "-shm").write_bytes(b"\0" * 32_768)
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    mapper = PlexPathMapper(str(tmp_path / "Music"), "/music")
    wanted = str(tmp_path / "Music" / "Billboard Hot 100 Singles 1980" / "92 Broken Hearted Me.mp3")

    read = read_backup_user_data(backup, [wanted], to_windows=mapper.to_windows)

    (data,) = read.user_data.values()
    assert data.view_count == 1 and data.last_viewed_at == 1753117754
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before
