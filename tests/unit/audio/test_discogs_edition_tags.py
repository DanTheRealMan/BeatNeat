"""Explicit Discogs release tags supply a numeric lookup key only."""

from pathlib import Path

import pytest
from mutagen.id3 import ID3, TXXX

from beatneat.audio.release_identity import read_exact_edition_tag_keys


@pytest.mark.parametrize(
    ("values", "release_id"),
    [
        (["12345"], 12345),
        (["https://www.discogs.com/release/12345-Sample-Quartet"], 12345),
        (["12345", "https://api.discogs.com/releases/12345"], 12345),
        (["12345", "54321"], None),
        (["https://www.discogs.com/master/12345"], None),
        (["https://www.discogs.com.example.test/release/12345"], None),
        (["https://example.test@www.discogs.com/release/12345"], None),
        (["https://www.discogs.com/release/12345?redirect=elsewhere"], None),
        (["https://www.discogs.com/release/12345/../../master/12345"], None),
    ],
)
def test_explicit_tag_reads_one_unambiguous_discogs_release_id(
    tmp_path: Path, values: list[str], release_id: int | None
) -> None:
    path = tmp_path / "Track.mp3"
    tags = ID3()
    tags.add(TXXX(encoding=3, desc="DISCOGS_RELEASE_ID", text=values))
    tags.add(TXXX(encoding=3, desc="BARCODE", text=["012345678905"]))
    tags.save(path)
    before = path.read_bytes()

    keys = read_exact_edition_tag_keys(path)
    assert keys is not None
    assert keys.musicbrainz.barcode == ("012345678905",)
    assert keys.discogs_release_id == release_id
    assert path.read_bytes() == before
