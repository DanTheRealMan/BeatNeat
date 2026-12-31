"""0.9.10: a typed name that no Plex artist has gets an answer from what BeatNeat already read."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0762_plex_artist_repair import (
    SUPPE,
    _fresh,  # noqa: F401
    _items,
    _library,
    write_mp3,
)

from beatneat.automation.service import AutomationService


def _titles(service: AutomationService, name: str) -> list[str]:
    return [item["title"] for item in service.audit_plex_artists(query=name)["items"]]


@pytest.mark.parametrize(
    "typed", ["Yarrow", " peter   YARROW ", "The Peter Yarrow", "Peter-Yarrow"]
)
def test_a_name_finds_its_artist_in_another_spelling(tmp_path: Path, typed: str) -> None:
    service, _plex, _root = _library(tmp_path)
    assert _titles(service, typed) == ["Peter Yarrow"]


def test_an_artist_is_found_by_what_its_tracks_say_too(tmp_path: Path) -> None:
    service, _plex, _root = _library(tmp_path)
    # Its item is called Dan O'Day; the tags of its track say Alan.
    assert _titles(service, "Alan ODay") == ["Dan O'Day"]


def _answers(service: AutomationService, *names: str) -> list[dict[str, Any]]:
    return service._plex_artists().names_not_found(names)


def test_near_names_come_from_plex_and_plex_is_read_once(tmp_path: Path) -> None:
    service, plex, _root = _library(tmp_path)
    service.audit_plex_artists(query="Pete Yarow")
    before = len(plex.requests)
    [answer] = _answers(service, "Pete Yarow")
    assert answer == {"name": "Pete Yarow", "near": ("Peter Yarrow",), "paths": [], "elsewhere": 0}
    assert len(plex.requests) == before


def test_the_tracks_of_your_library_that_plex_does_not_list(tmp_path: Path) -> None:
    service, _plex, root = _library(tmp_path)
    for title in ("One", "Two"):
        write_mp3(
            root / "New" / f"{title}.mp3",
            title=title,
            artist="Juniper Vale",
            album_artist="Juniper Vale",
            album="Tide",
        )
    write_mp3(
        root / "New" / "Guest.mp3",
        title="Guest",
        artist="Juniper Vale",
        album_artist="Low Harbor",
        album="Pier",
    )
    service.scan(roots=[root])
    [vale, nobody] = _answers(service, "juniper  vale", "Santana")
    assert [Path(path).name for path in vale["paths"]] == ["One.mp3", "Two.mp3"]
    assert vale["elsewhere"] == 1 and nobody["paths"] == [] and nobody["elsewhere"] == 0


def test_accents_do_not_hide_your_own_tracks(tmp_path: Path) -> None:
    service, _plex, _root = _library(tmp_path)
    [answer] = _answers(service, "Franz von Suppe")
    assert SUPPE != "Franz von Suppe" and len(answer["paths"]) == 1


def test_a_check_that_was_stopped_asks_no_more(tmp_path: Path) -> None:
    service, _plex, _root = _library(tmp_path)
    service.audit_plex_artists()
    found = service._plex_artists().names_not_found(["A", "B"], is_cancelled=lambda: True)
    assert found == []


def test_the_whole_library_is_listed_as_before(tmp_path: Path) -> None:
    service, _plex, _root = _library(tmp_path)
    assert set(_items(service.audit_plex_artists())) == {"185471", "310614", "500", "21"}


def _looked_up(service: AutomationService, typed: str, **query: Any) -> dict[str, Any]:
    listed = service.audit_artist_names(query=typed, **query)["items"]
    return service._artist_names().looked_up(
        typed, listed=frozenset(item["identity_id"] for item in listed)
    )


def test_artist_names_says_who_is_right_and_who_is_not_there(tmp_path: Path) -> None:
    service, _plex, root = _library(tmp_path)
    for title, artist in (("One", "Jüniper Vale"), ("Two", "Jüniper Vale"), ("Three", "Wren")):
        write_mp3(
            root / "New" / f"{title}.mp3",
            title=title,
            artist=artist,
            album_artist=artist,
            album=artist,
        )
    write_mp3(
        root / "New" / "Four.mp3", title="Four", artist="WREN", album_artist="WREN", album="Wren"
    )
    service.scan(roots=[root])
    right = _looked_up(service, "juniper vale")
    assert [(one["name"], one["files"]) for one in right["right"]] == [("Jüniper Vale", 2)]
    assert right["other"] == [] and right["near"] == ()
    gone = _looked_up(service, "Juniper Veil")
    assert gone == {"right": [], "other": [], "near": ("Jüniper Vale",)}
    # Wren has two spellings: listed by the check, and "other" when it looks for guests only.
    assert _looked_up(service, "Wren") == {"right": [], "other": [], "near": ()}
    [other] = _looked_up(service, "Wren", classes=["featured"])["other"]
    assert other["name"].casefold() == "wren"
