"""Verification probes (0.8.65, Review comparisons, after the fixes): file-name evidence.

Invented names only; no I/O.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from beatneat.application.proposal_quality import assess_filename_proposal


@pytest.mark.parametrize("current_title", [None, "", "Track 02", "02"])
def test_a_numbered_title_track_in_its_album_folder_still_disagrees_with_another_song(
    current_title: str | None,
) -> None:
    """ "NN - Artist - Title" inside the album's folder is how most album rips name a song, the
    title track included ("02 - The Glass Harbor - Small Hours.mp3" in "Small Hours"). With no
    usable title tag, a track number and the folder do not say the name is the album: when in
    doubt the file name disagrees."""

    assessment = assess_filename_proposal(
        Path("Music/The Glass Harbor/Small Hours/02 - The Glass Harbor - Small Hours.mp3"),
        title="Wind on Glass",
        artist="The Glass Harbor",
        album="Small Hours",
        current_title=current_title,
        current_artist="The Glass Harbor",
        current_album="Small Hours",
    )
    assert not assessment.agrees
