"""0.8.0 (unreleased): same-name acts in one Plex artist: the split a reviewer may choose.

0.7.99 reported the Australian-German band's "Holiday" under "The Other Ones" as
``distinct_act_same_name`` with a ``split_note``. Now the agent-match plan also offers a reviewer
the split (``file_ids.split_offer``, never the next step): the offshoot's MusicBrainz id is written
to the offshoot's files that carry no id (``fill_missing_ids`` through the file-ids rewrite:
metadata transaction, journal, verified backup, Undo); the band's files keep their own id, or none.
A fake Plex and fake MusicBrainz lookups only.
"""

from __future__ import annotations

from pathlib import Path

from tests.unit.automation.test_v0797b_plex_agent_mismatch import _no_waits
from tests.unit.automation.test_v0799_same_name_acts import (
    _CHOICE,
    AUSSIE,
    OFFSHOOT,
    _offshoot_file,
    _production,
    _write_mp3,
)

from beatneat.audio.release_identity import read_musicbrainz_identifiers

__all__ = ["_no_waits"]  # the autouse fixture of the 0.7.97 tests applies here too


def _with_a_band_file_without_id(tmp_path: Path, **settings: object):  # type: ignore[no-untyped-def]
    service, plex, library, lookups = _production(tmp_path, **settings)
    relative = "Assorted/The Other Ones - We Are What We Are.mp3"
    _write_mp3(
        library / relative,
        title="We Are What We Are",
        artist_id=None,
        album="We Are What We Are",
        genre="Pop",
        date="1987",
    )
    plex.track("805", "700", "/music/" + relative)
    service.scan(roots=[library])
    return service, plex, library, lookups


def test_the_split_is_offered_and_fills_only_the_majoritys_files(tmp_path: Path) -> None:
    service, _plex, library, _lookups = _with_a_band_file_without_id(tmp_path)
    sappho = _offshoot_file(library, "Sappho.mp3")
    corrina = _offshoot_file(library, "Corrina.mp3")
    holiday = library / "Assorted" / "The Other Ones - Holiday.mp3"
    band = library / "Assorted" / "The Other Ones - We Are What We Are.mp3"
    try:
        preview = service.invoke("plex.artists.agent_mismatch.preview", _CHOICE)
        (plan,) = preview["artists"]
        offer = plan["file_ids"]["split_offer"]
        split = service.invoke(offer["operation"], offer["arguments"])
        named = service.invoke(
            offer["operation"],
            {**offer["arguments"], "paths": [str(sappho), str(band), str(holiday)]},
        )
        written = service.invoke(
            "plex.artists.agent_mismatch.file_ids.execute",
            {**offer["arguments"], "confirmation_id": split["confirmation_id"]},
        )
        after = {path: read_musicbrainz_identifiers(path) for path in (sappho, corrina, holiday)}
        band_after = read_musicbrainz_identifiers(band)
        undone = service.invoke(
            "plex.artists.agent_mismatch.file_ids.undo",
            {"operation_id": written["undo"]["operation_id"]},
        )
        restored = read_musicbrainz_identifiers(sappho)
    finally:
        service.close()

    file_ids = plan["file_ids"]
    # The 0.7.99 offer is unchanged: the wrong id of Banyan Tree is the next step.
    assert file_ids["next_step"]["arguments"]["paths"] == [
        str(_offshoot_file(library, "Banyan Tree.mp3"))
    ]
    assert offer["offered"] is True and offer["chosen_by"] == "reviewer"
    assert offer["operation"] == "plex.artists.agent_mismatch.file_ids.preview"
    assert offer["arguments"]["fill_missing_ids"] is True
    assert offer["arguments"]["to_musicbrainz_id"] == OFFSHOOT
    assert offer["arguments"]["from_musicbrainz_ids"] == [AUSSIE]
    assert sorted(offer["fits_majority"]) == sorted([str(sappho), str(corrina)])
    assert offer["fits_minority"] == [str(band)]  # the band's own song, no id: left alone
    # The majority: Banyan Tree (its wrong id is the next step) and the two files without one.
    assert offer["majority_count"] == 3 and offer["minority_count"] == 2
    assert "a reviewer can choose a distinguishing album artist" in offer["note"]
    assert split["fill_missing_ids"] is True and split["filled_count"] == 2
    assert split["file_count"] == 2 and "not guaranteed" in split["split_note"]
    changes = {change["field"]: change for change in split["files"][0]["changes"]}
    assert changes["album_artist_ids"] == {
        "field": "album_artist_ids",
        "from": [],
        "to": [OFFSHOOT],
    }
    assert changes["artist_ids"]["to"] == [OFFSHOOT]
    # Named anyway, the band's files are skipped by the rewrite's own check.
    assert named["file_count"] == 1
    reasons = {item["path"]: item["reason"] for item in named["skipped"]}
    assert reasons == {str(band): "distinct_act_same_name", str(holiday): "distinct_act_same_name"}
    assert written["status"] == "completed" and written["file_count"] == 2
    assert after[sappho] is not None and after[sappho].album_artist_ids == (OFFSHOOT,)
    assert after[sappho].artist_ids == (OFFSHOOT,)
    assert after[corrina] is not None and after[corrina].album_artist_ids == (OFFSHOOT,)
    assert after[holiday] is not None and after[holiday].album_artist_ids == (AUSSIE,)
    assert band_after is not None and band_after.album_artist_ids == ()
    assert "not guaranteed" in written["plex_note"]
    assert undone["operation"] == "plex.artists.agent_mismatch.file_ids.undo"
    assert restored is not None and restored.album_artist_ids == ()


def test_the_fill_is_bound_into_the_confirmation_and_the_offer_can_be_off(
    tmp_path: Path,
) -> None:
    service, _plex, library, _lookups = _production(tmp_path)
    sappho = _offshoot_file(library, "Sappho.mp3")
    arguments = {
        "paths": [str(sappho)],
        "from_musicbrainz_ids": [AUSSIE],
        "to_musicbrainz_id": OFFSHOOT,
    }
    try:
        plain = service.invoke("plex.artists.agent_mismatch.file_ids.preview", arguments)
        filled = service.invoke(
            "plex.artists.agent_mismatch.file_ids.preview", {**arguments, "fill_missing_ids": True}
        )
    finally:
        service.close()
    service, _plex, _library, _lookups = _production(
        tmp_path / "off", plex_agent_match_split_offer="off"
    )
    try:
        preview = service.invoke("plex.artists.agent_mismatch.preview", _CHOICE)
    finally:
        service.close()

    # Without the fill, a file carrying no id is not this rewrite's (0.7.99).
    assert plain["file_count"] == 0 and plain["skipped"][0]["reason"] == "not_carrying"
    assert plain["fill_missing_ids"] is False and plain["confirmation_id"] is None
    assert filled["file_count"] == 1 and filled["confirmation_id"]
    (plan,) = preview["artists"]
    assert "split_offer" not in plan["file_ids"]
    assert "split_note" in plan["file_ids"]  # the 0.7.99 advice stays


def test_no_majority_no_offer(tmp_path: Path) -> None:
    service, _plex, library, _lookups = _production(tmp_path)
    for name in ("Sappho.mp3", "Corrina.mp3"):
        _offshoot_file(library, name).unlink()
    service.scan(roots=[library])
    try:
        preview = service.invoke("plex.artists.agent_mismatch.preview", _CHOICE)
    finally:
        service.close()

    (plan,) = preview["artists"]
    offer = plan["file_ids"]["split_offer"]
    assert offer["offered"] is False and "operation" not in offer
    assert "No file without a MusicBrainz artist id" in offer["reason"]
