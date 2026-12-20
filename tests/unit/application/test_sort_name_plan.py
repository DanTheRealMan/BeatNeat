"""Only one artist ID per role, from the approved candidate's own saved research."""

from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TDRC, TSO2, TSOP, TXXX

from beatneat.application import identification_service, uat_seed
from beatneat.audio.release_identity import apply_id3_musicbrainz
from beatneat.automation.service import AutomationService
from beatneat.domain.release_identity import VARIOUS_ARTISTS_ID, MusicBrainzTags
from beatneat.providers.musicbrainz import MusicBrainzArtistIdentity

ACT = "12345678-1234-4234-9234-123456789001"
GUEST = "12345678-1234-4234-9234-123456789002"
ALBUM = "Synthetic Verified Album"
ARTIST = "The Alders"
SORT = "Alders, The"


def seed_sorts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    guest=False,
    present=False,
    complete=False,
    stale=False,
    stale_variant="single",
    alias=False,
):
    previous = uat_seed._SyntheticMusicBrainz.recording
    original = uat_seed._SYNTHETIC_WRITERS["mp3"]

    def add_artist(path):
        original(path)
        tags = ID3(path)
        tags["TPE1"].text = ["The Feathers" if guest else ARTIST]
        tags["TPE2"].text = [ARTIST]
        if complete:
            tags["TIT2"].text = ["Synthetic Verified Title"]
            tags["TALB"].text = [ALBUM]
            tags.add(TDRC(encoding=1, text=["2026-01-01"]))
            apply_id3_musicbrainz(
                tags,
                MusicBrainzTags(
                    artist_ids=(ACT,),
                    album_artist_ids=(ACT,),
                    album_id=(uat_seed._RELEASE_ID,),
                    recording_id=(uat_seed._RECORDING_ID,),
                    release_group_id=(uat_seed._RELEASE_GROUP_ID,),
                ),
            )
        if stale:
            value = "Various Artists"
            if stale_variant == "both":
                tags.add(TXXX(encoding=1, desc="ALBUMARTISTSORT", text=[value]))
            texts = {
                "two": [value, value],
                "padded": [value + " "],
            }.get(stale_variant, [value])
            tags.add(TSO2(encoding=1, text=texts))
        if present:
            tags.add(TSOP(encoding=1, text=["My chosen spelling"]))
            tags.add(TXXX(encoding=1, desc="album_artist_sort", text=["My album order"]))
        tags.save(path, v2_version=4 if stale_variant == "two" else 3)

    def recording(self, *args, **kwargs):
        result = previous(self, *args, **kwargs)
        act = MusicBrainzArtistIdentity(ACT, ARTIST, canonical_name=ARTIST, sort_name=SORT)
        member = (
            MusicBrainzArtistIdentity(
                GUEST, "The Feathers", canonical_name="The Feathers", sort_name="Feathers, The"
            )
            if guest
            else act
        )
        release = replace(
            result.releases[0],
            artist_credit=member.credited_name,
            artist_identities=(
                replace(member, canonical_name="Marble Quartet") if alias else member,
            ),
        )
        return replace(
            result,
            artist_credit=member.credited_name,
            artist_identities=(member,),
            releases=(release,),
        )

    monkeypatch.setitem(uat_seed._SYNTHETIC_WRITERS, "mp3", add_artist)
    monkeypatch.setattr(uat_seed._SyntheticMusicBrainz, "recording", recording)
    if complete:
        # Force this already complete song into the synthetic queue. No automatic write or
        # planning rule is patched and its only missing fields are its two sort names.
        monkeypatch.setattr(
            identification_service, "_proposal_matches_current_metadata", lambda *a, **kw: False
        )
    if guest:
        # Keep UAT's one-candidate selection. Supply distinct saved album and recording credits
        # here, independently of which guest appearances research will rank as the first album.
        encode = identification_service._recording_payload

        def different_album_artist(item):
            saved = encode(item)
            saved["releases"][0].update(
                artist_credit=ARTIST,
                artist_identities=[
                    {
                        "artist_id": ACT,
                        "credited_name": ARTIST,
                        "canonical_name": ARTIST,
                        "sort_name": SORT,
                    }
                ],
            )
            return saved

        monkeypatch.setattr(identification_service, "_recording_payload", different_album_artist)
    return uat_seed.seed_synthetic_uat(tmp_path / "beatneat-uat-sorts")


def test_planner_trusts_neither_a_role_swap_nor_a_missing_id_nor_another_edition(
    tmp_path, monkeypatch
):
    from beatneat.application.sort_names import plan_sort_names

    seeded = seed_sorts(tmp_path, monkeypatch, guest=True)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.approve(seeded.source_path, seeded.candidate_id)
        with service.session_factory() as session:

            def plan(**kw):
                args = {
                    "artist": "The Feathers",
                    "album_artist": ARTIST,
                    "album": ALBUM,
                    "musicbrainz": MusicBrainzTags(artist_ids=(GUEST,), album_artist_ids=(ACT,)),
                }
                return plan_sort_names(
                    session, seeded.candidate_id, seeded.source_path, **(args | kw)
                )

            full = plan()
            assert full.values.artist_sort == "Feathers, The"
            assert full.values.album_artist_sort == SORT
            assert not full.needs_research
            partial = plan(musicbrainz=MusicBrainzTags(artist_ids=(GUEST,)))
            assert partial.values.artist_sort == "Feathers, The"
            assert partial.needs_research
            assert (full.artist_id, full.album_artist_id) == (GUEST, ACT)
            assert plan(musicbrainz=None).values is None
            assert (
                plan(
                    musicbrainz=MusicBrainzTags(artist_ids=(ACT,), album_artist_ids=(GUEST,))
                ).values
                is None
            )
            assert plan(musicbrainz=MusicBrainzTags(artist_ids=(GUEST, ACT))).values is None
            assert (
                plan(musicbrainz=MusicBrainzTags(artist_ids=(VARIOUS_ARTISTS_ID,))).values is None
            )
            assert (
                plan(musicbrainz=MusicBrainzTags(artist_ids=(GUEST,), album_id=(ACT,))).values
                is None
            )
            assert (
                plan(
                    musicbrainz=MusicBrainzTags(album_artist_ids=(ACT,), recording_id=(GUEST,))
                ).values
                is None
            )
            assert plan(album_kept=True).values is None
            assert plan(album="Another album").values is None
            assert plan(artist="My spelling").values.artist_sort is None
            assert plan(album_artist="An ensemble").values.album_artist_sort is None
            assert plan(artist="My spelling", album_artist="An ensemble").values is None


def test_existing_aliases_are_never_overwritten_even_when_an_id_matches(tmp_path, monkeypatch):
    from beatneat.application.sort_names import plan_sort_names

    seeded = seed_sorts(tmp_path, monkeypatch, present=True)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.approve(seeded.source_path, seeded.candidate_id)
        with service.session_factory() as session:
            plan = plan_sort_names(
                session,
                seeded.candidate_id,
                seeded.source_path,
                artist=ARTIST,
                album_artist=ARTIST,
                album=ALBUM,
                musicbrainz=MusicBrainzTags(artist_ids=(ACT,), album_artist_ids=(ACT,)),
            )
            assert plan.values is None and plan.status == "present"


def test_no_cross_run_fallback_and_unsupported_formats_are_named(tmp_path, monkeypatch):
    from beatneat.application.sort_names import plan_sort_names
    from beatneat.db.models import IdentificationCandidateModel

    seeded = seed_sorts(tmp_path, monkeypatch)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.approve(seeded.source_path, seeded.candidate_id)
        with service.session_factory() as session, session.no_autoflush:
            candidate = session.get(IdentificationCandidateModel, seeded.candidate_id)
            candidate.identification_run_id = "00000000-0000-4000-8000-000000000000"
            args = {
                "artist": ARTIST,
                "album_artist": ARTIST,
                "album": ALBUM,
                "musicbrainz": MusicBrainzTags(artist_ids=(ACT,), album_artist_ids=(ACT,)),
            }
            actual = plan_sort_names(session, candidate.id, seeded.source_path, **args)
            assert actual.values is None and actual.status == "needs_research"
            other = plan_sort_names(session, candidate.id, tmp_path / "file.wma", **args)
            assert other.status == "unsupported" and "not supported" in other.reason


def test_joint_credits_skip_only_the_affected_role(tmp_path, monkeypatch):
    from beatneat.application.sort_names import plan_sort_names

    original = uat_seed._SyntheticMusicBrainz.recording

    def joint(self, *args, **kwargs):
        value = original(self, *args, **kwargs)
        name = value.artist_credit
        first = MusicBrainzArtistIdentity(
            ACT, name, canonical_name=name, sort_name="Synthetic, The"
        )
        other = MusicBrainzArtistIdentity(GUEST, ARTIST, sort_name=SORT)
        release = replace(
            value.releases[0],
            artist_credit=f"{name} & {ARTIST}",
            artist_credit_names=(name, ARTIST),
            artist_identities=(first, other),
        )
        return replace(value, artist_identities=(first,), releases=(release,))

    monkeypatch.setattr(uat_seed._SyntheticMusicBrainz, "recording", joint)
    seeded = uat_seed.seed_synthetic_uat(tmp_path / "beatneat-uat-joint")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.approve(seeded.source_path, seeded.candidate_id)
        with service.session_factory() as session:
            plan = plan_sort_names(
                session,
                seeded.candidate_id,
                seeded.source_path,
                artist="MP3 Cleaner UAT",
                album_artist="MP3 Cleaner UAT",
                album=ALBUM,
                musicbrainz=MusicBrainzTags(artist_ids=(ACT,), album_artist_ids=(ACT,)),
            )
            assert plan.values.artist_sort == "Synthetic, The"
            assert plan.values.album_artist_sort is None
            assert "joint" in plan.album_artist_reason.lower()


@pytest.mark.parametrize("canonical", ["Marble Quartet", "Alders", "The Other Alders", None])
def test_no_cross_alias_sort_name_even_with_the_same_artist_id(canonical):
    from beatneat.application.sort_names import _role

    credit = {
        "artist_credit": ARTIST,
        "artist_identities": [
            {
                "artist_id": ACT,
                "credited_name": ARTIST,
                "sort_name": SORT,
                "canonical_name": canonical,
            }
        ],
    }
    result = _role(credit, ARTIST, (ACT,), ())
    assert result.value is None
    if canonical:
        assert result.reason == "This artist is credited under another name."
    else:
        assert result.status == "needs_research"


def test_only_case_punctuation_and_accents_may_differ_from_the_main_name():
    from beatneat.application.sort_names import _role

    credit = {
        "artist_credit": ARTIST,
        "artist_identities": [
            {
                "artist_id": ACT,
                "credited_name": ARTIST,
                "sort_name": SORT,
                "canonical_name": "THE ÁLDERS!",
            }
        ],
    }
    assert _role(credit, ARTIST, (ACT,), ()).value == SORT


@pytest.mark.parametrize("variant", ["single", "both", "two", "padded"])
def test_fill_has_no_authority_to_clear_a_stale_compilation_sort(tmp_path, monkeypatch, variant):
    from beatneat.application.sort_names import plan_sort_names

    seeded = seed_sorts(tmp_path, monkeypatch, stale=True, stale_variant=variant)
    with (
        closing(AutomationService.open(seeded.app_paths)) as service,
        service.session_factory() as session,
    ):
        plan = plan_sort_names(
            session,
            seeded.candidate_id,
            seeded.source_path,
            artist=ARTIST,
            album_artist=ARTIST,
            album=ALBUM,
            musicbrainz=MusicBrainzTags(artist_ids=(ACT,), album_artist_ids=(ACT,)),
        )
        assert plan.cleared_album_artist_sort is None
        assert plan.values.artist_sort == SORT
        assert plan.values.album_artist_sort is None
        assert plan.album_artist_reason == "Already filled."
