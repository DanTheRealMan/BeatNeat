"""0.9.10: your own pick can be the other name of an artist in the preferred spellings.

The preferred spellings make "Neon Atlas" and "Atlas of Neon" one artist. A person can pick either
name in Artist names: the pick wins, the row says which spelling is the preferred one, and taking
the pick back returns to it. Invented names and synthetic files only.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3
from tests.unit.automation.test_v0746_artist_names import FakeArtistPlex, _library, write_mp3

from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache
from beatneat.ui.artist_names_tool import ArtistNamesTool, artist_of, as_shown

OTHER = "Neon Atlas"
LISTED = "Atlas of Neon"
PAIR = f"{OTHER} = {LISTED}"
PAIR_ID, OTHER_ID = "k:atlasofneon", "k:neonatlas"


@pytest.fixture(autouse=True)
def _fresh() -> None:
    invalidate_artist_name_model_cache()


def _open(tmp_path: Path, listed: str = PAIR, **more: Any) -> tuple[Any, Path, FakeArtistPlex]:
    service, library, plex = _library(tmp_path, **more)
    for number, name in enumerate((OTHER, OTHER, LISTED), 1):
        write_mp3(
            library / "Atlas" / f"{name} - Song {number}.mp3",
            title=f"Song {number}",
            artist=name,
            album_artist=name,
            album="First Album",
        )
    service.scan(roots=[library])
    settings = service._settings().model_copy(update={"artist_name_preferred_spellings": listed})
    service._settings = lambda: settings
    return service, library, plex


@pytest.fixture
def opened(tmp_path: Path) -> Iterator[tuple[Any, Path]]:
    service, library, _plex = _open(tmp_path)
    yield service, library
    service.close()


def _asked(service: Any, identity: str) -> dict[str, Any]:
    items = service.audit_artist_names(identity_ids=[identity])["items"]
    assert len(items) == 1
    return items[0]


def _state(item: dict[str, Any]) -> tuple[Any, ...]:
    return (item["identity_id"], item["canonical"], item["preferred_spelling"], item["own_pick"])


def test_the_other_name_is_written_until_the_pick_is_taken_back(opened: tuple[Any, Path]) -> None:
    service, library = opened
    assert _state(_asked(service, PAIR_ID)) == (PAIR_ID, LISTED, LISTED, False)

    saved = service.set_artist_name_override(OTHER, identity_id=PAIR_ID)
    assert saved["identity_id"] == OTHER_ID
    # The artist is found by either identity, and stays one artist.
    for identity in (PAIR_ID, OTHER_ID):
        assert _state(_asked(service, identity)) == (OTHER_ID, OTHER, LISTED, True)
    assert _asked(service, PAIR_ID)["one_artist"] == [PAIR_ID, OTHER_ID]

    request = {"identity_ids": [PAIR_ID]}
    plan = service.preview_artist_name_unify(**request)
    assert plan["file_count"] == 1
    service.execute_artist_name_unify(confirmation_id=plan["confirmation_id"], **request)
    names = {str(ID3(path)["TPE1"]) for path in (library / "Atlas").glob("*.mp3")}
    assert names == {OTHER}

    removed = service.remove_artist_name_override(PAIR_ID)
    assert removed["removed"]["canonical"] == OTHER
    assert _state(_asked(service, OTHER_ID)) == (PAIR_ID, LISTED, LISTED, False)


def test_a_new_pick_takes_the_place_of_the_artists_earlier_one(tmp_path: Path) -> None:
    third = "Neon Atlas Trio"
    service, _library_folder, _plex = _open(tmp_path, f"{PAIR}\n{third} = {LISTED}")
    try:
        service.set_artist_name_override(third, identity_id=PAIR_ID)
        saved = service.set_artist_name_override(OTHER, identity_id=PAIR_ID)
        picks = {item["canonical"] for item in service.artist_name_overrides()["items"]}
        assert OTHER in picks and third not in picks
        assert _asked(service, "k:neonatlastrio")["canonical"] == OTHER
        event = service.artist_name_journal(kinds=["override"])["items"][0]
        assert event["operation_id"] == saved["operation_id"]
    finally:
        service.close()


@pytest.mark.parametrize("name", ["Quiet Fox", "Eagles"])
def test_another_artists_name_is_still_refused(opened: tuple[Any, Path], name: str) -> None:
    service, _library_folder = opened
    before = service.artist_name_overrides()["items"]
    with pytest.raises(ValueError, match="another name of the same artist"):
        service.set_artist_name_override(name, identity_id=PAIR_ID)
    assert service.artist_name_overrides()["items"] == before


@pytest.mark.parametrize("plex_enabled", [False, True])
@pytest.mark.parametrize("name", [OTHER, LISTED, "NEON Atlas"])
def test_the_page_plans_what_its_row_says(tmp_path: Path, name: str, plex_enabled: bool) -> None:
    service, _library_folder, plex = _open(tmp_path, plex_enabled=plex_enabled)
    plex.artist("7001", LISTED)
    plex.artist("7002", OTHER)
    tool = ArtistNamesTool()
    ticked = {"plex": True}  # merging in Plex starts unticked

    def rows() -> dict[str, Any]:
        invalidate_artist_name_model_cache()
        found = tool.audit(service, lambda *_args: None, lambda: False, query=ticked)
        return {row.key: row for row in found.rows}

    try:
        row = rows()[PAIR_ID]
        assert row.cells[2].startswith("Preferred spelling")
        assert tool.why(row).text == "This is the preferred spelling from your settings."
        row = tool.pick(row, name)
        artist = artist_of(row)
        assert artist is not None and artist.used == name
        says = f"Your choice. The preferred spelling is “{LISTED}”."
        assert row.cells[2].startswith(says) == (name != LISTED)
        if name != LISTED:
            assert tool.why(row).text == says
        planned = tool.preview(service, [row], ticked)
        assert planned.spec is not None and planned.context["left_out"] == ()
        plan = tool._as_shown(service.preview_artist_name_unify(**tool._request([row], ticked)))
        assert as_shown(artist, plan)
        assert artist.merges == plex_enabled
        # Plex has no artist of the third spelling yet; that merge waits for the next plan.
        merges = plex_enabled and name != "NEON Atlas"
        assert bool(plan["plex_artist_merges_planned"]) == merges
        assert len(plan["files"]) == artist.to_change()
        # The next check names the artist by the picked name, and says the same.
        row = rows()[f"k:{'atlasofneon' if name == LISTED else 'neonatlas'}"]
        artist = artist_of(row)
        assert artist is not None and (artist.used, artist.picked) == (name, "")
        if name != LISTED:
            assert row.cells[2].startswith(says) and tool.why(row).text == says
            change = tool.run_action(service, "remove_choice", [row], {})
            assert change.spec is not None and row.key in rows()
            assert tool.apply_action(service, "remove_choice", change, lambda *_: None).count == 1
            assert rows()[PAIR_ID].cells[0] == LISTED
    finally:
        service.close()
