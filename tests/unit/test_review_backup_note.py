"""Apply shows the space of kept originals, and promises Undo with either backup setting."""

from pathlib import PureWindowsPath
from types import SimpleNamespace

import pytest

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.messages_review import RUN_HISTORY_UNDO
from beatneat.ui.review_items import apply_summary
from beatneat.ui.review_messages import APPLY_HISTORY_UNDO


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
    assert released == "Undo is possible. BeatNeat keeps the old tags."
    assert APPLY_HISTORY_UNDO.text in _summary(items, False)
    removal = [*items, _item(removal=True)]
    mixed = review_backup_note(removal, retained=False)
    assert "about 4.0 KiB on E:" in mixed
    assert mixed.endswith("For the other songs BeatNeat keeps the old tags.")
    assert RUN_HISTORY_UNDO.text in _summary(removal, False)


@pytest.mark.parametrize("language", ["de", "es", "fr"])
def test_retention_message_has_drafts_in_each_language(language):
    items = [_item()]
    english = _summary(items, True)
    history = _summary(items, False)
    with using_catalog(load_catalog(language)):
        assert _summary(items, False) != history
        kept = _summary(items, True)
        assert kept != english and "KiB" in kept and "E:" in kept
