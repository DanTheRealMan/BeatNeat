from pathlib import Path

import pytest
from tests.unit.application.test_filename_rename import _seed_track

from beatneat.application.filename_rename import FilenameRenameError, FilenameRenameService
from beatneat.db.engine import create_database, create_session_factory


@pytest.mark.parametrize("problem", ["original", "renamed", "backup"])
def test_undo_refusal_names_the_song_and_never_touches_it(tmp_path: Path, problem: str) -> None:
    root = tmp_path / "library"
    root.mkdir()
    sessions = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = _seed_track(sessions, root, name="incoming/original.mp3")
    service = FilenameRenameService(sessions)
    plan = service.preview(
        (source,),
        naming_template="{title} - {artist}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    ).plan
    receipt = service.execute(plan, confirmation_id=plan.plan_id)
    target = plan.members[0].target_path
    obstacle = {"original": source, "renamed": target, "backup": receipt.backup_paths[0]}[problem]
    obstacle.write_bytes(b"Another file")
    before = target.read_bytes()
    service.preview_undo(receipt.operation_id)
    with pytest.raises(FilenameRenameError) as refused:
        service.undo(receipt.operation_id)
    assert target.name in str(refused.value)
    assert target.read_bytes() == before
    assert obstacle.read_bytes() == b"Another file"
