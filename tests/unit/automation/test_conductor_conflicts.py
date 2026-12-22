"""A skipped conductor keeps its specific reason through Review and Fill."""

import json
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TALB, TDRC, TIT2, TPE1, TPOS, TRCK, TXXX
from tests.unit.application.test_disc_titles import ALBUM, cache_release, release
from tests.unit.automation.test_classical_review_apply import _execute, _preview
from tests.unit.automation.test_conductor_apply import approved as approved
from tests.unit.automation.test_conductor_fill import origin as origin
from tests.unit.automation.test_conductor_fill import page
from tests.unit.automation.test_conductor_fill import song as song
from tests.unit.automation.test_release_fill_batches import preview
from tests.unit.providers.test_musicbrainz_performance_roles import (
    _ARTIST,
    _OTHER,
    _SECOND_ARTIST,
    _conductor,
    _work,
    cache_performance,
)

from beatneat.application import uat_seed
from beatneat.application.mutation_plan import deserialize_mutation_manifest
from beatneat.application.uat_seed import _RECORDING_ID
from beatneat.audio import synthetic_media
from beatneat.automation.browser_review.apply_preview import PreviewPaths, _project
from beatneat.automation.service import AutomationService
from beatneat.db.artist_name_repository import ArtistNameAuthorityStore
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import IdentificationCandidateModel
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.domain.artist_names import artist_spelling_key
from beatneat.domain.conductor import ConductorPlan


def _second_work(*attributes):
    other = _work(*attributes)
    other["work"]["id"] = _OTHER
    return other


def test_exact_tag_approvals_explain_why_they_cannot_identify_a_conductor(tmp_path, monkeypatch):
    from tests.unit.automation.test_conductor_fill_reads import _no_media

    from beatneat.application import conductor
    from beatneat.automation import release_fill

    seed = uat_seed.seed_synthetic_uat(tmp_path / "beatneat-uat-exact-conductor")
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings({"fill_missing_conductor": True})
        approval = service.approve_values(
            seed.source_path, album="A chosen album", evidence_note="Read from the disc"
        )
        candidate = approval["candidate_id"]
        reviewed = service.preview_review_apply(seed.source_path, candidate)
        (row,) = reviewed["conductors"]
        assert row["conflict"] == "exact_values" and row["value"] is None
        assert "exact tag values" in row["reason"]
        receipt = service.execute_review_apply(
            seed.source_path,
            candidate,
            confirmation_id=reviewed["confirmation_id"],
            source_removal_confirmation_id=reviewed["source_removal_confirmation_id"],
        )
        path = Path(receipt["target_path"])
        assert "TPE3" not in ID3(path)
        with monkeypatch.context() as patch:
            patch.setattr(conductor, "read_conductor", _no_media)
            patch.setattr(release_fill, "_require_readable_song", _no_media)
            report = preview(service, whole_library=True)
            assert report["conductor_counts"]["conflict"] == 1
            assert report["needs_research_count"] == report["write_count"] == 0
            assert page(service, report, "left_out")["reason"] == row["reason"]
        service.undo_review_apply(receipt["operation_id"])
        again = preview(service, whole_library=True)
        assert again["conductor_counts"]["conflict"] == 0


@pytest.mark.parametrize(
    ("disc", "track", "year", "ready"),
    [("1/1", "2/2", "2026", False), (None, "1/2", None, False), (None, "1/2", "2026", True)],
)
def test_only_a_proved_single_disc_can_explain_a_missing_disc_tag(
    tmp_path, monkeypatch, disc, track, year, ready
):
    def writer(path):
        path.write_bytes(synthetic_media.mpeg_frames(layer=3))
        tags = ID3()
        tags.add(TIT2(encoding=1, text=["Synthetic Source"]))
        tags.add(TPE1(encoding=1, text=["Synthetic Orchestra"]))
        tags.add(TALB(encoding=1, text=[ALBUM]))
        tags.add(TRCK(encoding=1, text=[track]))
        if disc:
            tags.add(TPOS(encoding=1, text=[disc]))
        if year:
            tags.add(TDRC(encoding=1, text=[year]))
        tags.save(path, v2_version=3)

    store = IdentificationWorkRepository.store_provider_result

    def names_only(self, **kwargs):
        if kwargs["result_kind"] == "fingerprint_match":
            kwargs["payload"] = {"score": 0.97, "recording_ids": []}
        return store(self, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(IdentificationWorkRepository, "store_provider_result", names_only)
        patch.setitem(uat_seed._SYNTHETIC_WRITERS, "mp3", writer)
        seed = uat_seed.seed_synthetic_uat(tmp_path / "beatneat-uat-single-disc")
    with closing(AutomationService.open(seed.app_paths)) as service:
        with service.session_factory.begin() as session:
            candidate = session.get(IdentificationCandidateModel, seed.candidate_id)
            candidate.release_disc_number, candidate.release_disc_total = 1, 1
            candidate.release_track_number, candidate.release_track_total = 1, 2
            cache_performance(
                ProviderCacheRepository(session), _RECORDING_ID, now=datetime.now(UTC)
            )
        service.approve(seed.source_path, seed.candidate_id, decision_origin="full_auto")
        path = Path(_execute(service, seed, _preview(service, seed))["target_path"])
        before = path.read_bytes()
        edition = release()
        edition["date"] = "2026-01-01"
        first, second = edition["media"]
        first["tracks"][0]["position"] = 2
        first["tracks"].insert(0, second["tracks"][0])
        first["track-count"] = 2
        edition["media"] = [first]
        cache_release(service, edition)
        service.update_settings({"fill_missing_conductor": True})
        report = preview(service, whole_library=True)
        counts = report["conductor_counts"]
        assert counts["conflict"] == 0
        if ready:
            assert counts["full_auto"] == report["write_count"] == 1
            assert page(service, report, "changes")["conductor"]["proof"] == "position"
        else:
            assert counts["unproven"] == 1
            assert counts["full_auto"] == report["write_count"] == 0
            assert "confirmation_id" not in report
            row = page(service, report, "left_out")
            assert row["conductor"]["approval"] == "unproven"
            assert row["reason"] == "Full Auto found the work, but not exactly this recording."
        assert path.read_bytes() == before


def test_fill_explains_two_links_to_the_same_conductor(song):
    service, _, selection, save = song
    save(relations=[_work(), _conductor(), _conductor()])
    report = preview(service, **selection)
    assert report["conductor_counts"]["conflict"] == 1 and not report["write_count"]
    row = page(service, report, "left_out")
    assert "same conductor more than once" in row["reason"]
    assert row["conductor"]["conflict"] == "duplicate_conductor"


def test_fill_distinguishes_a_medley_from_two_works_and_from_a_partial_credit(song):
    service, path, selection, save = song
    original = path.read_bytes()
    second = _conductor(artist={"id": _SECOND_ARTIST, "name": "Ola Brook", "type": "Person"})
    for relations, code, words in (
        ([_work(), _conductor(), second], "conductors", "two conductors"),
        ([_work(), _second_work(), _conductor()], "works", "two linked works"),
        ([_work(), _second_work("medley"), _conductor()], "medley", "a medley"),
        ([_work("partial"), _conductor()], "partial", "only part of the recording"),
        ([_work(), _conductor(attributes=["partial"])], "partial", "only part of the recording"),
        (
            [
                {**_work(), "begin": "1977-01-01", "end": "1977-01-10"},
                _conductor(begin="1977-01-03", end="1977-01-05"),
            ],
            "partial",
            "only part of the recording",
        ),
        ([_work(), _conductor(attributes=["guest"])], "qualified", "guest"),
    ):
        save(relations=relations)
        report = preview(service, **selection)
        assert report["conductor_counts"]["conflict"] == 1
        assert not report["write_count"] and "confirmation_id" not in report
        row = page(service, report, "left_out")
        assert words in row["reason"].lower()
        assert row["conductor"]["conflict"] == code
        assert row["conductor"]["value"] is None
        assert row["conductor"]["recording_id"] == _RECORDING_ID
        assert path.read_bytes() == original


def test_a_custom_conductor_field_is_named_and_preserved_in_fill(song):
    service, path, selection, save = song
    save()
    tags = ID3(path)
    tags.add(TXXX(encoding=1, desc="CONDUCTOR", text=["Ola Brook"]))
    tags.save(path)
    service.scan(roots=[path.parent])
    original = path.read_bytes()
    report = preview(service, **selection)
    assert not report["write_count"]
    row = page(service, report, "left_out")
    assert "already has a conductor in another field (TXXX:CONDUCTOR)" in row["reason"]
    assert "Ola Brook" not in row["reason"]
    assert path.read_bytes() == original


def test_review_and_browser_show_the_library_spelling_conflict_in_the_manifest(approved):
    service, seed = approved
    service.update_settings({"fill_missing_conductor": True})
    with service.session_factory.begin() as session:
        cache_performance(ProviderCacheRepository(session), _RECORDING_ID, now=datetime.now(UTC))
    store = ArtistNameAuthorityStore(service.session_factory)
    for spelling in ("Mira Dahl", "Mira von Dahl"):
        store.record(
            [(artist_spelling_key(spelling), spelling, "musicbrainz", _ARTIST, None)],
            operation_id="a" * 32,
        )
    previewed = _preview(service, seed)
    (row,) = previewed["conductors"]
    assert row["status"] == "conflict" and not row["value"]
    assert "two spellings in your library" in row["reason"].lower()
    (raw,) = previewed["confirmation_manifests"]
    manifest = deserialize_mutation_manifest(json.dumps(raw, sort_keys=True, separators=(",", ":")))
    assert manifest.managed_values.conductor.reason == row["reason"]
    browser = _project(manifest, PreviewPaths((seed.source_path.parent,), full_paths=False), "song")
    assert row["reason"] in browser["conductor_note"]
    assert all(tag["field"] != "Conductor" for tag in browser["tags"])


def test_specific_reasons_cannot_authorize_writes_or_replace_an_unproven_recording():
    prior = ConductorPlan("conflict").document()
    assert "conflict" not in prior
    assert ConductorPlan.from_document(prior).document() == prior
    for invalid in (
        {"conflict": "unrecognized"},
        {"conflict": "medley", "status": "needs_research"},
        {"conflict": "medley", "approval": "unproven"},
        {"conflict": "medley", "value": "Mira Dahl"},
        {"conflict": "medley", "unknown": 1},
    ):
        with pytest.raises(ValueError):
            ConductorPlan.from_document({**prior, **invalid})
