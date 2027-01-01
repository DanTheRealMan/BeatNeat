"""Recoverable cleanup of an interrupted Back up first copy in a synthetic profile."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.unit.application.test_v0867_data_move import DB, Interrupted
from tests.unit.application.test_v0867_data_move import pair as pair

from beatneat import platform_paths
from beatneat.application import data_move as move
from beatneat.application import data_move_backup as backup
from beatneat.application import data_move_start as start
from beatneat.file_locations import DataFolderStartupError


@pytest.fixture
def interrupted(pair, tmp_path, monkeypatch):
    old, new = pair
    dest = tmp_path / "my copies"
    dest.mkdir()

    def cut_off(_service, target, **_kwargs):
        temporary = target.with_name(f".{DB}.{'a' * 32}.tmp")
        temporary.write_bytes(b"incomplete database")
        raise Interrupted

    monkeypatch.setattr(backup.DatabaseMaintenanceService, "create_backup", cut_off)
    with pytest.raises(Interrupted):
        move.execute(move.preview(old, new), backup_parent=dest)
    (stage,) = dest.glob(".beatneat-incomplete-*")
    assert (old / DB).is_file() and not new.exists() and not move.preview(old, new).last_backup
    return old, new, stage


def test_cancelled_or_killed_copy_can_be_reviewed_after_a_later_move(interrupted, monkeypatch):
    from beatneat.application import incomplete_move_backup as copies

    old, new, stage = interrupted
    unrelated = stage.with_name(".beatneat-incomplete-" + "d" * 32)
    unrelated.mkdir()
    (unrelated / "personal").write_bytes(b"mine")
    move.execute(move.preview(old, new))
    (copy,) = copies.review(new)
    assert copy.path == stage and copy.size == sum(
        p.stat().st_size for p in stage.rglob("*") if p.is_file()
    )
    assert copy.size >= len(b"incomplete database")
    recycled = []
    trash = stage.parent / "synthetic trash"

    def recycle(path):
        recycled.append(Path(path).rename(trash))

    monkeypatch.setattr(copies, "send2trash", recycle)
    copies.recycle(copy)
    assert recycled == [trash] and not stage.exists() and not copies.review(new)
    with pytest.raises(DataFolderStartupError):
        copies.recycle(copy)
    assert (new / DB).is_file() and (unrelated / "personal").read_bytes() == b"mine"


@pytest.mark.parametrize(
    "change", ["contents", "folder", "link", "added", "added folder", "receipt", "failed"]
)
def test_only_the_reviewed_copy_can_go_to_the_recycle_bin(interrupted, monkeypatch, change):
    import os

    from beatneat.application import incomplete_move_backup as copies

    old, _new, stage = interrupted
    (copy,) = copies.review(old)
    part = next(stage.glob("*.tmp"))
    sent = []

    def refuse(path):
        sent.append(path)
        raise OSError("Recycle Bin unavailable")

    monkeypatch.setattr(copies, "send2trash", refuse)
    if change == "contents":
        before = part.stat()
        part.write_bytes(b"x" * before.st_size)
        os.utime(part, ns=(before.st_atime_ns, before.st_mtime_ns))
    elif change == "folder":
        stage.rename(stage.with_name("saved"))
        stage.mkdir()
        part.write_bytes(b"incomplete database")
    elif change == "link":
        os.link(part, stage.parent / "another name")
    elif change == "added":
        (stage / "personal.mp3").write_bytes(b"mine")
    elif change == "added folder":
        (stage / "unrelated").mkdir()
    elif change == "receipt":
        copy.receipt.write_text("{}")
    with pytest.raises(DataFolderStartupError):
        copies.recycle(copy)
    assert bool(sent) == (change == "failed")
    assert part.exists() and copy.receipt.exists() and (old / DB).is_file()
    if change in {"folder", "link", "added", "added folder", "receipt"}:
        assert not copies.review(old)
    if change == "failed":
        assert copies.review(old)


def test_the_backup_controls_offer_only_a_review_then_an_explicit_recycle(
    interrupted, qtbot, monkeypatch
):
    from beatneat.application import incomplete_move_backup as copies
    from beatneat.ui import data_move as ui
    from beatneat.ui.install_offers import InstallOffers

    old, new, stage = interrupted
    monkeypatch.setattr(ui, "starters", lambda: ())
    start.request(old, new)
    dialog = ui.MoveDialog(start.pending(old, new))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog.action.isEnabled, timeout=15000)
    assert "None made in this window" in dialog.details.toPlainText()
    assert dialog.incomplete.isVisible() and dialog.incomplete.accessibleName()
    dialog.reject()

    platform_paths.admit_platform_paths(
        platform_paths.platform_data_families()[0], retained_root=False
    )
    window = SimpleNamespace(_safe_mode=False, database_writer_state="ready")
    button = InstallOffers(window, old).incomplete_button()
    assert button and button.accessibleName()
    qtbot.addWidget(button)
    from beatneat.ui.incomplete_move_backup import IncompleteBackupDialog

    review = IncompleteBackupDialog(old)
    qtbot.addWidget(review)
    review.show()
    qtbot.waitUntil(review.remove.isEnabled, timeout=15000)
    assert str(stage) in review.details.toPlainText()
    from beatneat.domain.byte_sizes import size_text

    assert size_text(copies.review(old)[0].size) in review.details.toPlainText()
    assert review.keep.isDefault() and review.remove.accessibleName()
    review.reject()
    assert stage.is_dir()
    review = IncompleteBackupDialog(old)
    qtbot.addWidget(review)
    review.show()
    qtbot.waitUntil(review.remove.isEnabled, timeout=15000)
    trash = stage.parent / "test bin"
    monkeypatch.setattr(copies, "send2trash", lambda path: Path(path).rename(trash))
    review.remove.click()
    qtbot.waitUntil(
        lambda: not review.remove.isEnabled() and review.keep.isEnabled(), timeout=15000
    )
    assert not stage.exists() and trash.exists() and (old / DB).is_file()


def test_move_result_tells_the_user_what_done_will_open(pair, qtbot, monkeypatch):
    from beatneat.ui import data_move as ui

    old, new = pair
    monkeypatch.setattr(ui, "starters", lambda: ())
    start.request(old, new)
    dialog = ui.MoveDialog(start.pending(old, new))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog.action.isEnabled, timeout=15000)
    dialog.action.click()
    qtbot.waitUntil(lambda: dialog.later.text() == "Done", timeout=15000)
    assert "Done opens BeatNeat" in dialog.status.text()
    assert "To move it again" in start.summary(new, old, back=True)


@pytest.mark.parametrize("when", ["before note", "after note"])
def test_substituting_the_stage_does_not_admit_it_for_copy_or_cleanup(
    pair, tmp_path, monkeypatch, when
):
    from beatneat.application import incomplete_move_backup as copies

    old, new = pair
    dest = tmp_path / "backups"
    dest.mkdir()
    ensure = backup.ensure_folder_location
    remember = copies.remember
    used = []

    def replace_stage(stage):
        stage.rename(dest / "displaced")
        stage.mkdir()
        (stage / "personal").write_bytes(b"unrelated")

    def checked(folder):
        ensure(folder)
        if folder.parent == dest and when == "before note":
            replace_stage(folder)

    def recorded(plan, stage, nonce):
        note = remember(plan, stage, nonce)
        if when == "after note":
            replace_stage(stage)
        return note

    def copy(*_args, **_kwargs):
        used.append(True)
        raise OSError("unexpected backup attempt")

    monkeypatch.setattr(backup, "ensure_folder_location", checked)
    monkeypatch.setattr(copies, "remember", recorded)
    monkeypatch.setattr(backup.DatabaseMaintenanceService, "create_backup", copy)
    with pytest.raises(DataFolderStartupError):
        move.execute(move.preview(old, new), backup_parent=dest)
    assert not used and not copies.review(old)
    (stage,) = dest.glob(".beatneat-incomplete-*")
    assert list(stage.iterdir()) == [stage / "personal"]
    assert (old / DB).is_file() and not new.exists()
