"""A majority alone cannot establish which release a song belongs to."""

from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TDRC, TXXX
from tests.unit.application.test_why_split import _RELEASES, library
from tests.unit.application.test_why_split import factory as factory

from beatneat.application.why_split import explain
from beatneat.db.engine import SessionFactory


@pytest.mark.parametrize(
    ("main", "other"),
    [
        ({"album": "Glass Park (Disc 1)"}, {"album": "Glass Park (Disc 2)"}),
        ({"album": "Glass Park (2010 Remaster)"}, {"album": "Glass Park (2020 Remaster)"}),
        ({}, {"owner": "Quiet Hills", "artist": "Quiet Hills"}),
        ({}, {"owner": "Cloud Loom; Quiet Hills"}),
        ({}, {"owner": "Other", "number": 1}),
        ({}, {"album": "Glass-Park", "owner": "Quiet Hills", "artist": "Quiet Hills"}),
    ],
)
def test_do_not_replace_a_disc_edition_or_distinct_credit(
    factory: SessionFactory, tmp_path: Path, main: dict[str, Any], other: dict[str, Any]
) -> None:
    library(factory, tmp_path, [main, main, main, other])
    result = explain(factory, "Glass Park")
    assert len(result["songs"]) == 4 and result["splits"]
    assert result["suggestion"] is None


@pytest.mark.parametrize("field", ["year", "album", "release", "version", "artist_id"])
def test_other_release_evidence_blocks_the_draft(
    factory: SessionFactory, tmp_path: Path, field: str
) -> None:
    songs = [{}, {}, {}, {"owner": "Other"}]
    if field == "album":
        songs[-1] = {"album": "Glass-Park"}
    files = library(factory, tmp_path, songs)
    for i, path in enumerate(files):
        tags = ID3(path)
        if field == "year":
            tags.add(TDRC(encoding=3, text=["2010" if i < 3 else "2020"]))
        elif field == "album" and i == 3:
            tags.add(TALB(encoding=3, text=["Glass-Park", "Second Album"]))
        elif field == "release":
            ids = _RELEASES[:1] if i < 3 else _RELEASES
            tags.add(TXXX(encoding=3, desc="MusicBrainz Album Id", text=ids))
        elif field == "artist_id":
            artist = _RELEASES[int(i == 3)]
            tags.add(TXXX(encoding=3, desc="MusicBrainz Album Artist Id", text=[artist]))
        elif field == "version":
            versions = ["Live"] if i < 3 else ["Live", "Studio"]
            tags.add(TXXX(encoding=3, desc="ALBUMVERSION", text=versions))
        tags.save(path)
    result = explain(factory, "Glass Park")
    assert result["splits"]
    assert result["suggestion"] is None


def test_no_draft_when_a_file_changed_albums(factory: SessionFactory, tmp_path: Path) -> None:
    library(factory, tmp_path, [{}, {}, {"owner": "Other"}, {"album": "New"}], album="Glass Park")
    result = explain(factory, "Glass Park")
    assert result["changed"]
    assert result["suggestion"] is None


@pytest.mark.parametrize(
    "other",
    [
        {"album": "Glass Park (Disc 2)"},
        {"folder": "Another", "owner": "Quiet Hills", "artist": "Quiet Hills"},
        {"release": _RELEASES[1]},
    ],
)
def test_no_join_instructions_for_distinct_albums_or_discs(
    factory: SessionFactory, tmp_path: Path, other: dict[str, Any]
) -> None:
    main = {"release": _RELEASES[0]} if "release" in other else {}
    library(factory, tmp_path, [main, main, other])
    blocks = explain(factory, "Glass Park")["splits"]
    assert blocks and all(not block["cures"] for block in blocks)
