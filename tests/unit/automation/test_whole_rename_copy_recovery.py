"""A copy in a whole-library run keeps the ordinary filename recovery and Undo contract."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from tests.naming_fixtures import named_library
from tests.unit.automation.test_whole_rename import EXECUTE, ITEMS, _preview

from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths

_CHILD = """
import os
import sys
from pathlib import Path
from tests.platform_path_isolation import AppDataIsolation

isolation = AppDataIsolation()
from beatneat.application.filename_rename import FilenameRenameService
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths

root, mode, identifier, step = sys.argv[1:]
service = AutomationService.open(AppPaths.from_base(Path(root) / "app"))
move = FilenameRenameService._move_member
count = 0

def interrupt(*args, **kwargs):
    global count
    move(*args, **kwargs)
    count += 1
    if count == int(step):
        os._exit(31)

FilenameRenameService._move_member = staticmethod(interrupt)
if mode == "undo":
    service.undo_filename_rename(identifier)
else:
    service.invoke("library.rename.batch.execute",
                   {"confirmation_id": identifier, "keep_copies": True})
"""


def _files(root: Path) -> dict[Path, bytes]:
    return {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}


@pytest.mark.parametrize("undo", [False, True], ids=["apply", "undo"])
@pytest.mark.parametrize("step", [1, 2, 3])
def test_startup_recovers_each_interrupted_album_member(
    tmp_path: Path, undo: bool, step: int
) -> None:
    with named_library(tmp_path) as library:
        library.album("Incoming", 3)
        root = library.root
        original = _files(root)
        service = library.service
        plan = _preview(service)
        identifier = plan["copy_confirmation_id"]
        query = {"preview_id": plan["preview_id"]}
        rows = service.invoke(ITEMS, query)["items"]
        renamed = {Path(r["target"]): original[Path(r["source"])] for r in rows}
        assert len(renamed) == len(original) == 3
        if undo:
            run = service.invoke(EXECUTE, {"confirmation_id": identifier, "keep_copies": True})
            assert run["result"]["renamed_count"] == 3
            identifier = service.invoke(ITEMS, query)["items"][0]["operation_id"]
            assert _files(root) == renamed

    mode = "undo" if undo else "apply"
    child = subprocess.run(
        [sys.executable, "-c", _CHILD, str(tmp_path), mode, identifier, str(step)],
        check=False,
        capture_output=True,
        # os._exit skips teardown. Keep the child's private AppData inside this case.
        env={**os.environ, "TEMP": str(tmp_path), "TMP": str(tmp_path), "TMPDIR": str(tmp_path)},
        timeout=300,
    )
    assert child.returncode == 31, child.stderr[-2000:]
    before, after = (renamed, original) if undo else (original, renamed)
    assert len(_files(root).keys() & after.keys()) == step
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        for _ in range(2):
            recover_media_transactions(service.session_factory, collect_failures=True)
            assert not service.recovery_attention()["items"]
            # Selected Rename commits a fully proved album and returns a split one.
            assert _files(root) == (after if step == 3 else before)
        with service.engine.connect() as db:
            phase = db.exec_driver_sql(
                "SELECT event_type FROM filename_rename_events WHERE transaction_kind=? "
                "ORDER BY event_index DESC LIMIT 1",
                ("filename_" + mode,),
            ).scalar_one()
        assert phase == ("COMMITTED" if step == 3 else "ROLLED_BACK")
    finally:
        service.close()


@pytest.mark.parametrize("copies", [False, True])
@pytest.mark.parametrize("count,absolute", [(1, False), (2, False), (1, True), (2, True)])
def test_undo_restores_every_playlist_and_song(
    tmp_path: Path, count: int, absolute: bool, copies: bool
) -> None:
    with named_library(tmp_path, playlist_files_follow_changes=True) as library:
        songs = library.album("Rip", 2)
        playlists = [library.root / name for name in ("Morning.m3u", "Evening.m3u")[:count]]
        for song, path in zip(songs[:count], playlists, strict=True):
            entry = str(song) if absolute else library.below(song)
            path.write_bytes(("#EXTM3U\r\n" + entry + "\r\n").encode())
        before = _files(library.root)
        service = library.service
        plan = _preview(service)
        choice = plan["copy_confirmation_id" if copies else "confirmation_id"]
        run = service.invoke(EXECUTE, {"confirmation_id": choice, "keep_copies": copies})
        assert run["result"]["renamed_count"] == 2
        rows = service.invoke(ITEMS, {"preview_id": plan["preview_id"]})["items"]
        assert {row["route"] for row in rows} == {"copy"}
        assert all(path.read_bytes() != before[path] for path in playlists)
        service.undo_filename_rename(rows[0]["operation_id"])
        assert _files(library.root) == before
        assert not service.recovery_attention()["items"]


def test_copy_guard_rejects_another_album_or_either_wrong_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import IntegrityError

    from beatneat.db import rename_batches

    with named_library(tmp_path) as library:
        library.album("One", 2)
        library.album("Two", 2, album="Wood")
        service = library.service
        plan = _preview(service)
        link = rename_batches.link
        checked = []

        def probe(session, key, index, operation_id, route, *args, **kwargs):
            if route == "copy" and index == 0:
                db = session.connection()
                first, other = db.exec_driver_sql(
                    "SELECT json_extract(document,'$.plan_id') FROM rename_batch_albums "
                    "WHERE preview_id=? ORDER BY ordinal",
                    (key,),
                ).scalars()
                full = db.exec_driver_sql(
                    "SELECT json_extract(payload_document,'$.plan_id') "
                    "FROM filename_rename_events WHERE operation_id=?",
                    (operation_id,),
                ).scalar_one()
                for ordinal, reviewed, executed in (
                    (0, None, None),
                    (0, first, None),
                    (0, other, full),
                    (0, first, first),
                    (1, other, full),
                ):
                    with pytest.raises(IntegrityError):
                        db.exec_driver_sql(
                            "INSERT INTO rename_batch_receipts VALUES(?,?,?,'copy','',?,?)",
                            (key, ordinal, operation_id, reviewed, executed),
                        )
                    checked.append(ordinal)
            link(session, key, index, operation_id, route, *args, **kwargs)

        monkeypatch.setattr(rename_batches, "link", probe)
        run = service.invoke(
            EXECUTE, {"confirmation_id": plan["copy_confirmation_id"], "keep_copies": True}
        )
        assert checked == [0, 0, 0, 0, 1]
        assert run["result"]["renamed_count"] == 4
