from __future__ import annotations

import csv
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import insert

from beatneat.application.library_export import LibraryExportError, LibraryExportService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel


def _service(tmp_path: Path, name: str = "Song.mp3") -> LibraryExportService:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    now = datetime(2026, 8, 2, tzinfo=UTC)
    with session_factory.begin() as session:
        session.execute(
            insert(InventoryRecordModel),
            [
                {
                    "path": str(tmp_path / "Music" / "Artist" / name),
                    "normalized_path": str(tmp_path / "Music" / "Artist" / name).casefold(),
                    "filename": name,
                    "size_bytes": 123,
                    "modified_time_ns": 456,
                    "status": "ok",
                    "discovered_at": now,
                    "title": "Song title",
                    "artist": "Artist",
                    "album": "Album",
                    "duration_seconds": 182.5,
                    "bitrate": 320000,
                    "sample_rate": 44100,
                    "artwork_count": 1,
                    "metadata_state": "read",
                    "fingerprint_state": "ready",
                    "provider_lookup_state": "completed",
                    "identification_state": "identified",
                    "confidence_score": 0.91,
                    "recording_confidence_band": "strong",
                    "release_confidence_band": "strong",
                    "review_state": "required",
                    "candidate_count": 1,
                }
            ],
        )
    return LibraryExportService(session_factory)


def test_csv_export_defaults_to_filename_only_privacy(tmp_path: Path) -> None:
    target = tmp_path / "report.csv"

    result = _service(tmp_path).export(target=target, export_format="csv")

    with target.open(newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    assert result.record_count == 1
    assert rows[0]["path"] == "Song.mp3"
    assert rows[0]["title"] == "Song title"
    assert str(tmp_path) not in target.read_text(encoding="utf-8-sig")


def test_json_export_can_use_explicit_relative_paths(tmp_path: Path) -> None:
    target = tmp_path / "report.json"

    _service(tmp_path).export(
        target=target,
        export_format="json",
        path_privacy="relative",
        relative_root=tmp_path / "Music",
    )

    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload[0]["path"] == str(Path("Artist") / "Song.mp3")


def test_m3u8_export_includes_bounded_metadata_and_selected_absolute_path(
    tmp_path: Path,
) -> None:
    target = tmp_path / "playlist.m3u8"

    _service(tmp_path).export(
        target=target,
        export_format="m3u8",
        path_privacy="absolute",
    )

    text = target.read_text(encoding="utf-8")
    assert text.startswith("#EXTM3U\n#EXTINF:182,Artist - Song title\n")
    assert str(tmp_path / "Music" / "Artist" / "Song.mp3") in text


@pytest.mark.parametrize("name", ["#1 Song.mp3", " Song.mp3"])
def test_m3u8_export_names_every_song_so_that_players_find_it(tmp_path: Path, name: str) -> None:
    target = tmp_path / "playlist.m3u8"

    _service(tmp_path, name).export(target=target, export_format="m3u8")

    assert target.read_text(encoding="utf-8-sig").splitlines()[2] == f"./{name}"


def test_export_refuses_overwrite_without_separate_authorization(tmp_path: Path) -> None:
    target = tmp_path / "report.csv"
    target.write_text("keep", encoding="utf-8")

    with pytest.raises(LibraryExportError, match="already exists"):
        _service(tmp_path).export(target=target, export_format="csv")

    assert target.read_text(encoding="utf-8") == "keep"
