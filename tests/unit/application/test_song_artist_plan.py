"""Approved recording evidence and the list already on the song are independent checks."""

from contextlib import closing
from functools import partial
from types import SimpleNamespace

import pytest
from tests.unit.application.test_sort_name_plan import ACT, ALBUM, GUEST
from tests.unit.automation import test_sort_guest_changes as guests
from tests.unit.automation.test_sort_guest_changes import MAIN, SORT, _seed

from beatneat.application import uat_seed
from beatneat.automation.service import AutomationService
from beatneat.domain.release_identity import MusicBrainzTags

DUET = MAIN + " feat. Guest Act"
NAMES = (MAIN, "Guest Act")
IDS = (ACT, GUEST)


def duet_seed(tmp_path, monkeypatch, fmt="mp3", *, with_ids=False, id3_version=4):
    if fmt == "mp3":
        monkeypatch.setattr(guests, "_song", partial(guests._song, id3_version=id3_version))
    # Research itself makes the proposal using the guest preference.
    monkeypatch.setattr(
        uat_seed,
        "IdentificationService",
        partial(uat_seed.IdentificationService, featured_artist_policy="include_featured"),
    )
    return _seed(tmp_path, monkeypatch, fmt, old=MAIN, order=SORT, guest=True, with_ids=with_ids)


def test_dry_plan_reuses_the_selected_approval_and_inventory(tmp_path, monkeypatch):
    from beatneat.application import song_artists

    seeded = duet_seed(tmp_path, monkeypatch)
    path = seeded.source_path
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings(
            {"featured_artist_policy": "include_featured", "fill_missing_song_artists": True}
        )
        service.approve(path, seeded.candidate_id)
        settings = service._settings()
        before = service._planned_artist_tags(path, seeded.candidate_id, settings)
        assert before[1] and before[1].values == NAMES

        def redundant_read(*args, **kwargs):
            pytest.fail("Dry planning fetched the already selected approval or song again.")

        monkeypatch.setattr(song_artists, "InventoryRepository", redundant_read)
        monkeypatch.setattr(song_artists, "IdentificationReviewRepository", redundant_read)
        assert service._planned_artist_tags(path, seeded.candidate_id, settings) == before


def test_only_the_approved_credit_with_the_complete_ordered_ids_can_fill(tmp_path, monkeypatch):
    from beatneat.application import song_artists as planner

    seeded = duet_seed(tmp_path, monkeypatch)
    path = seeded.source_path
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"featured_artist_policy": "include_featured"})
        service.approve(path, seeded.candidate_id)
        with service.session_factory() as session:

            def plan(**kwargs):
                args = dict(artist=DUET, album=ALBUM, musicbrainz=MusicBrainzTags(artist_ids=IDS))
                args.update(kwargs)
                return planner.plan_song_artists(session, seeded.candidate_id, path, **args)

            ready = plan()
            assert ready.values == NAMES and ready.artist_ids == IDS, ready
            assert not plan(album_kept=True).values
            assert not plan(artist_kept=True).values
            assert not plan(artist=MAIN).values
            assert not plan(album="Other").values
            for ids in (None, IDS[:1], IDS[::-1]):
                tags = MusicBrainzTags(artist_ids=ids) if ids else None
                assert not plan(musicbrainz=tags).values
            assert (
                planner.plan_song_artists(
                    session,
                    seeded.candidate_id,
                    path.with_name("another.mp3"),
                    artist=DUET,
                    album=ALBUM,
                    musicbrainz=MusicBrainzTags(artist_ids=IDS),
                ).values
                == ()
            )


@pytest.mark.parametrize("old_proven", [True, False])
@pytest.mark.parametrize("replace", [True, False])
def test_changing_guests_can_only_free_a_proved_list(old_proven, replace):
    from beatneat.application.song_artist_credits import RecordingCredit
    from beatneat.application.song_artists import resolve_song_artists
    from beatneat.application.uat_seed import _RECORDING_ID, _RELEASE_ID
    from beatneat.audio.song_artists import StoredSongArtists

    guest = "00000000-0000-4000-8000-000000000003"
    before = StoredSongArtists("id3v24", NAMES, IDS, DUET)
    names = (MAIN, "Another Guest") if replace else (MAIN,)
    ids = (ACT, guest) if replace else (ACT,)
    after = RecordingCredit(" feat. ".join(names), names, ids, names)

    def plan(**changes):
        args = dict(
            current=before,
            artist=after.display,
            artist_ids=ids,
            credit=after,
            previous_decision="proved" if old_proven else None,
            release_id=_RELEASE_ID,
            recording_id=_RECORDING_ID,
            finished=False,
        )
        return resolve_song_artists(**{**args, **changes})

    result = plan()
    if old_proven:
        assert result.previous == NAMES
        assert result.values == (names if replace else ())
        assert result.status == ("ready" if replace else "cleared")
    else:
        assert result.status == "protected"
        assert result.existing == NAMES
        assert not result.changes()
    assert not plan(finished=True).changes()
    assert not plan(artist_ids=IDS).changes()
    protected = StoredSongArtists("id3v24", NAMES, IDS, DUET, protected=True)
    assert not plan(current=protected).changes()
    older = plan(current=StoredSongArtists("id3v23", NAMES, IDS, DUET))
    if old_proven:
        assert older.status == "cleared" and older.previous == NAMES and not older.values
    else:
        assert older.status == "protected" and older.existing == NAMES and not older.changes()
    assert not plan(current=StoredSongArtists("id3v23", NAMES, IDS, DUET, protected=True)).changes()


def test_no_semicolon_loss_or_splitting_band_names():
    from beatneat.application.song_artist_credits import RecordingCredit
    from beatneat.application.song_artists import resolve_song_artists
    from beatneat.application.uat_seed import _RECORDING_ID, _RELEASE_ID

    before = SimpleNamespace(
        native="id3v23", display=MAIN, names=(), artist_ids=(), protected=False
    )
    names = ("Lark & Lantern", "A; B")
    pair = RecordingCredit(" and ".join(names), names, IDS, ("Other", "A; B"))

    def plan():
        return resolve_song_artists(
            current=before,
            artist=pair.display,
            artist_ids=IDS,
            credit=pair,
            previous_decision=None,
            release_id=_RELEASE_ID,
            recording_id=_RECORDING_ID,
            finished=False,
        )

    assert plan().status == "id3v23"
    before.native = "id3v24"
    assert plan().values == names
    assert "Other is credited as Lark & Lantern" in plan().reason
    before.names = ("Personal",)
    assert not plan().changes()
