"""0.9.8: albums that share a playlist file move one by one in a whole-library Rename.

Each album changes only its own lines of the playlist, its Undo puts back only those lines, and
an interrupted album finishes or goes back with its playlist lines. Synthetic songs only.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from codecs import BOM_UTF8
from pathlib import Path

import pytest
from tests.naming_fixtures import NamedLibrary, named_library
from tests.unit.automation.test_whole_rename import EXECUTE, ITEMS, _preview

from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths


def _library(library: NamedLibrary) -> tuple[list[Path], Path, list[str]]:
    """Two albums and a song already in place, named by one M3U8 playlist (BOM, CRLF)."""
    songs = library.album("Rip/A", 2) + library.album("Rip/B", 1, album="Wood")
    right = library.song("The Alders/Fair/01 - Calm.mp3", title="Calm", album="Fair")
    lists = library.root / "Lists"
    lists.mkdir()
    lines = [
        "#EXTM3U",
        "#EXTINF:12,The Alders - Song 1",
        f"../{library.below(songs[0])}",
        str(songs[2]),
        f"../{library.below(right)}",
        f"../{library.below(songs[1])}",
    ]
    playlist = lists / "Mix.m3u8"
    playlist.write_bytes(BOM_UTF8 + ("\r\n".join(lines) + "\r\n").encode())
    return songs, playlist, lines


def _expected(playlist: Path, lines: list[str], moves: dict[Path, Path]) -> bytes:
    """The playlist with each moved song's line in its own form (relative or absolute)."""
    changed = []
    for line in lines:
        if line.startswith("#"):
            changed.append(line)
            continue
        relative = not Path(line).is_absolute()
        source = (playlist.parent / line if relative else Path(line)).resolve()
        target = moves.get(source)
        if target is None:
            changed.append(line)
        elif relative:
            changed.append(os.path.relpath(target, playlist.parent).replace(os.sep, "/"))
        else:
            changed.append(str(target))
    return BOM_UTF8 + ("\r\n".join(changed) + "\r\n").encode()


def _albums(service: AutomationService, preview_id: str) -> list[list[dict[str, object]]]:
    """The moving songs of each album, in the order the Rename moves the albums."""
    rows = service.invoke(ITEMS, {"preview_id": preview_id, "kind": "move"})["items"]
    found: dict[int, list[dict[str, object]]] = {}
    for row in rows:
        found.setdefault(int(str(row["album_key"]).rsplit("/", 1)[1]), []).append(row)
    return [found[ordinal] for ordinal in sorted(found)]


def _moves(rows: list[dict[str, object]]) -> dict[Path, Path]:
    return {Path(str(row["source"])).resolve(): Path(str(row["target"])) for row in rows}


def test_albums_sharing_a_playlist_move_and_undo_one_by_one(tmp_path: Path) -> None:
    with named_library(tmp_path, playlist_files_follow_changes=True) as library:
        songs, playlist, lines = _library(library)
        before = playlist.read_bytes()
        service = library.service
        plan = _preview(service)
        assert plan["albums"]["move"] == 2 and plan["albums"]["held"] == 0
        assert plan["playlist_count"] == 1
        query = {"preview_id": plan["preview_id"]}
        warnings = service.invoke(ITEMS, {**query, "kind": "warnings"})["items"]
        assert not any("shared_playlist" in row for row in warnings)
        listed = service.invoke(ITEMS, {**query, "kind": "playlists"})["items"]
        assert sorted(str(row["reason"]).rsplit(" ", 1)[-1] for row in listed) == ["3", "4", "6"]
        assert sorted(len(rows) for rows in _albums(service, plan["preview_id"])) == [1, 2]

        run = service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        assert run["status"] == "completed", run
        assert run["result"]["renamed_count"] == 3 and run["result"]["failed_albums"] == 0
        first, second = _albums(service, plan["preview_id"])
        assert all(not song.exists() for song in songs)
        every = {**_moves(first), **_moves(second)}
        assert playlist.read_bytes() == _expected(playlist, lines, every)
        # Undo the first album while the second album's lines stay in their new place.
        service.undo_filename_rename(str(first[0]["operation_id"]))
        assert playlist.read_bytes() == _expected(playlist, lines, _moves(second))
        assert {song.exists() for song in songs if song.resolve() in _moves(first)} == {True}
        assert not any(song.exists() for song in songs if song.resolve() in _moves(second))
        service.undo_filename_rename(str(second[0]["operation_id"]))
        assert playlist.read_bytes() == before
        assert all(song.exists() for song in songs)
        assert not service.recovery_attention()["items"]


def test_an_undo_changes_only_its_lines_in_a_playlist_changed_outside(tmp_path: Path) -> None:
    with named_library(tmp_path, playlist_files_follow_changes=True) as library:
        songs, playlist, _ = _library(library)
        before = playlist.read_bytes()
        service = library.service
        plan = _preview(service)
        run = service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        assert run["result"]["renamed_count"] == 3
        first, second = _albums(service, plan["preview_id"])
        # The last album's Undo finds the playlist as it left it and restores its backup.
        service.undo_filename_rename(str(second[0]["operation_id"]))
        changed = playlist.read_bytes().replace(b"#EXTINF:12,", b"#EXTINF:13,")
        playlist.write_bytes(changed)
        undone = service.undo_filename_rename(str(first[0]["operation_id"]))
        (left,) = undone["playlists_left"]
        assert (left["path"], left["code"]) == (str(playlist), "playlist_own_lines")
        assert playlist.read_bytes() == before.replace(b"#EXTINF:12,", b"#EXTINF:13,") != before
        assert all(song.exists() for song in songs)
        assert not service.recovery_attention()["items"]


def test_the_undo_evidence_binds_the_lines_it_puts_back(tmp_path: Path) -> None:
    from beatneat.db.filename_rename_repository import validate_filename_playlist_evidence

    with named_library(tmp_path, playlist_files_follow_changes=True) as library:
        _, playlist, _ = _library(library)
        previewed = playlist.read_bytes()
        service = library.service
        plan = _preview(service)
        service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        first, _ = _albums(service, plan["preview_id"])
        operation = str(first[0]["operation_id"])
        service.undo_filename_rename(operation)
        with service.engine.connect() as db:
            undo_id, document, applied = db.exec_driver_sql(
                "SELECT u.operation_id,u.payload_document,a.payload_document "
                "FROM filename_rename_events u JOIN filename_rename_events a "
                "ON a.operation_id=u.parent_operation_id AND a.event_type='COMMITTED' "
                "WHERE u.parent_operation_id=? AND u.event_index=1",
                (operation,),
            ).one()
            evidence = db.exec_driver_sql(
                "SELECT evidence_document FROM filename_playlist_checkpoints "
                "WHERE operation_id=? AND phase='PREPARED'",
                (undo_id,),
            ).scalar_one()
        # The Undo journals its Rename's own plan; the shared edit names the playlist as the
        # preview read it, which binds the other albums' lines the Undo may leave in place.
        assert document == applied
        stored = json.loads(document)["plan_document"]
        assert json.loads(stored)["playlist_edits"][0]["shared"] == {
            "size": len(previewed),
            "sha256": hashlib.sha256(previewed).hexdigest(),
        }
        validate_filename_playlist_evidence(undo_id, "filename_undo", "PREPARED", stored, evidence)
        proof = json.loads(evidence)
        (swap,) = proof["files"]
        assert (
            swap["before"]["identity"]["sha256_hex"] == swap["rollback"]["identity"]["sha256_hex"]
        )
        swap["staged"]["identity"]["size_bytes"] += 1
        with pytest.raises(ValueError):
            validate_filename_playlist_evidence(
                undo_id, "filename_undo", "PREPARED", stored, json.dumps(proof)
            )


def test_a_playlist_changed_after_the_preview_holds_only_its_albums(tmp_path: Path) -> None:
    with named_library(tmp_path, playlist_files_follow_changes=True) as library:
        songs, playlist, _ = _library(library)
        other = library.song("Rip/C/one.mp3", title="One", album="Pier")
        service = library.service
        plan = _preview(service)
        playlist.write_bytes(playlist.read_bytes() + b"#Added later\r\n")
        run = service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        assert run["status"] == "completed", run
        assert run["result"]["failed_albums"] == 2 and run["result"]["renamed_count"] == 1
        assert all(song.exists() for song in songs) and not other.exists()
        held = [
            row
            for row in service.invoke(ITEMS, {"preview_id": plan["preview_id"]})["items"]
            if row["route"] == "held"
        ]
        assert held and all("Mix.m3u8" in str(row["reason"]) for row in held)


def test_many_playlists_move_with_each_album_within_the_limit(tmp_path: Path) -> None:
    with named_library(tmp_path, playlist_files_follow_changes=True) as library:
        songs = [
            library.song(f"Rip/{number}/a.mp3", title="One", album=f"Album {number}")
            for number in range(4)
        ]
        lists = library.root / "Lists"
        lists.mkdir()
        # 22 playlists for each of the first three albums, 65 for the last one.
        counts = (22, 22, 22, 65)
        for number, (song, count) in enumerate(zip(songs, counts, strict=True)):
            for copy in range(count):
                (lists / f"{number}-{copy:02d}.m3u").write_text(f"{song}\n", encoding="ascii")
        service = library.service
        plan = _preview(service)
        assert plan["albums"]["move"] == 3 and plan["albums"]["held"] == 1
        held = service.invoke(ITEMS, {"preview_id": plan["preview_id"], "kind": "held"})
        assert "More than 64 playlists" in held["items"][0]["reason"]
        run = service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        assert run["result"]["renamed_count"] == 3
        changed = [path for path in lists.iterdir() if "Rip" not in path.read_text("ascii")]
        assert len(changed) == 66 and songs[3].exists()


_CHILD = """
import os
import sys
from pathlib import Path
from tests.platform_path_isolation import AppDataIsolation

isolation = AppDataIsolation()
from beatneat.application import filename_playlist_recovery as recovery
from beatneat.application import playlist_file_transactions
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths

root, mode, identifier, step = sys.argv[1:]
service = AutomationService.open(AppPaths.from_base(Path(root) / "app"))
name = {
    "publish": "publish_filename_playlists",
    "swap": "publish_playlist_swap",
    "commit": "commit_filename_playlists",
}[step]
if (mode, step) == ("undo", "swap"):  # 0.9.10: an Undo first looks which playlists it leaves
    recovery = playlist_file_transactions
actual = getattr(recovery, name)
calls = []

def interrupt(*args, **kwargs):
    # Stop in the second album, or in the Undo: before it is ready to publish its playlist,
    # once it is ready, or once the playlist is published but before the album's receipt.
    calls.append(1)
    if len(calls) == (1 if mode == "undo" else 2):
        os._exit(31)
    return actual(*args, **kwargs)

setattr(recovery, name, interrupt)
if mode == "undo":
    service.undo_filename_rename(identifier)
else:
    service.invoke("library.rename.batch.execute", {"confirmation_id": identifier})
"""


@pytest.mark.parametrize(
    "mode,step",
    [
        ("apply", "publish"),
        ("apply", "commit"),
        ("undo", "publish"),
        ("undo", "swap"),
        ("undo", "commit"),
    ],
)
def test_an_interrupted_album_finishes_or_goes_back_with_its_playlist_lines(
    tmp_path: Path, mode: str, step: str
) -> None:
    with named_library(tmp_path, playlist_files_follow_changes=True) as library:
        songs, playlist, lines = _library(library)
        service = library.service
        plan = _preview(service)
        identifier = plan["confirmation_id"]
        first, second = (_moves(rows) for rows in _albums(service, plan["preview_id"]))
        if mode == "undo":
            service.invoke(EXECUTE, {"confirmation_id": identifier})
            # Undo the first album after the second changed its own line.
            done, _ = _albums(service, plan["preview_id"])
            identifier = str(done[0]["operation_id"])
    child = subprocess.run(
        [sys.executable, "-c", _CHILD, str(tmp_path), mode, identifier, step],
        check=False,
        capture_output=True,
        # os._exit skips teardown. Keep the child's private AppData inside this case.
        env={**os.environ, "TEMP": str(tmp_path), "TMP": str(tmp_path), "TMPDIR": str(tmp_path)},
        timeout=300,
    )
    assert child.returncode == 31, child.stderr[-2000:]
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        recover_media_transactions(service.session_factory, collect_failures=True)
        assert not service.recovery_attention()["items"]
        if mode == "undo":
            # The Undo finished, or went back: only the second album's line is new, or both.
            expected = {**first, **second} if step == "publish" else second
        elif step == "commit":
            expected = {**first, **second}
        else:
            # The second album went back with its playlist line; the first stays done.
            expected = first
        assert playlist.read_bytes() == _expected(playlist, lines, expected)
        assert {song for song in songs if song.exists()} == {
            song for song in songs if song.resolve() not in expected
        }
    finally:
        service.close()
