"""An earlier automatic choice must prove the performance, not only the work."""

from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TALB, TDRC, TIT2, TPE1, TPOS, TRCK
from mutagen.mp4 import MP4
from tests.unit.application.test_disc_titles import ALBUM, OTHER, RECORDING, cache_release, release
from tests.unit.automation.test_classical_review_apply import _execute, _preview
from tests.unit.automation.test_release_fill_batches import preview
from tests.unit.providers.test_musicbrainz_performance_roles import cache_performance

from beatneat.application import release_fill, uat_seed
from beatneat.application.conductor import plan_conductor
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio import synthetic_media, tag_preservation
from beatneat.audio.conductor import read_conductor
from beatneat.automation.service import AutomationService
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import IdentificationCandidateModel
from beatneat.db.repositories import InventoryRepository, ProviderCacheRepository
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionTarget


def automatic(tmp_path, monkeypatch, *, matches=None, journal=True, enabled=True):
    store = IdentificationWorkRepository.store_provider_result

    def evidence(self, **kwargs):
        if kwargs["result_kind"] == "fingerprint_match" and matches is not None:
            kwargs["payload"] = matches
        return store(self, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(IdentificationWorkRepository, "store_provider_result", evidence)
        seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-conductor-approval")
    with closing(AutomationService.open(seed.app_paths)) as service:
        with service.session_factory.begin() as session:
            candidate = session.get(IdentificationCandidateModel, seed.candidate_id)
            candidate.release_disc_number, candidate.release_disc_total = 2, 2
            candidate.release_track_number, candidate.release_track_total = 1, 1
            IdentificationReviewRepository(session).approve_candidates(
                (ReviewDecisionTarget(seed.source_path, seed.candidate_id),), origin="full_auto"
            )
            cache_performance(ProviderCacheRepository(session), RECORDING, now=datetime.now(UTC))
        service.update_settings(
            {"fill_missing_conductor": enabled, "journal_tag_before_state": journal}
        )
        preview = _preview(service, seed)
        assert "conductors" not in preview
        result = _execute(service, seed, preview)
        assert not read_conductor(Path(result["target_path"])).value
        if not enabled:
            service.update_settings({"fill_missing_conductor": True})
    return seed


def automatic_position(
    tmp_path, monkeypatch, *, source=(ALBUM, "2/2", "1/1"), journal=True, year="2026", frames=()
):
    """The AcoustID result names no recording. Only the original tags can prove the slot."""

    def write(path):
        path.write_bytes(synthetic_media.mpeg_frames(layer=3))
        tags = ID3()
        tags.add(TIT2(encoding=1, text=["Synthetic Source"]))
        tags.add(TPE1(encoding=1, text=["MP3 Cleaner UAT"]))
        if year:
            tags.add(TDRC(encoding=1, text=[year]))
        for extra in frames:
            tags.add(extra)
        for frame, value in zip((TALB, TPOS, TRCK), source, strict=True):
            if value is not None:
                tags.add(frame(encoding=1, text=[value]))
        tags.save(path, v2_version=3)
        saved = ID3(path)
        assert (
            tuple(str(saved[key]) if key in saved else None for key in ("TALB", "TPOS", "TRCK"))
            == source
        )

    with monkeypatch.context() as patch:
        patch.setitem(uat_seed._SYNTHETIC_WRITERS, "mp3", write)
        return automatic(
            tmp_path,
            monkeypatch,
            matches={"score": 0.97, "recording_ids": []},
            journal=journal,
            enabled=False,
        )


def finished(service, seed, **options):
    with service.session_factory() as session:
        song = InventoryRepository(session).get_by_path(seed.source_path)
        decision = release_fill.decisions(session, {song.id: song})[song.id]
        assert decision.origin == "full_auto"
        return plan_conductor(session, song, decision, **options)


def test_approved_fingerprint_can_fill_only_with_separate_confirmation(tmp_path, monkeypatch):
    seed = automatic(tmp_path, monkeypatch)
    with closing(AutomationService.open(seed.app_paths)) as service:
        plan = finished(service, seed)
        assert plan.value == "Mira Dahl" and plan.approval == "full_auto"
        assert plan.proof == "fingerprint"
        excluded = finished(service, seed, only_manual=True)
        assert excluded.status == "excluded" and excluded.approval == "full_auto"
        assert "approved myself" in excluded.reason


@pytest.mark.parametrize(
    "matches",
    [
        {"score": 0.97, "recording_ids": []},
        {"score": 0.97, "recording_ids": [OTHER]},
        {"score": 0.97, "recording_ids": [RECORDING, OTHER]},
        {"score": 0.45, "recording_ids": [RECORDING]},
        {"score": True, "recording_ids": [RECORDING]},
    ],
)
def test_full_auto_names_alone_are_never_enough(tmp_path, monkeypatch, matches):
    seed = automatic(tmp_path, monkeypatch, matches=matches)
    with closing(AutomationService.open(seed.app_paths)) as service:
        plan = finished(service, seed)
        assert not plan.value
        assert plan.approval == "unproven" and plan.status == "conflict"
        assert "Full Auto found the work, but not exactly this recording." in plan.reason


def test_approved_position_needs_one_complete_matching_tracklist(tmp_path, monkeypatch):
    seed = automatic_position(tmp_path, monkeypatch)
    with closing(AutomationService.open(seed.app_paths)) as service:
        cache_release(service, release())
        ready = finished(service, seed)
        assert ready.value and ready.approval == "full_auto" and ready.proof == "position"
        for bad in (OTHER, None):
            changed = release()
            changed["media"][1]["tracks"][0]["recording"]["id"] = bad
            cache_release(service, changed)
            assert not finished(service, seed).value
        cache_release(service, release(), expired=True)
        assert not finished(service, seed).value


@pytest.mark.parametrize(
    ("source", "journal"),
    [
        pytest.param((None, None, None), True, id="loose-song"),
        pytest.param(("Another album", "1/1", "1/1"), True, id="different-album-and-disc"),
        pytest.param(("Another album", "2/2", "1/1"), True, id="different-album"),
        pytest.param((ALBUM, "2/3", "1/1"), True, id="different-disc-count"),
        pytest.param((ALBUM, "2/2", "1/3"), True, id="different-track-count"),
        pytest.param((ALBUM, "2/2", "1/1"), False, id="no-tag-history"),
    ],
)
def test_full_auto_cannot_prove_a_position_with_its_own_write(
    tmp_path, monkeypatch, source, journal
):
    seed = automatic_position(tmp_path, monkeypatch, source=source, journal=journal)
    tags = ID3(seed.source_path)
    assert str(tags["TALB"]) == ALBUM
    assert str(tags["TPOS"]).split("/")[0] == "2"
    assert str(tags["TRCK"]).split("/")[0] == "1"
    before = seed.source_path.read_bytes()
    with closing(AutomationService.open(seed.app_paths)) as service:
        cache_release(service, release())
        plan = finished(service, seed)
        assert plan.status == "conflict" and plan.approval == "unproven"
        assert plan.proof is None and plan.value is None
        assert plan.reason == "Full Auto found the work, but not exactly this recording."
        report = preview(service, whole_library=True)
        counts = report["conductor_counts"]
        assert counts["unproven"] == 1 and counts["conflict"] == 0
        assert counts["full_auto"] == report["write_count"] == 0
        assert "confirmation_id" not in report
        assert plan.reason in report["left_out"][0]["reason"]
        assert seed.source_path.read_bytes() == before


def test_position_belongs_to_the_exact_applied_decision_until_undo(tmp_path, monkeypatch):
    from beatneat.application.conductor_position import original_position
    from beatneat.db.undone_applies import newest_apply

    seed = automatic_position(tmp_path, monkeypatch)
    with closing(AutomationService.open(seed.app_paths)) as service:
        cache_release(service, release())
        decision_id = finished(service, seed).decision_id
        with service.session_factory() as session:
            operation_id, undone = newest_apply(session, seed.candidate_id)
            assert not undone
            assert original_position(session, seed.candidate_id, decision_id) is not None
            assert original_position(session, seed.candidate_id, OTHER) is None
            assert original_position(session, OTHER, decision_id) is None
        service.undo_review_apply(operation_id)
        with service.session_factory() as session:
            assert original_position(session, seed.candidate_id, decision_id) is None


def test_position_from_the_verified_backup_recognizes_mp4_pairs_and_vorbis_totals(tmp_path):
    from beatneat.application.conductor_position import OriginalPosition, position_from_before_state

    m4a = synthetic_media.write_m4a(tmp_path / "source.m4a", title="Synthetic Source")
    tags = MP4(m4a)
    tags["©alb"] = [ALBUM]
    tags["disk"] = [(2, 2)]
    tags["trkn"] = [(1, 0)]
    tags.save()
    flac = synthetic_media.write_flac(
        tmp_path / "source.flac",
        comments={"ALBUM": ALBUM, "discnumber": "02", "DISCTOTAL": "2", "tracknumber": "01"},
    )
    for path in (m4a, flac):
        state = tag_preservation.before_state_document(tag_preservation.capture(path))
        assert position_from_before_state(state) == OriginalPosition(
            album=ALBUM, disc=2, track=1, disc_total=2, track_total=None
        )
        assert position_from_before_state({**state, "omitted": 1}) is None
        assert position_from_before_state({**state, "unreadable": ["track"]}) is None
        assert position_from_before_state({**state, "snapshot_sha256": "0" * 64}) is None


@pytest.mark.parametrize(
    "fields",
    [
        {"DISCTOTAL": "2", "TRACKNUMBER": "1"},
        {"DISCNUMBER": "2", "TOTALTRACKS": "1"},
        {"DISCNUMBER": ["1", "2"], "TRACKNUMBER": "1"},
        {"DISCNUMBER": "2/2", "TOTALDISCS": "3", "TRACKNUMBER": "1"},
        {"DISCNUMBER": "2", "TRACKNUMBER": "1 bad"},
        {"DISCNUMBER": "2", "TRACKNUMBER": "1", "ALBUM": [ALBUM, "Another album"]},
    ],
)
def test_ambiguous_or_missing_original_positions_cannot_identify_a_recording(tmp_path, fields):
    from beatneat.application.conductor_position import position_from_before_state

    path = synthetic_media.write_flac(tmp_path / "source.flac", comments={"ALBUM": ALBUM, **fields})
    state = tag_preservation.before_state_document(tag_preservation.capture(path))
    assert position_from_before_state(state) is None
