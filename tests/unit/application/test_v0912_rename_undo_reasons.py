"""A Rename's Undo that did not happen names every song that stopped it, and says why (0.9.12)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.test_filename_rename import _seed_track

from beatneat.application import filename_rename
from beatneat.application.filename_rename import (
    FilenameRenameError,
    FilenameRenameReceipt,
    FilenameRenameService,
)
from beatneat.db.engine import create_database, create_session_factory


def _renamed(tmp_path: Path, songs: int) -> tuple[FilenameRenameService, FilenameRenameReceipt]:
    root = tmp_path / "library"
    root.mkdir()
    sessions = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    sources = tuple(
        _seed_track(sessions, root, name=f"incoming/old {n}.mp3", title=f"Song {n}")
        for n in range(1, songs + 1)
    )
    service = FilenameRenameService(sessions)
    plan = service.preview(
        sources,
        naming_template="{title} - {artist}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    ).plan
    return service, service.execute(plan, confirmation_id=plan.plan_id)


def test_a_refused_undo_names_every_song_that_stops_it(tmp_path: Path) -> None:
    service, receipt = _renamed(tmp_path, 6)
    members = receipt.plan.members
    for member in members[:5]:
        member.source.path.write_bytes(b"Another file")
    with pytest.raises(FilenameRenameError) as refused:
        service.undo(receipt.operation_id)
    said = str(refused.value)
    assert said.startswith("Undo refused. The original name is in use for ")
    for member in members[:4]:
        assert member.target_path.name in said
    assert "4 more files" in said and "…" in said
    assert members[5].target_path.name not in said
    assert all(member.target_path.is_file() for member in members)


def test_one_more_song_is_one_file(tmp_path: Path) -> None:
    service, receipt = _renamed(tmp_path, 3)
    first, second, _third = receipt.plan.members
    first.source.path.write_bytes(b"Another file")
    second.target_path.write_bytes(b"Changed since")
    with pytest.raises(FilenameRenameError) as refused:
        service.undo(receipt.operation_id)
    said = str(refused.value)
    assert first.target_path.name in said
    assert f'Undo would also stop at 1 more file: "{second.target_path.name}".' in said


@pytest.mark.parametrize(
    ("error", "why"),
    [
        (PermissionError(13, "Permission denied"), "Another program uses the file"),
        (OSError(28, "No space left on device"), "The drive is full."),
        (FileNotFoundError(2, "No such file or directory"), "is not there any more."),
    ],
)
def test_an_undo_that_stops_in_the_middle_names_the_song_and_the_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: OSError, why: str
) -> None:
    service, receipt = _renamed(tmp_path, 3)
    stopped = receipt.plan.members[1].target_path
    whole = filename_rename._open_stable_source_handle
    failed: list[Path] = []

    def opened(source: Path) -> Any:
        if source == stopped and not failed:
            failed.append(source)
            raise type(error)(error.errno, error.strerror, str(stopped))
        return whole(source)

    monkeypatch.setattr(filename_rename, "_open_stable_source_handle", opened)
    with pytest.raises(FilenameRenameError) as raised:
        service.undo(receipt.operation_id)
    said = str(raised.value)
    assert failed
    assert said.startswith("Nothing was undone. ") and stopped.name in said and why in said
    assert "Errno" not in said and "safely" not in said and "ransaction" not in said
    # All or nothing: the journal has one Undo for the whole album, so no song is half back.
    assert all(member.target_path.is_file() for member in receipt.plan.members)
    assert not any(member.source.path.exists() for member in receipt.plan.members)
    # And the same Undo works when the cause is gone.
    service.undo(receipt.operation_id)
    assert all(member.source.path.is_file() for member in receipt.plan.members)


def test_a_second_undo_says_that_the_names_are_back(tmp_path: Path) -> None:
    service, receipt = _renamed(tmp_path, 1)
    service.undo(receipt.operation_id)
    with pytest.raises(FilenameRenameError) as refused:
        service.undo(receipt.operation_id)
    assert str(refused.value) == "Undo refused. This Rename has already been undone."


def test_an_unknown_rename_says_what_to_do(tmp_path: Path) -> None:
    service, _receipt = _renamed(tmp_path, 1)
    with pytest.raises(FilenameRenameError) as refused:
        service.undo("0" * 32)
    assert str(refused.value) == (
        "Undo refused. This Rename did not finish, so it has no Undo. Refresh Activity to see "
        "where its files are."
    )
