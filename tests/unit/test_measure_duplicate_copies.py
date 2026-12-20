"""0.7.61: the read-only duplicate-copies measurement script (scripts/measure_duplicate_copies.py).

The script opens an inventory database read-only (``mode=ro``, ``PRAGMA query_only``), runs the
audit engine, and reports the requested counts and a pilot set. A synthetic library and
database only; the test checks the database is not written.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1
from scripts import measure_duplicate_copies as measure

from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths


def _mp3(path: Path, *, title: str, marker: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=["The B-52's"]))
    tags.add(TALB(encoding=3, text=["Cosmic Thing"]))
    tags.save(path, v2_version=3)
    audio = bytearray(mpeg_frames(layer=3, frames=400, kbps=128))
    audio[200 : 200 + len(marker)] = marker
    with path.open("ab") as stream:
        stream.write(bytes(audio))
    return path


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_the_measurement_reports_groups_collisions_and_a_pilot_read_only(tmp_path: Path) -> None:
    music = tmp_path / "Music"
    filed = music / "Main Library" / "B-52s"
    kept = _mp3(filed / "Love Shack.mp3", title="Love Shack", marker=b"AAAA")
    copy = filed / "Love Shack-Copy(1).mp3"
    shutil.copy2(kept, copy)
    other = _mp3(music / "Device Copies" / "Roam.mp3", title="Roam", marker=b"BBBB")
    shutil.copy2(other, music / "Main Library" / "Roam.mp3")
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        service.add_root(music)
        service.scan(roots=[music])
    finally:
        service.close()
    database = tmp_path / "app" / "data" / "inventory.sqlite3"
    if not database.exists():
        database = next((tmp_path / "app").rglob("inventory.sqlite3"))
    before = _sha(database)
    collisions = tmp_path / "refused.json"
    collisions.write_text(
        json.dumps({str(kept): "target_collision", str(copy): "target_collision"}),
        encoding="utf-8",
    )
    pilot = tmp_path / "pilot.json"
    summary = tmp_path / "summary.json"

    assert (
        measure.main(
            [
                "--database",
                str(database),
                "--output-dir",
                str(tmp_path / "out"),
                "--collisions",
                str(collisions),
                "--pilot",
                str(pilot),
                "--pilot-size",
                "5",
                "--summary",
                str(summary),
            ]
        )
        == 0
    )

    result = json.loads(summary.read_text(encoding="utf-8"))
    assert result["summary"]["by_status"]["copies"] == 2
    assert result["summary"]["copies_by_proof"]["identical_file"] == 2
    assert result["summary"]["by_folder_relation"] == {"same_folder": 1, "cross_folder": 1}
    assert result["target_collisions"]["target_collision_files"] == 2
    assert result["target_collisions"]["outcome"] == {"removable": 2}
    document = json.loads(pilot.read_text(encoding="utf-8"))
    assert document["group_count"] == 2 and len(document["group_ids"]) == 2
    assert set(document["paths"]) >= {str(kept), str(copy)}
    assert Path(result["report"]["path"]).is_file()
    assert _sha(database) == before


def test_the_database_is_opened_read_only(tmp_path: Path) -> None:
    import sqlite3

    database = tmp_path / "inventory.sqlite3"
    sqlite3.connect(database).execute("CREATE TABLE t (x INTEGER)").connection.commit()
    connection = measure.connect_read_only(database)
    try:
        with pytest.raises(sqlite3.OperationalError):
            connection.execute("INSERT INTO t VALUES (1)")
    finally:
        connection.close()
