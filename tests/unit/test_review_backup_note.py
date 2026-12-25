"""Apply can show retained space or the loss of Undo before an optional tag write."""

from pathlib import PureWindowsPath
from types import SimpleNamespace

import pytest

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.review_items import apply_summary, tag_backup_warnings


def _item(*, removal=False):
    return SimpleNamespace(
        backup_bytes=4096,
        backup_path=PureWindowsPath("E:/backup/track/file.mp3"),
        managed_values=SimpleNamespace(cleared=("genre",) if removal else (), song_artists=None),
        companions=(),
        playlist_edits=(),
        takes_files_along=False,
        source=SimpleNamespace(path=PureWindowsPath("F:/tune.mp3")),
    )


def _summary(items, retained):
    return apply_summary(items, renames=0, moves=0, retain_backup=retained, show_backup_size=True)


@pytest.mark.parametrize("count", [1, 2])
def test_retention_note_counts_only_verified_originals(count):
    from beatneat.application.backup_policy import review_backup_note

    items = [_item() for _ in range(count)]
    kept = review_backup_note(items, retained=True)
    assert f"{4 * count}.0 KiB on E:" in kept
    assert kept in _summary(items, True)
    released = review_backup_note(items, retained=False)
    assert "cannot be undone" in released
    assert "Settings > Backups and recovery" in released
    assert released not in _summary(items, False)
    assert tag_backup_warnings(items, False, show_backup_size=True) == (released,)
    assert not tag_backup_warnings(items, True, show_backup_size=True)
    assert not tag_backup_warnings(items, False, show_backup_size=False)
    assert not tag_backup_warnings([_item(removal=True)], False, show_backup_size=True)
    mixed = review_backup_note([*items, _item(removal=True)], retained=False)
    assert "Bulk Undo is unavailable" in mixed
    assert "Undo is possible" not in mixed


@pytest.mark.parametrize("language", ["de", "es", "fr"])
def test_retention_message_has_drafts_in_each_language(language):
    items = [_item()]
    english = _summary(items, True)
    warning = tag_backup_warnings(items, False, show_backup_size=True)
    with using_catalog(load_catalog(language)):
        assert tag_backup_warnings(items, False, show_backup_size=True) != warning
        kept = _summary(items, True)
        assert kept != english and "KiB" in kept and "E:" in kept
