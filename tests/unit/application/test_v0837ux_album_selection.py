"""0.8.37 (part UX): the Albums view's typed text narrows, and its orders are kept ahead.

Each typed text walked every album three times on the GUI thread (the albums shown, the filters'
counts, the one-track count) and the first use of a sort ordered them all there: 111-146 ms per
change at 300,000 tracks. Now ``AlbumSelection.prepare`` (off the GUI thread) keeps every order
and search text, and a text that holds a text already answered looks only at that answer's
albums. The answers are the same as walking everything.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.albums_fixtures import seed_tracks

from beatneat.application.album_index import (
    SORTS,
    AlbumRules,
    AlbumSelection,
    read_album_facts,
    read_album_index,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _walked(selection: AlbumSelection, needle: str, album_filter: str, sort: str, desc: bool):  # type: ignore[no-untyped-def]
    """What the selection answered before 0.8.37: every album walked in the order."""

    return [
        entry.key
        for entry in selection.order(sort, desc)
        if needle in selection.search_text(entry)
        and (album_filter == "all" or getattr(selection.states[entry.key], album_filter, False))
    ]


def test_typing_narrows_to_the_same_answers(
    session_factory: SessionFactory, tmp_path: Path
) -> None:
    seed_tracks(session_factory, tmp_path)
    index = read_album_index(session_factory)
    selection = AlbumSelection(index, read_album_facts(session_factory, index), AlbumRules())
    selection.prepare()
    assert set(selection._positions) == {(sort, desc) for sort in SORTS for desc in (False, True)}
    texts = {selection.search_text(entry) for entry in index.albums}
    letters = sorted({char for text in texts for char in text if char.isalpha()})[:3]
    typed = [letters[0], letters[0] + letters[1] if len(letters) > 1 else letters[0], ""]
    for sort in SORTS:
        for desc in (False, True):
            for needle in typed:
                for album_filter in ("all", "no_cover"):
                    shown = [
                        entry.key
                        for entry in selection.select(
                            album_filter=album_filter,
                            sort=sort,
                            descending=desc,
                            text_filter=needle,
                        )
                    ]
                    assert shown == _walked(selection, needle, album_filter, sort, desc)
    # Counts and the one-track count from the narrowed albums match a full walk.
    for needle in typed:
        matching = [entry for entry in index.albums if needle in selection.search_text(entry)]
        counts = selection.counts(text_filter=needle)
        assert counts["all"] == len(matching)
        assert counts["no_cover"] == sum(
            1 for entry in matching if selection.states[entry.key].no_cover
        )
        assert selection.one_track_count(text_filter=needle) == sum(
            1 for entry in matching if entry.tracks == 1
        )


def test_a_longer_text_looks_only_at_the_shorter_texts_albums(
    session_factory: SessionFactory, tmp_path: Path
) -> None:
    seed_tracks(session_factory, tmp_path)
    index = read_album_index(session_factory)
    selection = AlbumSelection(index, read_album_facts(session_factory, index), AlbumRules())
    first = index.albums[0]
    word = selection.search_text(first).split()[0]
    wide = selection.matching(word[:1])
    looked: list[str] = []
    real = AlbumSelection._search_for

    def counted(self: AlbumSelection, key: str, title: str, owner: str) -> str:
        looked.append(key)
        return real(self, key, title, owner)

    AlbumSelection._search_for = counted  # type: ignore[method-assign]
    try:
        narrow = selection.matching(word)
    finally:
        AlbumSelection._search_for = real  # type: ignore[method-assign]
    assert len(looked) == len(wide)
    assert first in narrow
    assert {entry.key for entry in narrow} <= {entry.key for entry in wide}
