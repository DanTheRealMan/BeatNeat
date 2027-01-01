from pathlib import Path

import beatneat
from beatneat.ui.program_undo import repeats_question


def test_restoring_a_playlist_keeps_music_files():
    assert repeats_question("Example").unchanged


def test_counts_in_prose_are_words():
    root = Path(beatneat.__file__).parent
    for file in (
        "domain/duplicate_albums.py",
        "application/deep_research_service.py",
        "application/plex_check.py",
        "automation/full_auto_selection.py",
    ):
        assert not any(
            "(s)" in line
            for line in (root / file).read_text(encoding="utf8").splitlines()
            if not line.strip().startswith("#")
        )
