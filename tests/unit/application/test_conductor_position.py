"""A shared title and track number cannot distinguish two recordings of a work."""

from contextlib import closing

import pytest
from mutagen.id3 import TXXX, UFID
from mutagen.mp4 import MP4
from tests.unit.application.test_conductor_approval import automatic_position, finished
from tests.unit.application.test_disc_titles import (
    ALBUM,
    GROUP,
    OTHER,
    RECORDING,
    RELEASE,
    cache_release,
    release,
)
from tests.unit.automation.test_release_fill_batches import preview

from beatneat.application import conductor_position, disc_titles
from beatneat.audio import synthetic_media, tag_preservation
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.models import IdentificationCandidateModel

TRACK = "66666666-0000-4666-8666-666666666666"


def _ufid(recording):
    return UFID(owner="http://musicbrainz.org", data=recording.encode("ascii"))


def _album_id(album):
    return TXXX(encoding=1, desc="MusicBrainz Album Id", text=[album])


@pytest.mark.parametrize(
    ("year", "frames"),
    [
        pytest.param(None, (), id="no-year"),
        pytest.param("1977", (), id="other-year"),
        pytest.param(None, (_album_id(OTHER), _ufid(OTHER)), id="other-performance"),
        pytest.param(None, (_ufid(RECORDING),), id="same-recording-unknown-edition"),
        pytest.param("2026", (_album_id(OTHER),), id="other-release"),
        pytest.param("2026", (_ufid(OTHER),), id="other-recording"),
        pytest.param(None, (_album_id(RELEASE), _ufid(OTHER)), id="same-release-other-recording"),
    ],
)
def test_original_title_and_slot_alone_do_not_prove_a_recording(
    tmp_path, monkeypatch, year, frames
):
    seed = automatic_position(tmp_path, monkeypatch, year=year, frames=frames)
    with closing(AutomationService.open(seed.app_paths)) as service:
        cache_release(service, release())
        before = seed.source_path.read_bytes()
        plan = finished(service, seed)
        assert plan.approval == "unproven" and not plan.proof and not plan.value
        report = preview(service, whole_library=True)
        assert report["conductor_counts"]["unproven"] == 1
        assert not report["write_count"] and "confirmation_id" not in report
        assert seed.source_path.read_bytes() == before


def test_pre_apply_release_and_recording_can_confirm_the_edition_without_a_year(
    tmp_path, monkeypatch
):
    seed = automatic_position(
        tmp_path, monkeypatch, year=None, frames=(_album_id(RELEASE), _ufid(RECORDING))
    )
    with closing(AutomationService.open(seed.app_paths)) as service:
        cache_release(service, release())
        plan = finished(service, seed)
        assert plan.proof == "position" and plan.value == "Mira Dahl"


def _proved(monkeypatch, source, edition, *, single=False, **changes):
    state = tag_preservation.before_state_document(tag_preservation.capture(source))
    previous = conductor_position.position_from_before_state(state)
    monkeypatch.setattr(conductor_position, "original_position", lambda *_: previous)
    editions = edition if isinstance(edition, list) else [edition]
    monkeypatch.setattr(disc_titles, "_saved_editions", lambda *_: editions)
    values = dict(
        provider_recording_id=RECORDING,
        provider_release_id=RELEASE,
        release_group_id=GROUP,
        album=ALBUM,
        release_date="1962-04-06",
        original_release_date="1950",
        release_disc_number=2,
        release_disc_total=2,
        release_track_number=1,
        release_track_total=1,
    )
    candidate = IdentificationCandidateModel(**{**values, **changes})
    options = {"require_single_disc": True} if single else {}
    return disc_titles.confirmed_position(None, candidate, "decision", UserSettings(), **options)


@pytest.mark.parametrize(
    ("key", "correct"),
    [
        ("MUSICBRAINZ_ALBUMID", RELEASE),
        ("MUSICBRAINZ_RELEASEGROUPID", GROUP),
        ("MUSICBRAINZ_TRACKID", RECORDING),
        ("MUSICBRAINZ_RELEASETRACKID", TRACK),
    ],
)
def test_original_vorbis_ids_must_all_agree_even_when_the_year_matches(
    tmp_path, monkeypatch, key, correct
):
    edition = release()
    edition["media"][1]["tracks"][0]["id"] = TRACK
    for index, value in enumerate([correct.upper(), OTHER, [correct, OTHER], "not an id"]):
        source = synthetic_media.write_flac(
            tmp_path / f"{index}.flac",
            comments={
                "ALBUM": ALBUM,
                "DISCNUMBER": "2",
                "TRACKNUMBER": "1",
                "DATE": "1962",
                key: value,
            },
        )
        assert _proved(monkeypatch, source, edition) == (index == 0)
        if index == 0 and correct == TRACK:
            assert not _proved(monkeypatch, source, release())
            assert _proved(monkeypatch, source, [release(), edition])
            conflicting = release()
            conflicting["media"][1]["tracks"][0]["id"] = OTHER
            assert not _proved(monkeypatch, source, [edition, conflicting])


def test_original_mp4_release_id_alone_can_replace_the_year_but_not_the_group(
    tmp_path, monkeypatch
):
    source = synthetic_media.write_m4a(tmp_path / "source.m4a", title="Synthetic Source")
    tags = MP4(source)
    tags["©alb"] = [ALBUM]
    tags["disk"] = [(2, 2)]
    tags["trkn"] = [(1, 0)]
    tags["----:com.apple.iTunes:MusicBrainz Album Id"] = [RELEASE.encode()]
    tags.save()
    assert _proved(monkeypatch, source, release())
    tags["----:com.apple.iTunes:MusicBrainz Release Group Id"] = [OTHER.encode()]
    tags.save()
    assert not _proved(monkeypatch, source, release())


def test_an_absent_disc_needs_a_complete_one_disc_release(tmp_path, monkeypatch):
    source = synthetic_media.write_flac(
        tmp_path / "source.flac", comments={"ALBUM": ALBUM, "TRACKNUMBER": "1", "YEAR": "1962"}
    )
    edition = release()
    edition["media"].pop(0)
    edition["media"][0]["position"] = 1
    for disc in (1, None):
        assert _proved(
            monkeypatch, source, edition, release_disc_number=disc, release_disc_total=None
        )
    edition = release()
    edition["media"].reverse()
    for i, medium in enumerate(edition["media"], 1):
        medium["position"] = i
    assert not _proved(monkeypatch, source, edition, release_disc_number=1, release_disc_total=None)


def test_the_release_year_cannot_come_from_the_group_or_a_different_edition(tmp_path, monkeypatch):
    source = synthetic_media.write_flac(
        tmp_path / "source.flac",
        comments={"ALBUM": ALBUM, "DISCNUMBER": "2", "TRACKNUMBER": "1", "DATE": "1962-02"},
    )
    assert _proved(monkeypatch, source, release())
    assert not _proved(monkeypatch, source, release(), release_date=None)
    assert _proved(monkeypatch, source, {**release(), "date": "1962"}, release_date=None)
    assert not _proved(monkeypatch, source, release(), single=True)
    assert not _proved(
        monkeypatch, source, release(), release_date="1977", original_release_date="1962"
    )
    assert not _proved(monkeypatch, source, {**release(), "date": "1977"})
