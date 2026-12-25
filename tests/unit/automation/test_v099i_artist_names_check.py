"""0.9.9: the desktop's artist-name check in one answer, with true numbers for every spelling.

The page lets a person pick a spelling before anything is saved, so it has to say how many files
that pick would change. The numbers must be the ones the service gives once the pick is saved.
Synthetic files only.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0746_artist_names import _library, write_mp3

from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.domain.artist_names import artist_spelling_key, has_lookalikes

EVERY_CLASS = ["auto", "featured", "review"]


@pytest.fixture(autouse=True)
def _fresh() -> None:
    invalidate_artist_name_model_cache()


def _whole(service: Any, **more: Any) -> dict[str, dict[str, Any]]:
    result = service.audit_artist_names(limit=1, whole=True, refresh=True, **more)
    assert result["next_offset"] is None and result["total"] == len(result["items"])
    return {item["identity_id"]: item for item in result["items"]}


def test_the_whole_check_lists_every_artist_and_a_page_stays_as_it_was(tmp_path: Path) -> None:
    service, _library_folder, _plex = _library(tmp_path, plex_enabled=True)
    try:
        items = _whole(service)
        paged: list[dict[str, Any]] = []
        offset: int | None = 0
        while offset is not None:
            page = service.audit_artist_names(limit=2, offset=offset)
            paged.extend(page["items"])
            offset = page["next_offset"]
        assert [item["identity_id"] for item in paged] == list(items)
        # The operation's own answer gets no new field.
        assert not any("files_by_spelling" in item for item in paged)
        for item in items.values():
            in_use = item["files_by_spelling"].get(item["canonical"])
            if in_use is not None:
                assert in_use["to_change"] == item["files_to_change"]
    finally:
        service.close()


@pytest.mark.parametrize("policy", ["primary_only", "include_featured"])
def test_every_spelling_says_what_it_would_change_once_it_is_chosen(
    tmp_path: Path, policy: str
) -> None:
    service, _library_folder, _plex = _library(tmp_path)
    settings = service._settings().model_copy(update={"featured_artist_policy": policy})
    service._settings = lambda: settings
    try:
        before = _whole(service)
        checked: Counter[str] = Counter()
        for identity, item in before.items():
            names = [entry["value"] for entry in item["spellings"]]
            typed = item["name"].upper() + "!"  # a spelling that no file has yet
            for name in [*names, typed]:
                if artist_spelling_key(name) != item["key"] or has_lookalikes(name):
                    continue
                promised = item["files_by_spelling"].get(name) or item["files_by_spelling"][""]
                service.set_artist_name_override(name, identity_id=identity)
                chosen = _whole(service).get(identity)
                service.remove_artist_name_override(identity)
                assert (chosen["files_to_change"] if chosen else 0) == promised["to_change"], name
                checked["typed" if name == typed else "known"] += 1
        assert checked["known"] >= 5 and checked["typed"] >= 3, checked
    finally:
        service.close()


def test_a_spelling_counts_files_not_tags(tmp_path: Path) -> None:
    """A file with the name as artist and as album artist is one file."""

    service, _library_folder, _plex = _library(tmp_path)
    try:
        item = next(item for item in _whole(service).values() if item["name"] == "AC/DC")
        stand_in = "AC\u2044DC"
        tags = next(entry for entry in item["spellings"] if entry["value"] == stand_in)
        assert tags["files"] == 4 and item["files_by_spelling"][stand_in]["files"] == 2
    finally:
        service.close()


def _add(service: Any, library: Path, *names: str) -> None:
    for index, name in enumerate(names):
        path = library / "Added" / f"{index}.mp3"
        write_mp3(path, title=f"Song {index}", artist=name, album_artist=name, album="Synthetic")
    service.scan(roots=[library])
    invalidate_artist_name_model_cache()


def _aliases(service: Any, artist_id: str, *names: str) -> None:
    with service.session_factory.begin() as session:
        IdentificationWorkRepository(session).store_artist_alias_names(
            provider="musicbrainz",
            artist_id=artist_id * 8 + "-0000-4000-8000-" + artist_id * 12,
            names=list(names),
            retrieved_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
    invalidate_artist_name_model_cache()


def _planned(service: Any, *identities: str) -> list[tuple[str, str, str]]:
    preview = service.preview_artist_name_unify(
        identity_ids=list(identities), classes=EVERY_CLASS, synchronize_plex=False
    )
    return sorted(
        {
            (change["from"], change["to"], change["identity_id"])
            for item in preview["files"]
            for change in item["changes"]
        }
    )


@pytest.mark.parametrize("relation", ["alias", "accent"])
def test_an_artist_is_planned_when_another_one_lists_it_as_an_alias(
    tmp_path: Path, relation: str
) -> None:
    """Asked for with aliases and typos, an artist's own spellings were planned for the other
    artist, which nobody had named, and then dropped: a chosen artist was not written."""

    service, library, _plex = _library(tmp_path)
    try:
        if relation == "alias":
            _add(service, library, "Hotel Birds", "Hotel Birds", "hotel birds")
            _aliases(service, "e", "Eagles", "Hotel Birds")
            own, loud, other = "Hotel Birds", "hotel birds", "Eagles"
        else:
            own, loud, other = "Zoe Marl", "ZOE MARL", "Zo\u00e9 Marl"
            _add(service, library, *([own] * 3), *([loud] * 2), *([other] * 6))
        key, other_key = (f"k:{artist_spelling_key(name)}" for name in (own, other))
        assert (loud, own, key) in _planned(service, key)
        # Both named: the alias joins the other artist, as it does when only that one is named.
        if relation == "accent":
            both = _planned(service, key, other_key)
            assert both == [(loud, other, other_key), (own, other, other_key)]
    finally:
        service.close()


def test_a_name_that_two_artists_list_goes_to_the_one_that_is_named(tmp_path: Path) -> None:
    service, library, _plex = _library(tmp_path)
    try:
        accented = "Zo\u00e9 Marl"
        _add(service, library, "Zoe Marl", accented, accented, "Marla Zee", "Marla Zee")
        _aliases(service, "b", "Marla Zee", "Zoe Marl")
        for name in (accented, "Marla Zee"):
            key = f"k:{artist_spelling_key(name)}"
            assert _planned(service, key) == [("Zoe Marl", name, key)]
    finally:
        service.close()


def test_your_own_choice_comes_before_the_preferred_spellings(tmp_path: Path) -> None:
    """A choice that the setting overruled was asked for, saved and never written."""

    service, _folder, _plex = _library(tmp_path)
    settings = service._settings().model_copy(
        update={"artist_name_preferred_spellings": "Eagles = The Eagles"}
    )
    service._settings = lambda: settings
    try:
        assert _whole(service)["k:eagles"]["canonical"] == "The Eagles"
        service.set_artist_name_override("Eagles", identity_id="k:eagles")
        item = _whole(service)["k:eagles"]
        assert (item["canonical"], item["canonical_source"]) == ("Eagles", "user_override")
        assert _planned(service, "k:eagles") == [("The Eagles", "Eagles", "k:eagles")]
        service.remove_artist_name_override("k:eagles")
        assert _whole(service)["k:eagles"]["canonical"] == "The Eagles"
    finally:
        service.close()
