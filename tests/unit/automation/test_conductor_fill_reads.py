"""Only finished songs with current recording evidence need native conductor reads."""

from contextlib import closing

import pytest
from tests.unit.application.test_song_artist_plan import NAMES, duet_seed
from tests.unit.automation.test_classical_review_apply import _cache_recording
from tests.unit.automation.test_conductor_fill import origin as origin
from tests.unit.automation.test_conductor_fill import song as song
from tests.unit.automation.test_release_fill_batches import apply, preview
from tests.unit.automation.test_release_fill_batches import finished as finished
from tests.unit.automation.test_song_artists_fill import _finish

from beatneat.application import conductor
from beatneat.application.uat_seed import _RECORDING_ID
from beatneat.audio.song_artists import read_song_artists
from beatneat.automation import release_fill as planner
from beatneat.automation import tag_editor_batches as batches
from beatneat.automation.service import AutomationService
from beatneat.db.repositories import ProviderCacheRepository


def _no_media(*args, **kwargs):
    pytest.fail("No eligible recording. Fill must not check or open this file.")


@pytest.mark.parametrize("approved", [False, True])
def test_whole_library_skips_unapproved_and_uncached_songs_before_file_access(
    finished, monkeypatch, approved
):
    service, tracks, flags, saved = finished
    flags.update(
        fill_missing_disc_titles=not approved,
        fill_missing_sort_names=False,
        fill_missing_conductor=True,
    )
    if not approved:
        saved.clear()
    monkeypatch.setattr(planner, "_require_readable_song", _no_media)
    monkeypatch.setattr(conductor, "read_conductor", _no_media)
    report = preview(service, whole_library=True)
    assert report["write_count"] == 0
    assert report["needs_research_count"] == len(tracks)
    assert report["conductor_counts"]["needs_research"] == len(tracks)


@pytest.mark.parametrize("cache", ["old", "expired", "damaged"])
def test_an_applied_approval_alone_cannot_trigger_a_file_read(song, monkeypatch, cache):
    service, _, selection, save = song
    if cache == "damaged":
        save()
        with service.session_factory.begin() as session:
            repo = ProviderCacheRepository(session)
            key = f"recording-work-credits:v1:{_RECORDING_ID}"
            record = repo.get(provider="musicbrainz", key=key)
            record.payload["performance_roles_v1"]["evidence_digest"] = "0" * 64
            repo.upsert(
                provider="musicbrainz",
                key=key,
                payload=record.payload,
                retrieved_at=record.retrieved_at,
                expires_at=record.expires_at,
            )
    else:
        _cache_recording(service, expired=cache == "expired")
    monkeypatch.setattr(planner, "_require_readable_song", _no_media)
    monkeypatch.setattr(conductor, "read_conductor", _no_media)
    report = preview(service, **selection)
    assert report["conductor_counts"]["needs_research"] == 1
    assert report["conductor_counts"]["manual"] == 1
    assert report["left_out"][0]["conductor"]["recording_id"] == _RECORDING_ID


def test_missing_conductor_evidence_leaves_an_artist_fill_and_exact_undo_available(
    tmp_path, monkeypatch
):
    seed = duet_seed(tmp_path, monkeypatch)
    with closing(AutomationService.open(seed.app_paths)) as service:
        _finish(service, seed)
        original = seed.source_path.read_bytes()
        service.update_settings({"fill_missing_conductor": True})
        monkeypatch.setattr(conductor, "read_conductor", _no_media)
        report = preview(service, whole_library=True)
        assert report["fields_changed"] == {"song_artists": 1}
        assert report["conductor_counts"]["needs_research"] == report["needs_research_count"] == 1
        result = apply(service, report)
        assert result["written"] == 1
        assert read_song_artists(seed.source_path).names == NAMES
        service.invoke(batches.TAG_UNDO, {"operation_id": result["operation_id"]})
        assert seed.source_path.read_bytes() == original
