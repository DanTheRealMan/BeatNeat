"""0.7.98 part B: a reviewer's agent-match choice overrides a confirmed verdict.

Example: Plex matched "The Other Ones" to the Australian-German
band (MusicBrainz 221bdb79...); 2 of its 28 files carried that same wrong id, so the preview
refused ``match_confirmed`` and ignored the reviewer's ``guids`` choice of the right entry
(a4c13824..., "American rock band formed by former Grateful Dead members", 1998-2002), which was
among Plex's Fix Match candidates. Now the choice is planned with the override bound into the
confirmation, the candidates are weighed against the files' folders, tags and years, and the files
whose MusicBrainz artist id contradicts the chosen match are listed with a journaled, undoable
rewrite. A fake Plex and fake MusicBrainz profiles only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TCON, TDRC, TIT2, TPE1, TPE2, TXXX
from tests.unit.automation.test_v0797b_plex_agent_mismatch import (
    AUSSIE,
    GUID_AUSSIE,
    GUID_OFFSHOOT,
    OFFSHOOT,
    AgentPlex,
    _no_waits,
    _service,
)

from beatneat.audio.release_identity import read_musicbrainz_identifiers
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.domain.plex_agent_identity import CandidateFacts, FilesContext, doubt, weigh
from beatneat.providers.musicbrainz_artist_profile import ArtistProfile, parse_artist_profile

__all__ = ["_no_waits"]  # the autouse fixture of the 0.7.97 tests applies here too

_PROFILES = {
    OFFSHOOT: ArtistProfile(
        artist_id=OFFSHOOT,
        name="The Other Ones",
        disambiguation="American rock band formed by former Grateful Dead members",
        country="US",
        area="United States",
        begin_area="San Francisco",
        life_begin="1998",
        life_end="2002",
    ),
    AUSSIE: ArtistProfile(
        artist_id=AUSSIE,
        name="The Other Ones",
        disambiguation="Australian-German pop band",
        country="DE",
        area="Germany",
        begin_area="Berlin",
        life_begin="1983",
        life_end="1993",
    ),
}


class _Profiles:
    def __init__(self) -> None:
        self.asked: list[str] = []

    def profile(self, artist_id: str) -> ArtistProfile | None:
        self.asked.append(artist_id)
        return _PROFILES.get(artist_id)


def _write_mp3(
    path: Path, *, title: str, artist_id: str | None, folder_note: str | None = None
) -> None:
    del folder_note
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(mpeg_frames(layer=3, frames=120))
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=["The Other Ones"]))
    tags.add(TPE2(encoding=3, text=["The Other Ones"]))
    tags.add(TALB(encoding=3, text=["The Strange Remain"]))
    tags.add(TCON(encoding=3, text=["Rock"]))
    tags.add(TDRC(encoding=3, text=["1999"]))
    if artist_id is not None:
        tags.add(TXXX(encoding=3, desc="MusicBrainz Album Artist Id", text=[artist_id]))
        tags.add(TXXX(encoding=3, desc="MusicBrainz Artist Id", text=[artist_id]))
    tags.save(path, v2_version=3)


def _production_shape(
    tmp_path: Path, **settings: Any
) -> tuple[AutomationService, AgentPlex, Path, _Profiles]:
    """Plex matched the wrong band and 2 of the files carry its id; the folder names the
    Grateful Dead family (a real collection's shape)."""

    service, plex = _service(
        tmp_path,
        backup_directory=str(tmp_path / "backups"),
        backup_strategy="full_file",
        **settings,
    )
    library = tmp_path / "Music"
    plex.tracks.clear()
    folder = "Grateful Dead Family/The Other Ones/The Strange Remain"
    for index, (title, artist_id) in enumerate(
        (("Banyan Tree", AUSSIE), ("Sappho", AUSSIE), ("Corrina", None)), start=1
    ):
        relative = f"{folder}/{title}.mp3"
        _write_mp3(library / relative, title=title, artist_id=artist_id)
        plex.track(str(800 + index), "700", "/music/" + relative)
    plex.candidates = [
        {"guid": GUID_AUSSIE, "name": "The Other Ones", "score": 100, "year": 1986},
        {
            "guid": GUID_OFFSHOOT,
            "name": "The Other Ones",
            "score": 95,
            "year": 1998,
            "Guid": [{"id": f"mbid://{OFFSHOOT}"}],
        },
        {"guid": "plex://artist/5d07bbfc403c6402904a0009", "name": "Other Ones Tribute"},
    ]
    plex.ids_of_guid[GUID_OFFSHOOT] = OFFSHOOT
    profiles = _Profiles()
    service._musicbrainz_artist_profiles = lambda: profiles  # type: ignore[method-assign]
    service.add_root(library)
    service.scan(roots=[library])
    return service, plex, library, profiles


def test_the_reviewer_choice_overrides_a_confirmed_verdict_and_the_files_are_rewritten(
    tmp_path: Path,
) -> None:
    service, plex, library, _profiles = _production_shape(tmp_path)
    try:
        refused = service.invoke("plex.artists.agent_mismatch.preview", {"rating_keys": ["700"]})
        preview = service.invoke(
            "plex.artists.agent_mismatch.preview",
            {"rating_keys": ["700"], "guids": {"700": GUID_OFFSHOOT}},
        )
        result = service.invoke(
            "plex.artists.agent_mismatch.execute",
            {
                "rating_keys": ["700"],
                "guids": {"700": GUID_OFFSHOOT},
                "confirmation_id": preview["confirmation_id"],
            },
        )
        step = preview["artists"][0]["file_ids"]["next_step"]
        rewrite = service.invoke(step["operation"], step["arguments"])
        written = service.invoke(
            "plex.artists.agent_mismatch.file_ids.execute",
            {**step["arguments"], "confirmation_id": rewrite["confirmation_id"]},
        )
        after = {
            path.name: read_musicbrainz_identifiers(path)
            for path in sorted((library / "Grateful Dead Family").rglob("*.mp3"))
        }
        again = service.invoke("plex.artists.agent_mismatch.audit", {"rating_keys": ["700"]})
        undone = service.invoke(
            "plex.artists.agent_mismatch.file_ids.undo",
            {"operation_id": written["undo"]["operation_id"]},
        )
        restored = read_musicbrainz_identifiers(
            next((library / "Grateful Dead Family").rglob("Sappho.mp3"))
        )
    finally:
        service.close()

    # Without a choice the confirmed verdict stands, with the doubt and the guids to choose.
    (blocked,) = refused["artists"]
    assert blocked["status"] == "refused" and blocked["reason"] == "match_confirmed"
    assert blocked["identity_doubt"]["candidate_guid"] == GUID_OFFSHOOT
    assert blocked["identity_doubt"]["better"]["verdict"] == "supported"
    assert "grateful dead" in blocked["identity_doubt"]["better"]["terms_found"]
    assert blocked["next_step"]["arguments"]["guids"] == {"700": GUID_OFFSHOOT}
    # The reviewer's choice is planned, the override bound into the confirmation.
    (plan,) = preview["artists"]
    assert plan["status"] == "ready" and plan["action"] == "match"
    assert plan["overrides_verdict"] == "match_confirmed"
    assert plan["chosen_by"] == "guids" and plan["target_musicbrainz_id"] == OFFSHOOT
    assert plan["target_identity"]["verdict"] == "supported"
    assert plan["file_ids"]["count"] == 2
    assert plan["file_ids"]["contradicting_ids"] == {AUSSIE: 2}
    assert step["arguments"]["from_musicbrainz_ids"] == [AUSSIE]
    assert step["arguments"]["to_musicbrainz_id"] == OFFSHOOT
    assert preview["overrides"] == 1 and preview["executable"] is True
    assert result["counts"] == {"FIXED": 1}
    assert result["results"][0]["overrides_verdict"] == "match_confirmed"
    assert result["results"][0]["file_ids"]["count"] == 2
    assert plex.artists["700"]["guid"] == GUID_OFFSHOOT
    # The two files now name the offshoot; the untagged one is untouched.
    assert rewrite["file_count"] == 2 and rewrite["skipped_count"] == 0
    assert written["status"] == "completed" and written["file_count"] == 2
    assert after["Banyan Tree.mp3"] is not None
    assert after["Banyan Tree.mp3"].album_artist_ids == (OFFSHOOT,)
    assert after["Sappho.mp3"] is not None and after["Sappho.mp3"].artist_ids == (OFFSHOOT,)
    assert after["Corrina.mp3"] is not None and after["Corrina.mp3"].is_empty()
    assert again["items"][0]["verdict"] == "match_confirmed"
    assert again["items"][0]["agent_musicbrainz_ids"] == [OFFSHOOT]
    assert undone["restored_count"] == 2
    assert restored is not None and restored.album_artist_ids == (AUSSIE,)


def test_a_choice_of_another_name_is_refused_and_mismatch_only_keeps_0797(tmp_path: Path) -> None:
    service, _plex, _library, _profiles = _production_shape(tmp_path)
    try:
        other_name = service.preview_plex_agent_mismatch(
            ["700"], guids={"700": "plex://artist/5d07bbfc403c6402904a0009"}
        )
    finally:
        service.close()
    strict, _plex2, _library2, _profiles2 = _production_shape(
        tmp_path / "strict", plex_agent_match_reviewer_override="mismatch_only"
    )
    try:
        kept = strict.preview_plex_agent_mismatch(["700"], guids={"700": GUID_OFFSHOOT})
    finally:
        strict.close()

    assert other_name["artists"][0]["status"] == "refused"
    assert other_name["artists"][0]["reason"] == "name_differs"
    assert kept["artists"][0]["reason"] == "match_confirmed"
    assert "override_refused" in kept["artists"][0]
    assert kept["executable"] is False


def test_identity_check_off_and_file_ids_off(tmp_path: Path) -> None:
    service, _plex, _library, profiles = _production_shape(
        tmp_path, plex_agent_match_identity_check="off", plex_agent_match_file_ids="off"
    )
    try:
        refused = service.preview_plex_agent_mismatch(["700"])
        picked = service.preview_plex_agent_mismatch(["700"], guids={"700": GUID_OFFSHOOT})
        with pytest.raises(ValueError, match="files' MusicBrainz ids is off"):
            service.preview_plex_agent_file_ids(
                [Path("x.mp3")], from_musicbrainz_ids=[AUSSIE], to_musicbrainz_id=OFFSHOOT
            )
    finally:
        service.close()

    assert "identity_doubt" not in refused["artists"][0]
    assert picked["artists"][0]["status"] == "ready"
    assert "file_ids" not in picked["artists"][0]
    assert profiles.asked == []


def test_flag_only_lists_without_a_rewrite_step(tmp_path: Path) -> None:
    service, _plex, _library, _profiles = _production_shape(
        tmp_path, plex_agent_match_file_ids="flag_only"
    )
    try:
        picked = service.preview_plex_agent_mismatch(["700"], guids={"700": GUID_OFFSHOOT})
    finally:
        service.close()

    file_ids = picked["artists"][0]["file_ids"]
    assert file_ids["count"] == 2 and "next_step" not in file_ids


def test_the_weighing() -> None:
    context = FilesContext.of(
        folder_names=["Grateful Dead Family", "The Other Ones", "1998-06-05 Alpine Valley"],
        tag_texts=["The Strange Remain", "Rock"],
        dates=["1999"],
    )
    offshoot = weigh(
        CandidateFacts(
            OFFSHOOT,
            "The Other Ones",
            "American rock band formed by former Grateful Dead members",
            first_year=1998,
            last_year=2002,
        ),
        artist_title="The Other Ones",
        context=context,
    )
    aussie = weigh(
        CandidateFacts(
            AUSSIE, "The Other Ones", "Australian-German pop band", first_year=1983, last_year=1993
        ),
        artist_title="The Other Ones",
        context=context,
    )
    renamed = weigh(
        CandidateFacts(None, "Other Ones Tribute"), artist_title="The Other Ones", context=context
    )
    assert offshoot.verdict == "supported" and "grateful dead" in offshoot.terms_found
    assert offshoot.years_inside == (1998, 1999)
    assert aussie.verdict == "contradicted" and aussie.years_outside == (1998, 1999)
    assert renamed.verdict == "name_differs"
    assert doubt(aussie, [offshoot, renamed]) is offshoot
    assert doubt(offshoot, [aussie]) is None


def test_the_profile_parser() -> None:
    profile = parse_artist_profile(
        OFFSHOOT,
        {
            "id": OFFSHOOT,
            "name": "The Other Ones",
            "disambiguation": "American rock band formed by former Grateful Dead members",
            "country": "us",
            "area": {"name": "United States"},
            "begin-area": {"name": "San Francisco"},
            "life-span": {"begin": "1998", "end": "2002", "ended": True},
        },
    )
    assert profile.country == "US" and profile.begin_area == "San Francisco"
    assert profile.years() == (1998, 2002)
    assert UserSettings().plex_agent_match_reviewer_override == "with_confirmation"
    assert UserSettings().plex_agent_match_identity_check == "weigh"
    assert UserSettings().plex_agent_match_file_ids == "offer_rewrite"
