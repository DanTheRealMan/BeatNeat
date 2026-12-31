"""Only files open to a tag write contribute to the optional Full Auto backup estimate."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat.ui.messages_review import RUN_HISTORY_UNDO


@pytest.mark.parametrize("disc,sort", [(True, False), (False, True), (True, True), (False, False)])
def test_preview_binds_both_choices_and_never_loses_either_notice(tmp_path: Path, disc, sort):
    from beatneat.automation.full_auto_optional_tags import full_auto_tag_notes

    settings = SimpleNamespace(
        fill_missing_disc_titles=disc,
        fill_missing_sort_names=sort,
        backup_strategy="full_file",
        backup_directory=str(tmp_path),
    )
    preview = {"settings": {"other": True}, "sources": [{"path": "a", "size_bytes": 4096}]}
    notes = full_auto_tag_notes(settings, preview, [])
    expected = {"other": True}
    if disc:
        expected["fill_missing_disc_titles"] = True
        assert "disc title" in notes["disc_titles_note"]
    if sort:
        expected["fill_missing_sort_names"] = True
        assert "sort name" in notes["sort_names_note"]
    if disc or sort:
        expected["backup_strategy"] = "full_file"
        assert "4.0 KiB" in notes["backup_note"]
        assert sum("Undo" in note for note in notes.values()) == 1
        settings.backup_strategy = "database_history"
        history = full_auto_tag_notes(settings, preview, [])
        assert history["backup_note"] == RUN_HISTORY_UNDO.text
        expected["backup_strategy"] = "database_history"
    else:
        assert not notes
    assert preview["settings"] == expected


def test_full_auto_estimate_skips_refused_and_held_songs_but_counts_a_tag_only_write(tmp_path):
    from beatneat.automation.full_auto_optional_tags import full_auto_tag_notes

    settings = SimpleNamespace(
        fill_missing_disc_titles=True,
        fill_missing_sort_names=True,
        backup_strategy="full_file",
        backup_directory=str(tmp_path),
    )
    preview = {
        "settings": {},
        "sources": [{"path": s, "size_bytes": 1024 << i} for i, s in enumerate("abcde")],
        "media_server_review_holds": [{"path": "b"}],
        "playlist_review_holds": [{"path": "d"}],
        "cue_sheet_holds": [{"path": "e"}],  # Only the move is held.
    }
    notes = full_auto_tag_notes(settings, preview, [{"path": "a"}, {"path": "b"}])
    assert "20.0 KiB" in notes["backup_note"]  # c and e
