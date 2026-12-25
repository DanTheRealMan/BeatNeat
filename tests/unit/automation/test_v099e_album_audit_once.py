"""0.9.9: the pages of one duplicate-album audit group the album catalog once.

Every page used to group the whole library, decide every group and compare every artist again:
0.6 to 1.2 s for 32,000 albums, however short the page. The pages answer as before.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0744_plex_album_duplicates import _library

from beatneat.automation import plex_album_duplicate_operations as operations


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    operations.invalidate_album_catalog_cache()
    monkeypatch.setattr(
        operations.PlexAlbumDuplicateOperations, "verify_delays_seconds", (0.0, 0.0)
    )


@pytest.fixture
def work(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The names of the library-wide steps, in the order they ran."""

    done: list[str] = []
    for name in ("group_catalog", "same_identity_artist_albums"):
        real = getattr(operations, name)

        def counted(*args: Any, _name: str = name, _real: Any = real, **kwargs: Any) -> Any:
            done.append(_name)
            return _real(*args, **kwargs)

        monkeypatch.setattr(operations, name, counted)
    return done


_ONCE = ["group_catalog", "same_identity_artist_albums"]


def _answer(document: dict[str, Any]) -> dict[str, Any]:
    """A page without its timings."""

    return {name: value for name, value in document.items() if name != "performance"}


def test_the_pages_of_one_audit_group_the_library_once(tmp_path: Path, work: list[str]) -> None:
    service, _plex, _music = _library(tmp_path)
    pages = [service.audit_plex_album_duplicates(limit=1, offset=0, refresh=True)]
    while (offset := pages[-1]["next_offset"]) is not None:
        pages.append(service.audit_plex_album_duplicates(limit=1, offset=offset))
    assert len(pages) == 4 and work == _ONCE

    # Another status lists other groups of the same catalog.
    merged = service.audit_plex_album_duplicates(status="consolidate")
    assert 0 < merged["total"] < 4 and work == _ONCE

    # Each page says what it says when everything is grouped for it alone.
    for offset, page in enumerate(pages):
        operations.invalidate_album_catalog_cache()
        alone = service.audit_plex_album_duplicates(limit=1, offset=offset)
        assert _answer(alone) == _answer(page)


def test_a_refresh_other_artists_and_a_merge_group_again(tmp_path: Path, work: list[str]) -> None:
    service, plex, _music = _library(tmp_path)
    everything = service.audit_plex_album_duplicates()
    assert everything["total"] == 4

    queen = service.audit_plex_album_duplicates(artists=["Queen"])
    assert [item["title"] for item in queen["items"]] == ["Greatest Hits"]
    by_key = service.audit_plex_album_duplicates(artist_rating_keys=["300"])
    assert [item["artist"]["title"] for item in by_key["items"]] == ["DJ Skribble"]
    assert work == _ONCE * 3

    plex.album("222", "100", "The Beatles", "Help!", year=1965)
    assert service.audit_plex_album_duplicates()["total"] == 4  # the catalog Plex sent before
    assert service.audit_plex_album_duplicates(refresh=True)["total"] == 5

    chosen = [by_key["items"][0]["group_id"]]
    preview = service.preview_plex_album_consolidation(chosen)
    service.execute_plex_album_consolidation(chosen, confirmation_id=preview["confirmation_id"])
    after = service.audit_plex_album_duplicates()
    assert after["total"] == 4 and chosen[0] not in {item["group_id"] for item in after["items"]}


def test_a_changed_answer_does_not_reach_the_next_page(tmp_path: Path) -> None:
    service, plex, _music = _library(tmp_path)
    plex.album("501", "101", "Beatles", "Revolver", year=1966)
    first = service.audit_plex_album_duplicates()
    told = _answer(service.audit_plex_album_duplicates())
    others = [item["same_identity_artists"] for item in first["items"]]
    assert [{"rating_key": "101", "title": "Beatles"}] in others
    first["catalog"]["status_counts"].clear()
    first["same_identity_artists"]["examples"].clear()
    for found in others:
        for artist in found:
            artist["title"] = "Changed"
    assert _answer(service.audit_plex_album_duplicates()) == told
