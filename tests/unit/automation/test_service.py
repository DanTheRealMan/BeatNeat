import base64
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path, PurePosixPath
from threading import Barrier, Event, get_ident
from types import SimpleNamespace
from typing import Any, Literal

import pytest
from mutagen.id3 import ID3, TALB, TDRC, TIT2
from PIL import Image
from sqlalchemy import select
from tests.retry_clock import clock_with_sleep
from tests.unit.automation.plex_path_cases import plex_path_cases

import beatneat.application.artwork_mutation as artwork_mutation_module
import beatneat.automation.service as automation_module
from beatneat.application import volume_reachability
from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.application.identification_service import IdentificationOutcome
from beatneat.application.library_processing import LibraryProcessingProgress
from beatneat.application.plex_integration import (
    PlexIntegrationError,
    PlexMetadataComparison,
    PlexTrack,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.id3_reader import inspect_mp3
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import (
    IdentificationCandidateModel,
    InventoryRecordModel,
    ProviderArtistAliasModel,
)
from beatneat.db.repositories import InventoryRepository, normalize_path
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.settings_repository import (
    PlexVerificationRepository,
    UserSettingsRepository,
    plex_configuration_digest,
    plex_configuration_signature,
)
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.domain.identification import CandidateProposal
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage


class _PortablePlexPathMapper:
    """Test the service contract with real temporary paths on every runner platform."""

    def __init__(self, source_root: str, plex_root: str) -> None:
        self._source_root = Path(source_root).resolve()
        self._plex_root = PurePosixPath(plex_root)

    def to_plex(self, source: Path | str) -> str:
        relative = Path(source).resolve().relative_to(self._source_root)
        return str(self._plex_root.joinpath(*relative.parts))


_ONE_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def test_plex_mutation_coordinator_enforces_one_shared_ceiling() -> None:
    coordinator = automation_module._PlexMutationCoordinator(maximum_parallel=2)
    release = Event()

    def mutation() -> str:
        assert release.wait(timeout=5.0)
        return "accepted"

    with ThreadPoolExecutor(max_workers=6) as executor:
        futures = [executor.submit(coordinator.run, mutation) for _ in range(6)]
        deadline = time.monotonic() + 5.0
        while coordinator.snapshot()["active_mutations"] != 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        snapshot_while_blocked = coordinator.snapshot()
        release.set()
        assert [future.result(timeout=5.0) for future in futures] == ["accepted"] * 6

    snapshot = coordinator.snapshot()
    assert snapshot_while_blocked["active_mutations"] == 2
    assert snapshot["configured_ceiling"] == 2
    assert snapshot["peak_active_mutations"] == 2
    assert snapshot["mutation_count"] == 6
    assert snapshot["success_count"] == 6


def test_plex_mutation_coordinator_backs_off_only_for_transient_service_pressure() -> None:
    coordinator = automation_module._PlexMutationCoordinator(
        maximum_parallel=8,
        recovery_successes=3,
        cooldown_seconds=0.0,
    )

    def reject(message: str) -> None:
        raise PlexIntegrationError(message)

    with pytest.raises(PlexIntegrationError, match="503"):
        coordinator.run(reject, "Plex rejected the request with HTTP 503.")
    reduced = coordinator.snapshot()
    assert reduced["current_limit"] == 4
    assert reduced["transient_failure_count"] == 1
    assert reduced["throttle_reduction_count"] == 1

    for _ in range(3):
        coordinator.run(lambda: None)
    recovered = coordinator.snapshot()
    assert recovered["current_limit"] == 5
    assert recovered["recovery_increase_count"] == 1
    assert recovered["transient_failure_streak"] == 0

    with pytest.raises(PlexIntegrationError, match="400"):
        coordinator.run(reject, "Plex rejected the request with HTTP 400.")
    non_transient = coordinator.snapshot()
    assert non_transient["current_limit"] == 5
    assert non_transient["transient_failure_count"] == 1
    assert non_transient["failure_count"] == 2


def test_headless_artwork_scaling_uses_pillow_without_qt_thread_affinity() -> None:
    source = Image.new("RGB", (20, 10), "#336699")
    encoded = BytesIO()
    source.save(encoded, format="JPEG", quality=92)

    artwork = automation_module._embedded_artwork(encoded.getvalue(), "image/jpeg", 5)

    with Image.open(BytesIO(artwork.data)) as decoded:
        decoded.load()
        assert decoded.width == 5
        assert decoded.height in {2, 3}
    assert artwork.mime_type == "image/jpeg"
    assert not hasattr(automation_module, "QImage")


def test_provider_cooldown_remaining_selects_only_the_requested_open_provider() -> None:
    statuses: list[dict[str, object]] = [
        {
            "provider": "MusicBrainz",
            "state": "open",
            "cooldown_remaining_seconds": 12.5,
        },
        {
            "provider": "musicbrainz",
            "state": "closed",
            "cooldown_remaining_seconds": 99.0,
        },
        {
            "provider": "Discogs",
            "state": "open",
            "cooldown_remaining_seconds": 45.0,
        },
    ]

    assert (
        automation_module._provider_cooldown_remaining(
            statuses,
            provider="MusicBrainz",
        )
        == 12.5
    )


def test_trusted_local_plex_fast_path_requires_complete_original_release_evidence(
    tmp_path: Path,
) -> None:
    source = tmp_path / "Pavlov's Dog - Lost in America.mp3"
    source.write_bytes(b"source-bound media")
    source_stat = source.stat()
    record = SimpleNamespace(
        path=source,
        status="ok",
        metadata_state="read",
        audio_integrity_state="pass",
        audio_integrity_version=automation_module.AUDIT_VERSION,
        size_bytes=source_stat.st_size,
        modified_time_ns=source_stat.st_mtime_ns,
        review_state="not_ready",
        title="Lost in America",
        artist="Pavlov's Dog",
        album="Lost in America",
        album_artist="Pavlov's Dog",
        track_number=2,
        track_total=10,
        disc_number=1,
        disc_total=1,
        date="1990-01-01",
        genre="Progressive Rock",
        composer="David Surkamp",
        producer="Pavlov's Dog",
        publisher="Telectro",
        artwork_count=1,
        duration_seconds=237.0,
    )
    candidate = SimpleNamespace(
        title="Lost in America",
        artist="Pavlov's Dog",
        album="Lost in America",
        provider="musicbrainz-deep-research",
        provider_recording_id="recording-1",
        provider_release_id="release-1",
        release_group_id="release-group-1",
        confidence_score=0.97,
        recording_confidence_score=0.97,
        release_confidence_score=0.49,
        release_date="1990",
        original_release_date="1990",
        query_summary=(
            "Deep Research completed original-album verification v18; precision-guards policy v1"
            " with canonical chronology."
        ),
    )

    assert automation_module._full_auto_can_use_trusted_local_plex_fast_path(record, candidate)
    assert not automation_module._full_auto_can_use_trusted_local_plex_fast_path(record, None)
    candidate.album = "Different Album"
    assert not automation_module._full_auto_can_use_trusted_local_plex_fast_path(record, candidate)
    candidate.album = "Lost in America"
    record.album = "The Very Best of Pavlov's Dog"
    assert not automation_module._full_auto_can_use_trusted_local_plex_fast_path(record, candidate)
    record.album = "Lost in America"
    record.album_artist = "Various Artists"
    assert not automation_module._full_auto_can_use_trusted_local_plex_fast_path(record, candidate)
    record.album_artist = "Pavlov's Dog"
    record.publisher = None
    assert not automation_module._full_auto_can_use_trusted_local_plex_fast_path(record, candidate)
    record.publisher = "Telectro"
    record.review_state = "required"
    assert not automation_module._full_auto_can_use_trusted_local_plex_fast_path(record, candidate)


def test_full_auto_canonical_release_accepts_cross_catalog_duration_variance() -> None:
    candidate = SimpleNamespace(
        album="On the Border",
        provider="musicbrainz-deep-research",
        provider_recording_id="recording-1",
        provider_release_id="release-1",
        release_group_id="release-group-1",
        confidence_score=0.849,
        recording_confidence_score=0.849,
        release_confidence_score=0.49,
        release_date="1974-03-22",
        original_release_date="1974-03-22",
        query_summary=(
            "Deep Research completed original-album verification v18; precision-guards policy v1"
            ", plus independent "
            "structured catalog evidence. Human review remains required."
        ),
    )

    assert automation_module._full_auto_candidate_has_canonical_original_release(
        candidate,
        current_album="The Very Best Of",
        current_date="2003-10-21",
    )
    candidate.query_summary = candidate.query_summary.replace(
        "verification v18; precision-guards policy v1", "verification v15"
    )
    assert not automation_module._full_auto_candidate_has_canonical_original_release(
        candidate,
        current_album="The Very Best Of",
        current_date="2003-10-21",
    )


def test_full_auto_cross_catalog_group_rejects_materially_later_album() -> None:
    candidate = SimpleNamespace(
        album="Caught Up",
        provider="musicbrainz-deep-research",
        provider_recording_id="recording-1",
        provider_release_id=None,
        release_group_id="release-group-1",
        confidence_score=0.99,
        recording_confidence_score=0.99,
        release_confidence_score=0.48,
        release_date="1974",
        original_release_date="1974",
        query_summary=(
            "Deep Research completed original-album verification v18; precision-guards policy v1"
            ", plus independent "
            "structured catalog evidence. Human review remains required."
        ),
    )

    assert not automation_module._full_auto_candidate_has_canonical_original_release(
        candidate,
        current_album="The Great Rock & Roll Time Machine Volume 3",
        current_date="1965-03-02",
    )


def test_full_auto_accepts_primary_album_with_incomplete_regional_release_fields() -> None:
    candidate = SimpleNamespace(
        album="Bridge Over Troubled Water",
        provider="musicbrainz-deep-research",
        provider_recording_id="recording-1",
        provider_release_id="release-1",
        release_group_id="release-group-1",
        confidence_score=0.973,
        recording_confidence_score=0.973,
        release_confidence_score=0.37,
        release_date="1970-01-26",
        original_release_date="1970-01-26",
        query_summary=(
            "Deep Research completed original-album verification v18; precision-guards policy v1"
            ", canonical primary Album "
            "release context. Human review remains required."
        ),
    )

    assert automation_module._full_auto_candidate_has_canonical_original_release(
        candidate,
        current_album="Simon and Garfunkel's Greatest Hits",
        current_date="1972",
    )
    assert automation_module._full_auto_candidate_has_canonical_original_release(
        candidate,
        current_album="Opaque Folder Album",
        current_album_artist="Various Artists",
        current_date="1972",
    )
    assert not automation_module._full_auto_candidate_has_canonical_original_release(
        candidate,
        current_album="Opaque Artist Album",
        current_album_artist="Simon & Garfunkel",
        current_date="1972",
    )
    candidate.original_release_date = "1988"
    assert not automation_module._full_auto_candidate_has_canonical_original_release(
        candidate,
        current_album="Simon and Garfunkel's Greatest Hits",
        current_date="1972",
    )


def test_full_auto_web_album_must_predate_context_and_not_be_a_collection() -> None:
    candidate = SimpleNamespace(
        album="News of the World",
        provider="musicbrainz-deep-research",
        provider_recording_id="recording-1",
        provider_release_id=None,
        release_group_id="release-group-1",
        confidence_score=0.978,
        recording_confidence_score=0.978,
        release_confidence_score=0.48,
        release_date="1977-10-28",
        original_release_date="1977-10-28",
        query_summary=(
            "Deep Research completed original-album verification v18; precision-guards policy v1"
            ", plus independent "
            "structured catalog evidence and exact MusicBrainz artist-album classification. "
            "structured originating studio album relationship. Human review remains required."
        ),
    )

    assert automation_module._full_auto_candidate_has_canonical_original_release(
        candidate,
        current_album="A Knight's Tale: Music From the Motion Picture",
        current_date="2004-12-13",
    )
    candidate.original_release_date = "2005-01-01"
    # One year of regional tolerance after a various-artists collection ...
    assert automation_module._full_auto_candidate_has_canonical_original_release(
        candidate,
        current_album="A Knight's Tale",
        current_album_artist="Various Artists",
        current_date="2004-12-13",
    )
    # ... but a soundtrack that came first is the song's original release (0.7.19).
    assert not automation_module._full_auto_candidate_has_canonical_original_release(
        candidate,
        current_album="A Knight's Tale: Music From the Motion Picture",
        current_date="2004-12-13",
    )
    candidate.original_release_date = "2008-01-01"
    assert not automation_module._full_auto_candidate_has_canonical_original_release(
        candidate,
        current_album="A Knight's Tale: Music From the Motion Picture",
        current_date="2004-12-13",
    )
    candidate.original_release_date = "1985-01-01"
    candidate.album = "10 From 6"
    assert not automation_module._full_auto_candidate_has_canonical_original_release(
        candidate,
        current_album="Wayne's World 2: Music From the Motion Picture",
        current_date="1993-12-14",
    )
    candidate.album = "News of the World"
    candidate.original_release_date = "1977-10-28"
    candidate.recording_confidence_score = 0.969
    assert not automation_module._full_auto_candidate_has_canonical_original_release(
        candidate,
        current_album="A Knight's Tale: Music From the Motion Picture",
        current_date="2004-12-13",
    )
    candidate.recording_confidence_score = 0.978
    candidate.query_summary = (
        "Deep Research completed original-album verification v18; precision-guards policy v1"
        ", plus independent structured "
        "catalog evidence. Human review remains required."
    )
    assert not automation_module._full_auto_candidate_has_canonical_original_release(
        candidate,
        current_album="A Knight's Tale: Music From the Motion Picture",
        current_date="2004-12-13",
    )
    candidate.query_summary = (
        "Deep Research completed original-album verification v18; precision-guards policy v1"
        ", plus exact MusicBrainz "
        "artist-album classification. Human review remains required."
    )
    assert not automation_module._full_auto_candidate_has_canonical_original_release(
        candidate,
        current_album="A Knight's Tale: Music From the Motion Picture",
        current_date="2004-12-13",
    )


def test_full_auto_independent_album_proof_repairs_only_contextual_release() -> None:
    candidate = SimpleNamespace(
        album="Original Album",
        provider="musicbrainz-deep-research",
        provider_recording_id="recording-1",
        provider_release_id=None,
        release_group_id=None,
        confidence_score=0.98,
        recording_confidence_score=0.98,
        release_confidence_score=0.48,
        release_date="1975-02-01",
        original_release_date="1975-02-01",
        query_summary=(
            "Deep Research completed original-album verification v18; precision-guards policy v1"
            ", plus independent "
            "structured catalog original-album proof: structured originating studio album "
            "relationship. Human review remains required."
        ),
    )

    assert automation_module._full_auto_candidate_has_canonical_original_release(
        candidate,
        current_album="Various Artists",
        current_album_artist="Various Artists",
        current_date="2001",
    )
    assert automation_module._full_auto_candidate_has_canonical_original_release(
        candidate,
        current_album="Opaque Folder Album",
        current_album_artist="Various Artists",
        current_date="2001",
    )
    assert not automation_module._full_auto_candidate_has_canonical_original_release(
        candidate,
        current_album="Existing Artist Album",
        current_album_artist="Example Artist",
        current_date="1974",
    )


def test_full_auto_artwork_authority_excludes_contextual_and_broad_web_sources() -> None:
    for provider in (
        "coverartarchive",
        "itunes",
        "deezer",
        "discogs",
        "fanarttv",
        "theaudiodb",
        "lastfm",
    ):
        assert automation_module._full_auto_artwork_has_original_release_authority(provider)
    for provider in ("local", "plex", "brave", "unknown"):
        assert not automation_module._full_auto_artwork_has_original_release_authority(provider)


def test_full_auto_ambiguous_gold_album_requires_fresh_release_context() -> None:
    item = SimpleNamespace(current_album="Gold", current_album_artist="Earth, Wind & Fire")

    assert automation_module._full_auto_current_album_is_contextual(item)


def test_full_auto_eta_uses_phase_and_remaining_outcome_mix() -> None:
    estimator = automation_module._FullAutoEtaEstimator()
    estimator.record_preparation(count=10, elapsed_seconds=100.0)
    estimator.record_decision("no_change", 2.0)
    estimator.record_decision("write", 10.0)
    estimator.record_decision("source_recovery", 0.5)

    estimate = estimator.estimate(
        remaining_preparation_count=4,
        remaining_mix={"write": 2, "no_change": 3, "source_recovery": 5},
    )

    assert estimate["eta_seconds"] == 40
    assert estimate["eta_phase"] == "preparation"
    assert estimate["eta_mix"]["write"] == 2
    assert estimate["eta_mix"]["source_recovery"] == 5


@pytest.mark.parametrize(
    "mix", ["no_change", "source_recovery", "unresolved_after_complete_research"]
)
def test_full_auto_eta_does_not_project_cheap_prefix_onto_unknown_work(mix):
    estimator = automation_module._FullAutoEtaEstimator()
    estimator.record_preparation(count=64, elapsed_seconds=80)
    estimator.record_decision(mix, 0.02)
    estimate = estimator.estimate(remaining_preparation_count=0, remaining_mix={"unknown": 63})
    assert estimate["eta_seconds"] is None
    assert estimate["eta_confidence"] == "calibrating"
    assert estimate["eta_unmeasured_mix"] == ["unknown"]


def test_full_auto_eta_unknown_work_uses_observed_write_rate_not_cheap_average():
    estimator = automation_module._FullAutoEtaEstimator()
    for _ in range(20):
        estimator.record_decision("source_recovery", 0.01)
    estimator.record_decision("write", 10)
    estimate = estimator.estimate(remaining_preparation_count=0, remaining_mix={"unknown": 5})
    assert estimate["eta_seconds"] == 50
    assert estimate["eta_confidence"] == "provisional"


@pytest.mark.parametrize(
    "remaining_preparation,remaining_mix", [(5, {"write": 5}), (0, {"no_change": 5})]
)
def test_full_auto_eta_unmeasured_phase_or_named_mix_is_not_zero(
    remaining_preparation, remaining_mix
):
    estimator = automation_module._FullAutoEtaEstimator()
    estimator.record_decision("write", 10)
    assert (
        estimator.estimate(
            remaining_preparation_count=remaining_preparation, remaining_mix=remaining_mix
        )["eta_seconds"]
        is None
    )


def test_full_auto_eta_completed_scope_is_zero_without_calibration():
    estimate = automation_module._FullAutoEtaEstimator().estimate(
        remaining_preparation_count=0, remaining_mix={"unknown": 0}
    )
    assert estimate["eta_seconds"] == 0
    assert estimate["eta_confidence"] == "measured"


def test_exact_plex_catalog_matches_bind_only_requested_physical_paths() -> None:
    tracks = (
        PlexTrack(
            rating_key="42",
            file_path="/music/Artist/Track.mp3",
            title="Wrong Plex title is irrelevant",
            artist="Various Artists",
            album_artist="Various Artists",
            album="Compilation",
            date=None,
            has_artwork=False,
            file_paths=("/music/Artist/Track.mp3", "/music/alternate.mp3"),
        ),
        PlexTrack(
            rating_key="43",
            file_path="/music/unrequested.mp3",
            title="Unrequested",
            artist=None,
            album=None,
            date=None,
            has_artwork=False,
        ),
    )

    matches = automation_module._exact_plex_catalog_matches(("/music/Artist/Track.mp3",), tracks)

    assert len(matches) == 1
    assert matches[0].rating_key == "42"
    assert matches[0].matched_path == "/music/Artist/Track.mp3"
    assert matches[0].match_strategy == "catalog_exact_path"


def test_large_plex_comparison_uses_indexed_path_queries_before_catalog_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "plex-catalog-bulk"))
    paths = [tmp_path / f"track-{index:03}.mp3" for index in range(64)]
    records = [
        SimpleNamespace(
            path=path,
            title=f"Track {index}",
            artist=f"Artist {index}",
            album_artist=None,
            album=f"Album {index}",
            date="2000",
            year=2000,
            artwork_count=0,
            status="ok",
        )
        for index, path in enumerate(paths)
    ]
    tracks = tuple(
        PlexTrack(
            rating_key=str(index),
            file_path=f"/music/{path.name}",
            title=record.title,
            artist=record.artist,
            album=record.album,
            date="2000",
            has_artwork=False,
        )
        for index, (path, record) in enumerate(zip(paths, records, strict=True))
    )

    class IndexedPathClient:
        catalog_calls = 0
        targeted_calls = 0

        def list_tracks(self, _key: str, **kwargs: object) -> tuple[PlexTrack, ...]:
            self.catalog_calls += 1
            pytest.fail("Exact Plex paths must be queried before paging the full catalog.")

        def list_tracks_for_paths(self, *_args: object, **kwargs: object) -> tuple[PlexTrack, ...]:
            self.targeted_calls += 1
            assert kwargs["allow_catalog_fallback"] is True
            assert set(kwargs["path_titles"]) == {f"/music/{path.name}" for path in paths}
            return tracks

        def compare(self, **values: object) -> PlexMetadataComparison:
            track = values["track"]
            assert isinstance(track, PlexTrack)
            return PlexMetadataComparison(
                source_path=str(values["source_path"]),
                plex_path=str(values["plex_path"]),
                rating_key=track.rating_key,
                status="synchronized",
                differences={},
            )

    client = IndexedPathClient()
    settings = UserSettings(
        plex_enabled=True,
        plex_credential_ref="keyring:synthetic",
        plex_library_key="1",
        plex_windows_root=str(tmp_path),
        plex_server_root="/music",
    )
    mapper = SimpleNamespace(to_plex=lambda path: f"/music/{Path(path).name}")
    monkeypatch.setattr(service, "_inventory_records", lambda *_args, **_kwargs: records)
    monkeypatch.setattr(
        service,
        "_provider_backed_artist_aliases",
        lambda *_a, **_k: pytest.fail(
            "An exact-Artist Plex comparison must not resolve provider aliases."
        ),
    )
    monkeypatch.setattr(
        service,
        "_plex_artwork_equivalence",
        lambda *_args, **_kwargs: pytest.fail(
            "A metadata-only Plex comparison must not fingerprint artwork."
        ),
    )
    monkeypatch.setattr(
        service,
        "_configured_plex",
        lambda **_kwargs: (settings, client, mapper),
    )
    try:
        result = service.compare_plex(
            paths,
            verify_artwork_content=False,
            allow_artist_aliases=False,
        )
    finally:
        service.close()

    assert result["counts"]["synchronized"] == 64
    assert result["lookup_performance"]["catalog_path_queries"] == 0
    assert result["lookup_performance"]["catalog_identities_indexed"] == 0
    assert result["lookup_performance"]["indexed_path_queries"] == 64
    assert client.catalog_calls == 0
    assert client.targeted_calls == 1


def test_very_large_plex_comparison_uses_one_catalog_pass_instead_of_path_probes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "plex-adaptive-catalog"))
    count = automation_module._PLEX_INDEXED_PATH_BULK_LIMIT + 1
    paths = [tmp_path / f"track-{index:04}.mp3" for index in range(count)]
    records = [
        SimpleNamespace(
            path=path,
            title=f"Track {index}",
            artist=f"Artist {index}",
            album_artist=None,
            album=f"Album {index}",
            date="2000",
            year=2000,
            artwork_count=0,
            status="ok",
        )
        for index, path in enumerate(paths)
    ]
    tracks = tuple(
        PlexTrack(
            rating_key=str(index),
            file_path=f"/music/{path.name}",
            title=record.title,
            artist=record.artist,
            album=record.album,
            date="2000",
            has_artwork=False,
        )
        for index, (path, record) in enumerate(zip(paths, records, strict=True))
    )

    class CatalogClient:
        catalog_calls = 0
        targeted_calls = 0

        def list_tracks(self, _key: str, **kwargs: object) -> tuple[PlexTrack, ...]:
            self.catalog_calls += 1
            assert kwargs["wanted_paths"] is None  # retain identities beyond this part
            return tracks

        def list_tracks_for_paths(self, *_args: object, **_kwargs: object) -> tuple[PlexTrack, ...]:
            self.targeted_calls += 1
            pytest.fail("A very large unresolved set must use one catalog pass.")

        def compare(self, **values: object) -> PlexMetadataComparison:
            track = values["track"]
            assert isinstance(track, PlexTrack)
            return PlexMetadataComparison(
                source_path=str(values["source_path"]),
                plex_path=str(values["plex_path"]),
                rating_key=track.rating_key,
                status="synchronized",
                differences={},
            )

    client = CatalogClient()
    settings = UserSettings(
        plex_enabled=True,
        plex_credential_ref="keyring:synthetic",
        plex_library_key="1",
        plex_windows_root=str(tmp_path),
        plex_server_root="/music",
    )
    mapper = SimpleNamespace(to_plex=lambda path: f"/music/{Path(path).name}")
    monkeypatch.setattr(service, "_inventory_records", lambda *_args, **_kwargs: records)
    monkeypatch.setattr(
        service,
        "_provider_backed_artist_aliases",
        lambda *_a, **_k: pytest.fail(
            "Exact Plex Artist values must not query provider alias history."
        ),
    )
    monkeypatch.setattr(
        service,
        "_plex_artwork_equivalence",
        lambda *_args, **_kwargs: pytest.fail(
            "A metadata-only Plex comparison must not fingerprint artwork."
        ),
    )
    monkeypatch.setattr(
        service,
        "_configured_plex",
        lambda **_kwargs: (settings, client, mapper),
    )
    try:
        result = service.compare_plex(paths, verify_artwork_content=False)
    finally:
        service.close()

    assert result["counts"]["synchronized"] == count
    assert result["lookup_performance"]["catalog_path_queries"] == count
    assert result["lookup_performance"]["catalog_identities_indexed"] == count
    assert result["lookup_performance"]["indexed_path_queries"] == 0
    assert result["artwork_performance"]["skipped"] is True
    assert client.catalog_calls == 1
    assert client.targeted_calls == 0


def test_large_indexed_plex_lookup_caches_selected_paths_for_the_next_comparison(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "plex-catalog-prefetch"))
    paths = [tmp_path / f"track-{index:03}.mp3" for index in range(128)]
    records = {
        path: SimpleNamespace(
            path=path,
            title=f"Track {index}",
            artist=f"Artist {index}",
            album_artist=None,
            album=f"Album {index}",
            date="2000",
            year=2000,
            artwork_count=0,
            status="ok",
        )
        for index, path in enumerate(paths)
    }
    tracks = tuple(
        PlexTrack(
            rating_key=str(index),
            file_path=f"/music/{path.name}",
            title=records[path].title,
            artist=records[path].artist,
            album=records[path].album,
            date="2000",
            has_artwork=False,
        )
        for index, path in enumerate(paths)
    )

    class IndexedCachingClient:
        def __init__(self) -> None:
            self.catalog_calls = 0
            self.targeted_calls = 0
            self.rating_key_calls = 0

        def list_tracks(self, _key: str, **kwargs: object) -> tuple[PlexTrack, ...]:
            self.catalog_calls += 1
            pytest.fail("Resolved exact paths must not require a catalog scan.")

        def list_tracks_by_rating_keys(
            self, rating_keys: list[str], *, is_cancelled: object = None
        ) -> tuple[PlexTrack, ...]:
            self.rating_key_calls += 1
            wanted = set(rating_keys)
            return tuple(track for track in tracks if track.rating_key in wanted)

        def list_tracks_for_paths(self, *_args: object, **kwargs: object) -> tuple[PlexTrack, ...]:
            self.targeted_calls += 1
            wanted = set(kwargs["path_titles"])
            return tuple(track for track in tracks if track.file_path in wanted)

        def compare(self, **values: object) -> PlexMetadataComparison:
            track = values["track"]
            assert isinstance(track, PlexTrack)
            return PlexMetadataComparison(
                source_path=str(values["source_path"]),
                plex_path=str(values["plex_path"]),
                rating_key=track.rating_key,
                status="synchronized",
                differences={},
            )

    client = IndexedCachingClient()
    settings = UserSettings(
        plex_enabled=True,
        plex_credential_ref="keyring:synthetic",
        plex_library_key="1",
        plex_windows_root=str(tmp_path),
        plex_server_root="/music",
    )
    mapper = SimpleNamespace(to_plex=lambda path: f"/music/{Path(path).name}")
    monkeypatch.setattr(
        service,
        "_inventory_records",
        lambda selected, **_kwargs: [records[Path(path)] for path in selected],
    )
    monkeypatch.setattr(service, "_provider_backed_artist_aliases", lambda *_a, **_k: ())
    monkeypatch.setattr(
        service,
        "_configured_plex",
        lambda **_kwargs: (settings, client, mapper),
    )
    try:
        first = service.compare_plex(paths[:64])
        second = service.compare_plex(paths[:64])
    finally:
        service.close()

    assert first["counts"]["synchronized"] == 64
    assert second["counts"]["synchronized"] == 64
    assert client.catalog_calls == 0
    assert client.targeted_calls == 1
    assert client.rating_key_calls == 1
    assert first["lookup_performance"]["indexed_path_queries"] == 64
    assert first["lookup_performance"]["catalog_identities_indexed"] == 0
    assert second["lookup_performance"]["persistent_identity_hits"] == 64


class _FakePlexClient:
    def __init__(self, track: PlexTrack) -> None:
        self.track = track
        self.scanned: list[tuple[str, str]] = []
        self.full_scans: list[str] = []
        self.refreshed: list[str] = []
        self.artwork_updates: list[tuple[str, bytes, str]] = []
        self.updated: list[tuple[str, str, dict[str, str]]] = []
        self.lookup_calls = 0
        self.catalog_fallback_values: list[bool] = []

    def list_tracks(
        self,
        _library_key: str,
        *,
        wanted_paths: set[str] | None = None,
        is_cancelled: object = None,
    ) -> tuple[PlexTrack, ...]:
        assert wanted_paths is not None
        return (self.track,)

    def list_tracks_for_paths(
        self,
        _library_key: str,
        *,
        path_titles: object,
        is_cancelled: object = None,
        progress: object = None,
        allow_catalog_fallback: bool = True,
        distinct_file: object = None,
    ) -> tuple[PlexTrack, ...]:
        assert path_titles
        assert isinstance(allow_catalog_fallback, bool)
        self.catalog_fallback_values.append(allow_catalog_fallback)
        self.lookup_calls += 1
        if callable(progress):
            progress(1, 1, "exact_path")
        return (self.track,)

    def status(self) -> dict[str, str]:
        return {"status": "ready"}

    def compare(self, **_values: object) -> PlexMetadataComparison:
        return PlexMetadataComparison(
            source_path=str(_values["source_path"]),
            plex_path=str(_values["plex_path"]),
            rating_key=self.track.rating_key,
            status="different",
            differences={"album": ("original album", "old plex album")},
        )

    def scan_directory(self, library_key: str, directory: str) -> None:
        self.scanned.append((library_key, directory))

    def scan_library(self, library_key: str) -> None:
        self.full_scans.append(library_key)

    def library_is_scanning(self, _library_key: str) -> bool:
        return False

    def refresh_item(self, rating_key: str) -> None:
        self.refreshed.append(rating_key)

    def set_item_artwork(self, rating_key: str, data: bytes, mime_type: str) -> None:
        self.artwork_updates.append((rating_key, data, mime_type))

    def clear_track_metadata(self, library_key: str, rating_key: str, *, fields: list[str]) -> None:
        self.updated.append((library_key, rating_key, {field: "" for field in fields}))

    def update_track_metadata(
        self, library_key: str, rating_key: str, *, values: dict[str, str]
    ) -> None:
        self.updated.append((library_key, rating_key, values))


def test_plex_artist_enrichment_refreshes_each_verified_artist_once() -> None:
    fake = _FakePlexClient(
        PlexTrack(
            rating_key="42",
            file_path="/music/Track.mp3",
            title="Track",
            artist="Artist",
            album="Album",
            date="1982",
            has_artwork=True,
            album_artist="Artist",
            artist_rating_key="artist-7",
        )
    )
    first = str(Path("C:/Music/Artist/Album/01 Track.mp3"))
    second = str(Path("C:/Music/Artist/Album/02 Track.mp3"))
    unsafe = str(Path("C:/Music/Wrong/Album/03 Track.mp3"))
    comparison: dict[str, object] = {
        "items": [
            {
                "source_path": first,
                "status": "synchronized",
                "differences": {},
                "artist_rating_key": "artist-7",
            },
            {
                "source_path": second,
                "status": "different",
                "differences": {"artwork": ("present", "missing")},
                "artist_rating_key": "artist-7",
            },
            {
                "source_path": unsafe,
                "status": "different",
                "differences": {"album_artist": ("Correct", "Wrong")},
                "artist_rating_key": "artist-wrong",
            },
        ]
    }
    tracker = automation_module._PlexProgressTracker(total=1, callback=None)
    failures: list[dict[str, str]] = []

    service = object.__new__(AutomationService)
    service._plex_mutation_coordinator = automation_module._PlexMutationCoordinator()
    accepted, skipped = service._refresh_plex_artist_metadata(  # type: ignore[arg-type]
        fake,
        comparison,
        requested_paths={first, second, unsafe},
        is_cancelled=None,
        tracker=tracker,
        failed_items=failures,
    )

    assert accepted == 1
    assert skipped == 1
    assert fake.refreshed == ["artist-7"]
    assert failures == []


def test_plex_active_scan_poll_uses_two_second_progress_heartbeat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class ScanClient:
        def __init__(self) -> None:
            self.calls = 0

        def library_is_scanning(self, _library_key: str) -> bool:
            self.calls += 1
            return self.calls == 1

    client = ScanClient()
    sleeps: list[float] = []
    monkeypatch.setattr(automation_module, "time", clock_with_sleep(sleeps.append))
    tracker = automation_module._PlexProgressTracker(total=1, callback=None)

    settled = AutomationService._wait_for_plex_scan(  # type: ignore[arg-type]
        client,
        "music",
        is_cancelled=None,
        tracker=tracker,
    )

    assert settled
    assert client.calls == 2
    assert sleeps == [2.0]
    assert [event["stage"] for event in tracker.events] == ["scanning", "scanning"]


def test_capability_catalog_covers_every_desktop_function_group(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    try:
        catalog = service.capabilities()
    finally:
        service.close()

    groups = {item["group"] for item in catalog["operations"]}
    assert groups == {
        "artwork",
        "duplicates",
        "history",
        "library",
        "maintenance",
        "media servers",
        # 0.7.78: operation runs (operations.runs.*).
        "operations",
        "plex",
        "review",
        "settings",
        "system",
    }
    operations = {item["name"]: item for item in catalog["operations"]}
    assert operations["review.apply.execute"]["confirmation"] == "manifest_id"
    assert operations["artwork.embed.execute"]["confirmation"] == "artwork_plan_id"
    assert operations["duplicates.recycle.execute"]["confirmation"] == "preview_id"
    assert operations["duplicates.auto_deduplicate.execute"]["confirmation"] == "preview_id"
    assert operations["maintenance.backups.clear"]["confirmation"] == "preview_id"
    clear_summary = operations["maintenance.backups.clear"]["summary"]
    assert "operation ID that Activity records" in clear_summary
    assert operations["library.process"]["uses_network"] is True
    refresh = operations["media_servers.refresh"]
    assert refresh["uses_network"] is True
    assert refresh["controls_server"] is True
    assert refresh["mutates_media"] is False
    assert operations["library.provider_retries.status"]["mutates_media"] is False
    assert operations["library.provider_retries.run_due"]["uses_network"] is True
    assert operations["library.source_recovery.review"]["mutates_media"] is False
    assert "never restores" in operations["library.source_recovery.review"]["summary"].lower()
    assert operations["library.full_auto.preview"]["confirmation"] == "preview_id"
    assert operations["library.full_auto.execute"]["mutates_media"] is True
    assert operations["library.full_auto.item_undo.execute"]["confirmation"] == "preview_id"
    assert operations["history.recovery_attention"]["mutates_media"] is False
    assert "projection" in operations["history.recovery_attention"]["summary"].lower()
    assert operations["history.recovery_attention.reconcile"]["mutates_media"] is False
    assert operations["history.recovery_attention.reconcile"]["mutates_database"] is True
    assert "without writing media" in (
        operations["history.recovery_attention.reconcile"]["summary"].lower()
    )
    assert "exact requested inventory paths" in operations["library.process"]["summary"]
    assert "eta are desktop presentation only" in operations["library.process"]["summary"].lower()
    assert operations["review.approve_all"]["mutates_media"] is False
    assert "filename-identity conflicts" in operations["review.approve_all"]["summary"]
    assert operations["review.proposal_quality.audit"]["mutates_media"] is False
    assert operations["review.proposal_quality.recheck"]["uses_network"] is True
    assert "song length" in operations["review.proposal_quality.recheck"]["summary"].lower()
    assert operations["library.inventory.list"]["mutates_media"] is False
    assert "reconciles" in operations["library.pipeline.summary"]["summary"].lower()
    assert operations["library.delete.execute"]["confirmation"] == "preview_id"
    assert operations["library.delete.execute"]["mutates_media"] is True
    assert "rescan" in operations["library.scan"]["summary"].lower()
    assert (
        "scan alone does not prove integrity"
        in operations["library.integrity_audit"]["summary"].lower()
    )
    assert "original album release date" in operations["library.deep_research"]["summary"].lower()
    assert "compilation-only results remain unresolved" in (
        operations["library.deep_research"]["summary"].lower()
    )
    assert operations["review.original_albums.recheck"]["uses_network"] is True
    assert operations["library.rename.execute"]["confirmation"] == "preview_id"
    assert operations["library.rename.execute"]["mutates_media"] is True
    assert "media bytes" in operations["library.rename.execute"]["summary"].lower()
    assert operations["library.rename.undo"]["confirmation"] == "operation_id"
    assert operations["plex.sync.execute"]["confirmation"] == "preview_id"
    assert operations["plex.sync.execute"]["uses_network"] is True
    sync_summary = operations["plex.sync.execute"]["summary"]
    assert "Discovery and folder sync stay within the requested folders." in sync_summary
    assert "scans only the affected source and target directories" in sync_summary
    assert "full-section fallback" not in sync_summary
    assert "preflight" in operations["plex.sync.preview"]["summary"].lower()
    assert operations["plex.folder_sync.execute"]["confirmation"] == "preview_id"
    assert "saved library root" in operations["plex.folder_sync.preview"]["summary"].lower()
    assert "eta" in operations["plex.sync.execute"]["summary"].lower()
    assert (
        "flat formats keep the current folder"
        in operations["library.rename.preview"]["summary"].lower()
    )
    assert (
        "flat naming keeps the current folder"
        in operations["review.apply.preview"]["summary"].lower()
    )
    assert "album date" in operations["review.apply.preview"]["summary"].lower()
    assert (
        "occupied destination skips only the rename"
        in operations["review.apply.preview"]["summary"].lower()
    )
    assert "deep-search original-album editions" in operations["artwork.discover"]["summary"]
    desktop_only = {item["name"]: item for item in catalog["desktop_only_interactions"]}
    assert "settings.library_data.move" not in operations
    assert "exclusive startup lock" in desktop_only["settings.library_data.move"]["reason"]
    setup = desktop_only["setup.first_run"]
    assert "built-in" in setup["summary"] and "Connect account" in setup["summary"]
    assert "setup.first_run" not in operations
    for word in ("Windows", "Settings", "fpcalc", "ffmpeg", "settings.update", "confirm"):
        assert word in setup["reason"]
    assert "settings.search_navigation" in desktop_only
    assert "library.audio.open_default_player" in desktop_only
    assert "review.current_artwork.open_viewer" in desktop_only
    assert "review.selection.atomic_refresh" in desktop_only
    assert "serialized Apply" in desktop_only["review.selection.atomic_refresh"]["summary"]
    assert "review.artwork_search.cancel" in desktop_only
    assert "plex.sync.cancel" in desktop_only
    assert "library.background_task_queue" in desktop_only
    assert "library.process.restart_checkpoint" in desktop_only
    assert "library.full_auto.operator_controls" in desktop_only
    assert all(
        "server host" in item["reason"].lower() or "calling client" in item["reason"].lower()
        for item in desktop_only.values()
    )


def test_library_delete_preview_execute_is_recoverable_and_durable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    service.update_settings({"local_removal_destination": "windows_recycle_bin"})
    source = tmp_path / "Music" / "track.m4a"
    source.parent.mkdir()
    source.write_bytes(b"synthetic-audio-container")
    identity = source.stat()
    with service.session_factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=source,
            size_bytes=identity.st_size,
            modified_time_ns=identity.st_mtime_ns,
            status="ok",
        )

    recycled: list[Path] = []

    def recycle(raw_path: str) -> None:
        path = Path(raw_path)
        recycled.append(path)
        path.unlink()

    monkeypatch.setattr("beatneat.application.duplicate_recycle.send2trash", recycle)
    preview = service.preview_library_delete([source])
    result = service.execute_library_delete(
        [source], confirmation_id=str(preview["confirmation_id"])
    )

    assert preview["file_count"] == 1
    assert preview["total_bytes"] == identity.st_size
    assert result["completed_count"] == 1
    assert result["failed_count"] == 0
    assert recycled == [source]
    assert not source.exists()
    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(source)
    assert record is not None and record.status == "unavailable"
    history = service.history(limit=20)
    assert any(
        event["transaction_kind"] == "library_delete" and event["event_type"] == "COMPLETED"
        for event in history["duplicate_recovery"]
    )
    service.close()


def test_local_removal_batch_requires_current_destinations_and_restores_after_reopen(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    paths = AppPaths.from_base(tmp_path / "app")
    recovery = tmp_path / "recovery"
    recovery.mkdir()
    audio = [tmp_path / name for name in ("one.mp3", "two.mp3")]
    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.send2trash",
        lambda _path: pytest.fail("Managed recovery called the Recycle Bin"),
    )
    with closing(AutomationService.open(paths)) as service:
        with service.session_factory.begin() as session:
            for path in audio:
                path.write_bytes(path.name.encode())
                identity = path.stat()
                InventoryRepository(session).upsert_discovered_file(
                    path=path,
                    size_bytes=identity.st_size,
                    modified_time_ns=identity.st_mtime_ns,
                    status="ok",
                )
        with pytest.raises(ValueError, match="Choose a recovery folder"):
            service.preview_library_delete(audio)
        assert all(path.is_file() for path in audio)
        service.update_settings({"backup_directory": str(recovery)})
        preview = service.preview_library_delete(audio)
        assert preview["removal_destinations"] == {str(path): "managed_recovery" for path in audio}
        assert preview["recovery_capacity"]["allowed"]
        service.update_settings({"local_removal_destination": "windows_recycle_bin"})
        with pytest.raises(ValueError, match="current exact preview"):
            service.execute_library_delete(audio, confirmation_id=preview["confirmation_id"])
        assert all(path.is_file() for path in audio)
        service.update_settings({"local_removal_destination": "managed_recovery"})
        result = service.execute_library_delete(audio, confirmation_id=preview["confirmation_id"])
        assert result["completed_count"] == 2
        assert all(not path.exists() for path in audio)
        run_id = result["run_id"]

    with closing(AutomationService.open(paths)) as service:
        restore = service.preview_recovery_restore(run_ids=[run_id])
        service.execute_recovery_restore(
            run_ids=[run_id], confirmation_id=restore["confirmation_id"]
        )
    assert [path.read_bytes() for path in audio] == [path.name.encode() for path in audio]


def test_interrupted_managed_removal_keeps_a_verified_history_undo(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from beatneat.application.duplicate_recycle import recover_managed_removals

    paths = AppPaths.from_base(tmp_path / "app")
    recovery = tmp_path / "recovery"
    recovery.mkdir()
    source = tmp_path / "source.mp3"
    source.write_bytes(b"original-synthetic-audio")
    identity = source.stat()
    original_append = DuplicateRecoveryEventStore.append

    def interrupt(store: DuplicateRecoveryEventStore, **values: Any) -> Any:
        if values["transaction_kind"] == "library_delete" and values["event_type"] == "COMPLETED":
            assert not source.exists()
            raise KeyboardInterrupt
        return original_append(store, **values)

    with closing(AutomationService.open(paths)) as service:
        with service.session_factory.begin() as session:
            InventoryRepository(session).upsert_discovered_file(
                path=source,
                size_bytes=identity.st_size,
                modified_time_ns=identity.st_mtime_ns,
                status="ok",
            )
        service.update_settings({"backup_directory": str(recovery)})
        preview = service.preview_library_delete([source])
        with monkeypatch.context() as patch:
            patch.setattr(DuplicateRecoveryEventStore, "append", interrupt)
            with pytest.raises(KeyboardInterrupt):
                service.execute_library_delete([source], confirmation_id=preview["confirmation_id"])
        (event,) = DuplicateRecoveryEventStore(
            service.session_factory
        ).interrupted_managed_removals()
        operation_id = event.operation_id

    with closing(AutomationService.open(paths)) as service:
        recover_managed_removals(service.session_factory)
        plan = service.preview_recovery_restore(operation_ids=[operation_id])
        service.execute_recovery_restore(
            operation_ids=[operation_id], confirmation_id=plan["confirmation_id"]
        )
    assert source.read_bytes() == b"original-synthetic-audio"


def test_library_removal_previews_backs_up_and_recycles_its_orphaned_sidecar(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-companion-removal")
    source = seeded.source_path
    sidecar = source.with_suffix(".lrc")
    lyrics = b"[00:01.12]Synthetic lyrics"
    sidecar.write_bytes(lyrics)
    live_audio = source.parent / "Another song.opus"
    live_audio.write_bytes(b"other audio stays")
    album_art = source.parent / "Folder.jpg"
    album_art.write_bytes(b"shared artist picture")
    recovery = tmp_path / "backups"
    recovery.mkdir()
    recycled: list[Path] = []

    def recycle(value: str) -> None:
        path = Path(value)
        recycled.append(path)
        path.unlink()

    monkeypatch.setattr("beatneat.application.duplicate_recycle.send2trash", recycle)
    monkeypatch.setattr("beatneat.application.companion_removal.send2trash", recycle)
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {
                "backup_directory": str(recovery),
                "local_removal_destination": "windows_recycle_bin",
            }
        )
        preview = service.preview_library_delete([source])
        assert [item["path"] for item in preview["companions"]] == [str(sidecar)]
        assert preview["companions"][0]["expected_tracks"] == [str(source)]
        receipt = service.execute_library_delete(
            [source], confirmation_id=preview["confirmation_id"]
        )
        assert not sidecar.exists() and not source.exists()
        assert album_art.read_bytes() == b"shared artist picture"
        assert live_audio.read_bytes() == b"other audio stays"
        assert receipt["companion_failed"] == []
        companion = receipt["companion_completed"][0]
        assert recycled == [source, Path(companion["recycle_stage"])]
        assert Path(companion["backup_path"]).read_bytes() == lyrics
        history = service.history(limit=20)["duplicate_recovery"]
        events = [item for item in history if item["operation_id"] == companion["operation_id"]]
        assert {item["event_type"] for item in events} == {"STARTED", "COMPLETED"}
        service.restore_duplicate(companion["operation_id"])
        assert sidecar.read_bytes() == lyrics
    finally:
        service.close()


@pytest.mark.parametrize("change", ["companion_bytes", "intake_folder", "intake_above"])
def test_new_or_changed_companion_requires_a_fresh_removal_preview(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    change: str,
) -> None:
    # intake_above: a folder above the library becomes the Intake folder after the preview.
    workspace = tmp_path / "Incoming" if change == "intake_above" else tmp_path
    workspace.mkdir(exist_ok=True)
    seeded = seed_synthetic_uat(workspace / "mp3-cleaner-uat-stale-companion-removal")
    source = seeded.source_path
    sidecar = source.with_suffix(".lrc")
    sidecar.write_bytes(b"[00:01.12]Original lyrics")
    cover = source.with_name("Folder.jpg")
    cover.write_bytes(b"Synthetic shared cover")
    service = AutomationService.open(seeded.app_paths)
    recovery = tmp_path / "backups"
    recovery.mkdir()
    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.send2trash",
        lambda _value: pytest.fail("A stale companion must stop the entire removal."),
    )
    monkeypatch.setattr(
        "beatneat.application.companion_removal.send2trash",
        lambda _value: pytest.fail("A stale companion must not be recycled."),
    )
    try:
        service.update_settings({"backup_directory": str(recovery)})
        if change == "intake_above":
            service.update_settings({"intake_folders": [str(tmp_path / "other")]})
        preview = service.preview_library_delete([source])
        assert {Path(item["path"]) for item in preview["companions"]} == {sidecar, cover}
        if change in {"intake_folder", "intake_above"}:
            service.update_settings(
                {"intake_folders": [str(workspace if change == "intake_above" else source.parent)]}
            )
            fresh = service.preview_library_delete([source])
            assert [Path(item["path"]) for item in fresh["companions"]] == [sidecar]
            assert "intake_note" not in fresh
        else:
            sidecar.write_bytes(b"[00:01.12]Newly changed lyrics")
        lyrics = sidecar.read_bytes()
        with pytest.raises(ValueError, match="confirmation does not match"):
            service.execute_library_delete([source], confirmation_id=preview["confirmation_id"])
        assert source.exists()
        assert sidecar.read_bytes() == lyrics
        assert cover.read_bytes() == b"Synthetic shared cover"
    finally:
        service.close()


def test_network_orphan_and_audio_restore_together_from_their_verified_copies(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-companion-network-recovery")
    source = seeded.source_path
    original_audio = source.read_bytes()
    sidecar = source.with_suffix(".lrc")
    lyrics = b"[00:01.12]Synthetic network lyrics"
    sidecar.write_bytes(lyrics)
    recovery = tmp_path / "backups"
    recovery.mkdir()

    def simulated_share(path: Path) -> bool:
        return path.is_relative_to(source.parent)

    monkeypatch.setattr(automation_module, "is_network_path", simulated_share)
    monkeypatch.setattr("beatneat.application.duplicate_recycle.is_network_path", simulated_share)
    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.send2trash",
        lambda _path: pytest.fail("A simulated share must use managed recovery."),
    )
    monkeypatch.setattr(
        "beatneat.application.companion_removal.send2trash",
        lambda _path: pytest.fail("A simulated share must use managed companion recovery."),
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings({"backup_directory": str(recovery)})
        preview = service.preview_library_delete([source])
        assert preview["companions"][0]["destination"] == "managed_recovery"
        result = service.execute_library_delete(
            [source], confirmation_id=preview["confirmation_id"]
        )
        assert not source.exists() and not sidecar.exists()
        assert result["companion_failed"] == []
        companion = result["companion_completed"][0]
        assert Path(companion["recovery_path"]).read_bytes() == lyrics

        restore = service.preview_recovery_restore(run_ids=[result["run_id"]])
        restored = service.execute_recovery_restore(
            run_ids=[result["run_id"]], confirmation_id=restore["confirmation_id"]
        )
        assert restored["restored_count"] == 2
        assert source.read_bytes() == original_audio and sidecar.read_bytes() == lyrics
    finally:
        service.close()


def test_restart_finds_the_verified_copy_of_an_interrupted_network_companion(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from beatneat.application import companion_removal
    from beatneat.application.transaction_recovery import recover_media_transactions

    class Interrupted(BaseException):
        pass

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-interrupted-network-companion")
    source = seeded.source_path
    original_audio = source.read_bytes()
    companion = source.with_suffix(".lrc")
    companion.write_bytes(b"synthetic network lyrics")
    recovery = tmp_path / "backups"
    recovery.mkdir()
    remove_verified = companion_removal._remove_verified_source

    def simulated_share(path: Path) -> bool:
        return path.is_relative_to(source.parent)

    def interrupt_after_retirement(*args: Any, **kwargs: Any) -> None:
        remove_verified(*args, **kwargs)
        raise Interrupted()

    monkeypatch.setattr(automation_module, "is_network_path", simulated_share)
    monkeypatch.setattr(companion_removal.duplicate_recycle, "is_network_path", simulated_share)
    monkeypatch.setattr(companion_removal, "_remove_verified_source", interrupt_after_retirement)
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings({"backup_directory": str(recovery)})
        preview = service.preview_library_delete([source])
        with pytest.raises(Interrupted):
            service.execute_library_delete([source], confirmation_id=preview["confirmation_id"])
        assert not source.exists() and not companion.exists()

        journal = DuplicateRecoveryEventStore(service.session_factory)
        pending = journal.interrupted_companions()
        with monkeypatch.context() as away:  # 0.8.67: a start without the drive judges nothing
            away.setattr(volume_reachability, "volume_answers", lambda *_a, **_kw: False)
            recover_media_transactions(service.session_factory)
        assert len(pending) == 1 and journal.interrupted_companions() == pending

        restarted = recover_media_transactions(service.session_factory)
        assert restarted.companion_removals_examined == 1
        completed = next(
            event["payload"]["details"]
            for event in service.history()["duplicate_recovery"]
            if event["event_type"] == "COMPLETED"
            and event["payload"]["source_path"] == str(companion)
        )
        assert Path(completed["recovery_path"]).read_bytes() == b"synthetic network lyrics"
        run = [completed["library_delete_run_id"]]
        restore = service.preview_recovery_restore(run_ids=run)
        restored = service.execute_recovery_restore(
            run_ids=run, confirmation_id=restore["confirmation_id"]
        )
        assert restored["restored_count"] == 2
        assert source.read_bytes() == original_audio
        assert companion.read_bytes() == b"synthetic network lyrics"
    finally:
        service.close()


def test_missing_companion_backup_capacity_leaves_the_orphan_in_place(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-companion-capacity")
    source = seeded.source_path
    sidecar = source.with_suffix(".lrc")
    sidecar.write_bytes(b"Preserve this companion")
    recovery = tmp_path / "backups"
    recovery.mkdir()
    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.send2trash",
        lambda path: Path(path).unlink(),
    )
    monkeypatch.setattr(
        "beatneat.application.companion_removal.send2trash",
        lambda _path: pytest.fail("No companion can be recycled without a verified backup."),
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {
                "backup_directory": str(recovery),
                "recovery_limit_mode": "disk_space",
                "recovery_max_bytes": 1,
                "local_removal_destination": "windows_recycle_bin",
            }
        )
        preview = service.preview_library_delete([source])
        assert preview["companion_refusal"]
        result = service.execute_library_delete(
            [source], confirmation_id=preview["confirmation_id"]
        )
        assert result["companion_completed"] == []
        assert result["companion_failed"] == [
            {"path": str(sidecar), "message": preview["companion_refusal"]}
        ]
        assert not source.exists() and sidecar.read_bytes() == b"Preserve this companion"
    finally:
        service.close()


def test_restart_restores_a_verified_local_companion_from_its_interrupted_stage(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from beatneat.application.transaction_recovery import recover_media_transactions

    class Interrupted(BaseException):
        pass

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-interrupted-companion-recycle")
    source = seeded.source_path
    sidecar = source.with_suffix(".lrc")
    sidecar.write_bytes(b"preserved orphan")
    recovery = tmp_path / "backups"
    recovery.mkdir()

    def interrupt_at_bin(_path: str) -> None:
        raise Interrupted()

    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.send2trash",
        lambda path: Path(path).unlink(),
    )
    monkeypatch.setattr("beatneat.application.companion_removal.send2trash", interrupt_at_bin)
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {
                "backup_directory": str(recovery),
                "local_removal_destination": "windows_recycle_bin",
            }
        )
        preview = service.preview_library_delete([source])
        with pytest.raises(Interrupted):
            service.execute_library_delete([source], confirmation_id=preview["confirmation_id"])
        assert not source.exists() and not sidecar.exists()

        reread = recover_media_transactions(service.session_factory)
        assert reread.companion_removals_examined == 1
        assert sidecar.read_bytes() == b"preserved orphan"
        again = recover_media_transactions(service.session_factory)
        assert again.companion_removals_examined == 0
    finally:
        service.close()


def test_plex_sync_preview_binds_sources_and_execute_records_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-plex-sync")
    service = AutomationService.open(seeded.app_paths)
    plex_path = f"/music/{seeded.source_path.name}"
    fake = _FakePlexClient(
        PlexTrack(
            rating_key="42",
            file_path=plex_path,
            title="Old title",
            artist="Old artist",
            album="Old Plex Album",
            date="1999",
            has_artwork=False,
        )
    )
    monkeypatch.setattr(automation_module, "PlexPathMapper", _PortablePlexPathMapper)
    monkeypatch.setattr(service, "_plex_client", lambda _settings, **_kwargs: fake)
    monkeypatch.setattr(automation_module, "time", clock_with_sleep())
    try:
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_library_key": "1",
                "plex_windows_root": str(seeded.source_path.parent),
                "plex_server_root": "/music",
                # 0.7.90 (part A): the Various Artists tag below is written straight to the
                # database, decided by nobody; scope all files it as 0.7.89 did.
                "plex_various_artists_split_repair_scope": "all",
            }
        )
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            assert inventory is not None
            inventory.album_artist = "Various Artists"
        preview_progress: list[tuple[int, int, str]] = []
        preview = service.preview_plex_sync(
            [seeded.source_path],
            progress=lambda completed, total, message: preview_progress.append(
                (completed, total, message)
            ),
        )
        progress: list[tuple[int, int, str]] = []
        result = service.execute_plex_sync(
            [seeded.source_path],
            confirmation_id=str(preview["confirmation_id"]),
            progress=lambda completed, total, message: progress.append((completed, total, message)),
        )
        history = service.history(limit=20)
    finally:
        service.close()

    assert result["status"] == "accepted"
    assert preview["preview"]["scan_required"] is False
    assert preview["preview"]["target_directories"] == []
    assert fake.scanned == []
    # 0.7.89 (plex_various_artists_tag_authority enforce): the seeded file's album artist is
    # Various Artists, so Plex files it under Various Artists (before: its track artist).
    assert fake.updated == 2 * [
        (
            "1",
            "42",
            {
                "album_artist": "Various Artists",
                "album": "Synthetic Source Album",
            },
        )
    ]
    assert progress
    assert preview_progress
    assert any("Queried 1/1 indexed paths" in message for _, _, message in preview_progress)
    assert all(
        "ETA 0s" not in message
        for completed, total, message in preview_progress
        if completed < total
    )
    assert progress[-1][0] == progress[-1][1]
    assert any("ETA" in message and "Verifying" in message for _, _, message in progress)
    assert result["metadata_update_count"] == 2
    assert result["metadata_retry_count"] == 1
    assert result["targeted_scan_count"] == 0
    assert result["library_scan_fallback_count"] == 0
    assert result["plex_mutation_concurrency"]["shared_process_scope"] is True
    assert result["plex_mutation_concurrency"]["configured_ceiling"] == 8
    assert result["plex_mutation_concurrency"]["mutation_count"] >= 2
    assert all(event["stage"] != "scanning" for event in result["progress_events"])
    assert result["progress_event_count"] == len(result["progress_events"])
    assert result["progress_events"][-1]["stage"] == "completed"
    # One preview and two bounded verification windows. No post-move upload pass.
    assert fake.lookup_calls == 11
    plex_activity = [item for item in history["activity"] if item["operation_kind"] == "plex_sync"]
    assert [item["event_type"] for item in plex_activity] == ["COMPLETED", "STARTED"]


def test_plex_sync_missing_tracks_are_discovered_after_scan_and_updated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-plex-discovery")
    service = AutomationService.open(seeded.app_paths)
    track = PlexTrack(
        rating_key="42",
        file_path=f"/music/{seeded.source_path.name}",
        title="Old title",
        artist="Old artist",
        album="Old album",
        date="1999",
        has_artwork=False,
    )

    class DiscoveringPlexClient(_FakePlexClient):
        discovered = False

        def list_tracks_for_paths(self, *_args: object, **_kwargs: object) -> tuple[PlexTrack, ...]:
            self.catalog_fallback_values.append(bool(_kwargs.get("allow_catalog_fallback", True)))
            return (self.track,) if self.discovered else ()

        def compare(self, **values: object) -> PlexMetadataComparison:
            candidate = values.get("track")
            if not isinstance(candidate, PlexTrack):
                return PlexMetadataComparison(
                    source_path=str(values["source_path"]),
                    plex_path=str(values["plex_path"]),
                    rating_key=None,
                    status="not_in_plex",
                    differences={},
                )
            if self.updated:
                return PlexMetadataComparison(
                    source_path=str(values["source_path"]),
                    plex_path=str(values["plex_path"]),
                    rating_key=self.track.rating_key,
                    status="synchronized",
                    differences={},
                )
            return super().compare(**values)

        def scan_directory(self, library_key: str, directory: str) -> None:
            super().scan_directory(library_key, directory)
            self.discovered = True

    fake = DiscoveringPlexClient(track)
    monkeypatch.setattr(automation_module, "PlexPathMapper", _PortablePlexPathMapper)
    monkeypatch.setattr(service, "_plex_client", lambda _settings, **_kwargs: fake)
    monkeypatch.setattr(automation_module, "time", clock_with_sleep())
    try:
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_library_key": "1",
                "plex_windows_root": str(seeded.source_path.parent),
                "plex_server_root": "/music",
            }
        )
        preview = service.preview_plex_sync(
            [seeded.source_path], scan_roots=[seeded.source_path.parent]
        )
        assert preview["preview"]["comparisons"][0]["status"] == "not_in_plex"
        result = service.execute_plex_sync(
            [seeded.source_path],
            confirmation_id=str(preview["confirmation_id"]),
            scan_roots=[seeded.source_path.parent],
        )
    finally:
        service.close()

    assert result["status"] == "accepted"
    assert result["attention_count"] == 0
    assert result["metadata_update_count"] == 1
    assert fake.scanned == [("1", "/music")]
    assert fake.full_scans == []
    assert fake.catalog_fallback_values[0] is False


def test_plex_sync_implicitly_scans_only_the_unmatched_track_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-plex-narrow-scan")
    service = AutomationService.open(seeded.app_paths)

    class MissingPlexClient(_FakePlexClient):
        def list_tracks_for_paths(self, *_args: object, **_kwargs: object) -> tuple[PlexTrack, ...]:
            self.catalog_fallback_values.append(bool(_kwargs.get("allow_catalog_fallback", True)))
            return ()

        def compare(self, **values: object) -> PlexMetadataComparison:
            return PlexMetadataComparison(
                source_path=str(values["source_path"]),
                plex_path=str(values["plex_path"]),
                rating_key=None,
                status="not_in_plex",
                differences={},
            )

    fake = MissingPlexClient(
        PlexTrack(
            rating_key="unused",
            file_path="/music/unused.mp3",
            title="Unused",
            artist="Unused",
            album="Unused",
            date=None,
            has_artwork=False,
        )
    )
    monkeypatch.setattr(automation_module, "PlexPathMapper", _PortablePlexPathMapper)
    monkeypatch.setattr(service, "_plex_client", lambda _settings, **_kwargs: fake)
    try:
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_library_key": "1",
                "plex_windows_root": str(tmp_path),
                "plex_server_root": "/music",
            }
        )
        preview = service.preview_plex_sync([seeded.source_path])
    finally:
        service.close()

    expected_root = seeded.source_path.parent.absolute()
    assert preview["preview"]["scan_roots"] == [str(expected_root)]
    assert preview["preview"]["target_directories"] == [
        _PortablePlexPathMapper(str(tmp_path), "/music").to_plex(expected_root)
    ]
    assert preview["preview"]["comparisons"][0]["status"] == "not_in_plex"


def test_plex_sync_falls_back_to_one_library_scan_when_targeted_scan_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-plex-scan-fallback")
    service = AutomationService.open(seeded.app_paths)
    track = PlexTrack(
        rating_key="42",
        file_path=f"/music/{seeded.source_path.name}",
        title="Old title",
        artist="Old artist",
        album="Old album",
        date="1999",
        has_artwork=False,
    )

    class FallbackPlexClient(_FakePlexClient):
        discovered = False

        def list_tracks_for_paths(self, *_args: object, **_kwargs: object) -> tuple[PlexTrack, ...]:
            return (self.track,) if self.discovered else ()

        def compare(self, **values: object) -> PlexMetadataComparison:
            candidate = values.get("track")
            if not isinstance(candidate, PlexTrack):
                return PlexMetadataComparison(
                    source_path=str(values["source_path"]),
                    plex_path=str(values["plex_path"]),
                    rating_key=None,
                    status="not_in_plex",
                    differences={},
                )
            if self.updated:
                return PlexMetadataComparison(
                    source_path=str(values["source_path"]),
                    plex_path=str(values["plex_path"]),
                    rating_key=self.track.rating_key,
                    status="synchronized",
                    differences={},
                )
            return super().compare(**values)

        def scan_directory(self, library_key: str, directory: str) -> None:
            self.scanned.append((library_key, directory))
            raise PlexIntegrationError("synthetic targeted scan rejection")

        def scan_library(self, library_key: str) -> None:
            super().scan_library(library_key)
            self.discovered = True

    fake = FallbackPlexClient(track)
    monkeypatch.setattr(automation_module, "PlexPathMapper", _PortablePlexPathMapper)
    monkeypatch.setattr(service, "_plex_client", lambda _settings, **_kwargs: fake)
    monkeypatch.setattr(automation_module, "time", clock_with_sleep())
    try:
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_library_key": "1",
                "plex_windows_root": str(seeded.source_path.parent),
                "plex_server_root": "/music",
            }
        )
        preview = service.preview_plex_sync([seeded.source_path])
        result = service.execute_plex_sync(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
    finally:
        service.close()

    assert result["status"] == "accepted"
    assert result["attention_count"] == 0
    assert result["targeted_scan_count"] == 0
    assert result["library_scan_fallback_count"] == 1
    assert fake.scanned == [("1", "/music")]
    assert fake.full_scans == ["1"]
    assert any(
        event["stage"] == "scanning" and "full music-library scan" in event["message"]
        for event in result["progress_events"]
    )


def test_plex_sync_escalates_when_an_accepted_targeted_scan_does_not_discover_track(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-plex-accepted-but-incomplete")
    service = AutomationService.open(seeded.app_paths)
    track = PlexTrack(
        rating_key="42",
        file_path=f"/music/{seeded.source_path.name}",
        title="Old title",
        artist="Old artist",
        album="Old album",
        date="1999",
        has_artwork=False,
    )

    class EventuallyIndexedPlexClient(_FakePlexClient):
        def list_tracks_for_paths(self, *_args: object, **_kwargs: object) -> tuple[PlexTrack, ...]:
            return (self.track,) if self.full_scans else ()

        def compare(self, **values: object) -> PlexMetadataComparison:
            candidate = values.get("track")
            if not isinstance(candidate, PlexTrack):
                return PlexMetadataComparison(
                    source_path=str(values["source_path"]),
                    plex_path=str(values["plex_path"]),
                    rating_key=None,
                    status="not_in_plex",
                    differences={},
                )
            if self.updated:
                return PlexMetadataComparison(
                    source_path=str(values["source_path"]),
                    plex_path=str(values["plex_path"]),
                    rating_key=self.track.rating_key,
                    status="synchronized",
                    differences={},
                )
            return super().compare(**values)

    fake = EventuallyIndexedPlexClient(track)
    monkeypatch.setattr(automation_module, "PlexPathMapper", _PortablePlexPathMapper)
    monkeypatch.setattr(service, "_plex_client", lambda _settings, **_kwargs: fake)
    monkeypatch.setattr(automation_module, "time", clock_with_sleep())
    try:
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_library_key": "1",
                "plex_windows_root": str(seeded.source_path.parent),
                "plex_server_root": "/music",
            }
        )
        preview = service.preview_plex_sync([seeded.source_path])
        result = service.execute_plex_sync(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
    finally:
        service.close()

    assert result["attention_count"] == 0
    assert result["library_scan_fallback_count"] == 1
    assert fake.scanned == [("1", "/music")]
    assert fake.full_scans == ["1"]
    assert result["metadata_update_count"] == 1
    assert any(
        "targeted refresh did not resolve" in event["message"].casefold()
        for event in result["progress_events"]
    )


def test_plex_sync_polls_until_accepted_updates_are_visible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-plex-eventual-consistency")
    service = AutomationService.open(seeded.app_paths)
    track = PlexTrack(
        rating_key="42",
        file_path=f"/music/{seeded.source_path.name}",
        title="Old title",
        artist="Old artist",
        album="Old album",
        date="1999",
        has_artwork=False,
    )

    class EventuallyConsistentPlexClient(_FakePlexClient):
        verification_reads = 0

        def compare(self, **values: object) -> PlexMetadataComparison:
            if self.updated:
                self.verification_reads += 1
                if self.verification_reads >= 3:
                    return PlexMetadataComparison(
                        source_path=str(values["source_path"]),
                        plex_path=str(values["plex_path"]),
                        rating_key=self.track.rating_key,
                        status="synchronized",
                        differences={},
                    )
            return super().compare(**values)

    fake = EventuallyConsistentPlexClient(track)
    monkeypatch.setattr(automation_module, "PlexPathMapper", _PortablePlexPathMapper)
    monkeypatch.setattr(service, "_plex_client", lambda _settings, **_kwargs: fake)
    monkeypatch.setattr(automation_module, "time", clock_with_sleep())
    try:
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_library_key": "1",
                "plex_windows_root": str(seeded.source_path.parent),
                "plex_server_root": "/music",
            }
        )
        preview = service.preview_plex_sync([seeded.source_path])
        result = service.execute_plex_sync(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
    finally:
        service.close()

    assert result["attention_count"] == 0
    assert fake.verification_reads >= 3
    assert any(
        "waiting for plex" in event["message"].casefold() for event in result["progress_events"]
    )


def test_plex_sync_retries_only_residual_metadata_once_after_publication_polling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-plex-residual-metadata")
    service = AutomationService.open(seeded.app_paths)
    track = PlexTrack(
        rating_key="42",
        file_path=f"/music/{seeded.source_path.name}",
        title="Old title",
        artist="Old artist",
        album="Old album",
        date="1999",
        has_artwork=False,
    )

    class RetryRequiredPlexClient(_FakePlexClient):
        def compare(self, **values: object) -> PlexMetadataComparison:
            if len(self.updated) >= 2:
                return PlexMetadataComparison(
                    source_path=str(values["source_path"]),
                    plex_path=str(values["plex_path"]),
                    rating_key=self.track.rating_key,
                    status="synchronized",
                    differences={},
                )
            return super().compare(**values)

    fake = RetryRequiredPlexClient(track)
    monkeypatch.setattr(automation_module, "PlexPathMapper", _PortablePlexPathMapper)
    monkeypatch.setattr(service, "_plex_client", lambda _settings, **_kwargs: fake)
    monkeypatch.setattr(automation_module, "time", clock_with_sleep())
    try:
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_library_key": "1",
                "plex_windows_root": str(seeded.source_path.parent),
                "plex_server_root": "/music",
            }
        )
        preview = service.preview_plex_sync([seeded.source_path])
        result = service.execute_plex_sync(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
    finally:
        service.close()

    assert len(fake.updated) == 2
    assert result["metadata_retry_count"] == 1
    assert result["metadata_update_count"] == 2
    assert result["attention_count"] == 0
    assert any(event["stage"] == "retrying_metadata" for event in result["progress_events"])


def test_plex_sync_fails_fast_when_plex_rejects_a_direct_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-plex-rejected-update")
    service = AutomationService.open(seeded.app_paths)
    track = PlexTrack(
        rating_key="42",
        file_path=f"/music/{seeded.source_path.name}",
        title="Old title",
        artist="Wrong artist",
        album="Wrong album",
        date="1999",
        has_artwork=False,
    )

    class RejectingPlexClient(_FakePlexClient):
        def update_track_metadata(
            self, library_key: str, rating_key: str, *, values: dict[str, str]
        ) -> None:
            raise PlexIntegrationError("Plex rejected the request with HTTP 400.")

    fake = RejectingPlexClient(track)
    sleep_calls: list[float] = []
    monkeypatch.setattr(automation_module, "PlexPathMapper", _PortablePlexPathMapper)
    monkeypatch.setattr(service, "_plex_client", lambda _settings, **_kwargs: fake)
    monkeypatch.setattr(automation_module, "time", clock_with_sleep(sleep_calls.append))
    try:
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_library_key": "1",
                "plex_windows_root": str(seeded.source_path.parent),
                "plex_server_root": "/music",
            }
        )
        preview = service.preview_plex_sync([seeded.source_path])
        result = service.execute_plex_sync(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
    finally:
        service.close()

    assert result["status"] == "attention"
    assert result["metadata_update_count"] == 0
    assert result["failed_count"] == 1
    assert result["failed_items"] == [
        {
            "path": str(seeded.source_path),
            "message": "Plex rejected the request with HTTP 400.",
        }
    ]
    assert sleep_calls == []
    assert not any(
        "waiting for plex" in event["message"].casefold() for event in result["progress_events"]
    )


def test_plex_verification_repolls_only_pending_metadata_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    first = tmp_path / "first.mp3"
    second = tmp_path / "second.mp3"
    artwork_only = tmp_path / "artwork.mp3"
    scopes: list[list[Path]] = []

    def comparison(paths: list[Path], **_kwargs: object) -> dict[str, object]:
        scopes.append(paths)
        if len(scopes) == 1:
            items = [
                {"source_path": str(first), "status": "synchronized", "differences": {}},
                {
                    "source_path": str(second),
                    "status": "different",
                    "differences": {"album": ("New", "Old")},
                },
                {
                    "source_path": str(artwork_only),
                    "status": "different",
                    "differences": {"artwork": ("present", "missing")},
                },
            ]
        else:
            items = [{"source_path": str(second), "status": "synchronized", "differences": {}}]
        return {
            "items": items,
            "counts": {
                state: sum(item["status"] == state for item in items)
                for state in ("synchronized", "different", "not_in_plex")
            },
            "cancelled": False,
            "progress_events": [],
            "progress_event_count": 0,
        }

    monkeypatch.setattr(service, "compare_plex", comparison)
    monkeypatch.setattr(automation_module, "time", clock_with_sleep())
    tracker = automation_module._PlexProgressTracker(total=4, callback=None)
    try:
        result = service._poll_plex_comparison(
            [first, second, artwork_only],
            pending_statuses={"different", "not_in_plex"},
            delays=(0.5, 1.0),
            is_cancelled=None,
            tracker=tracker,
            stage="verifying",
            retry_difference_fields={"title", "artist", "album", "date"},
        )
    finally:
        service.close()

    assert scopes == [[first, second, artwork_only], [second]]
    assert result["counts"] == {"synchronized": 2, "different": 1, "not_in_plex": 0}
    assert result["items"][2]["differences"] == {"artwork": ("present", "missing")}


def test_plex_attention_explains_orphaned_album_artist_hierarchy() -> None:
    attention = AutomationService._plex_attention_items(
        {
            "items": [
                {
                    "source_path": r"C:\Music\orphaned.mp3",
                    "status": "different",
                    "differences": {"artist": ("Expected", "Current")},
                    "artist_rating_key": None,
                    "artwork_rating_key": "album-42",
                    "match_strategy": "cached_rating_key",
                }
            ]
        }
    )

    assert len(attention) == 1
    assert "missing Artist entity" in attention[0]["message"]
    assert "did not invoke Match" in attention[0]["message"]


def test_plex_sync_returns_per_track_recovery_when_no_unique_match_converges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-plex-unmatched")
    service = AutomationService.open(seeded.app_paths)
    placeholder = PlexTrack(
        rating_key="unused",
        file_path="/music/unrelated.mp3",
        title="Unrelated",
        artist="Artist",
        album="Album",
        date=None,
        has_artwork=False,
    )

    class UnmatchedPlexClient(_FakePlexClient):
        def list_tracks_for_paths(self, *_args: object, **_kwargs: object) -> tuple[PlexTrack, ...]:
            return ()

        def compare(self, **values: object) -> PlexMetadataComparison:
            return PlexMetadataComparison(
                source_path=str(values["source_path"]),
                plex_path=str(values["plex_path"]),
                rating_key=None,
                status="not_in_plex",
                differences={},
            )

    fake = UnmatchedPlexClient(placeholder)
    monkeypatch.setattr(automation_module, "PlexPathMapper", _PortablePlexPathMapper)
    monkeypatch.setattr(service, "_plex_client", lambda _settings, **_kwargs: fake)
    monkeypatch.setattr(automation_module, "time", clock_with_sleep())
    try:
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_library_key": "1",
                "plex_windows_root": str(seeded.source_path.parent),
                "plex_server_root": "/music",
            }
        )
        preview = service.preview_plex_sync([seeded.source_path])
        result = service.execute_plex_sync(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
    finally:
        service.close()

    assert result["status"] == "accepted"
    assert result["attention_count"] == 1
    assert result["library_scan_fallback_count"] == 1
    assert result["attention_items"] == [
        {
            "path": str(seeded.source_path),
            "status": "not_in_plex",
            # 0.9.7: the reason in plain words and the steps that can work.
            "message": (
                f"Plex has no item for {seeded.source_path.name}, even after scanning its "
                "folder. Look for it in the whole Plex music library (Check now); if it is "
                "still missing, check the Plex music library and folder mapping in Settings."
            ),
            "steps": ["check_now", "plex_settings"],
            "match_strategy": "unmatched",
        }
    ]


def test_plex_folder_sync_previews_more_than_256_tracks_from_one_saved_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-plex-folder")
    service = AutomationService.open(seeded.app_paths)
    plex_path = f"/music/{seeded.source_path.name}"
    fake = _FakePlexClient(
        PlexTrack(
            rating_key="42",
            file_path=plex_path,
            title="Old title",
            artist="Old artist",
            album="Old album",
            date="1999",
            has_artwork=False,
        )
    )
    with service.session_factory.begin() as session:
        repository = InventoryRepository(session)
        for index in range(300):
            repository.upsert_discovered_file(
                path=seeded.source_path.parent / f"bulk-{index:03d}.mp3",
                size_bytes=100 + index,
                modified_time_ns=1_000 + index,
                status="ok",
            )
    monkeypatch.setattr(automation_module, "PlexPathMapper", _PortablePlexPathMapper)
    monkeypatch.setattr(service, "_plex_client", lambda _settings, **_kwargs: fake)
    progress: list[tuple[int, int, str]] = []
    try:
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_library_key": "1",
                "plex_windows_root": str(seeded.source_path.parent),
                "plex_server_root": "/music",
            }
        )
        preview = service.preview_plex_folder_sync(
            [seeded.source_path.parent],
            progress=lambda completed, total, message: progress.append((completed, total, message)),
        )
    finally:
        service.close()

    scope = preview["preview"]
    assert len(scope["sources"]) == 301
    assert scope["scan_roots"] == [str(seeded.source_path.parent.absolute())]
    assert scope["target_directories"] == ["/music"]
    assert progress[-1][0] == progress[-1][1]
    assert "ETA" in progress[-1][2]
    assert preview["progress_event_count"] == len(preview["progress_events"])


def test_plex_sync_honors_disabled_direct_reconciliation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-plex-disabled-reconciliation")
    service = AutomationService.open(seeded.app_paths)
    fake = _FakePlexClient(
        PlexTrack(
            rating_key="42",
            file_path=f"/music/{seeded.source_path.name}",
            title="Old title",
            artist="Old artist",
            album="Old album",
            date="1999",
            has_artwork=False,
        )
    )
    monkeypatch.setattr(automation_module, "PlexPathMapper", _PortablePlexPathMapper)
    monkeypatch.setattr(service, "_plex_client", lambda _settings, **_kwargs: fake)
    monkeypatch.setattr(automation_module, "time", clock_with_sleep())
    try:
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_library_key": "1",
                "plex_windows_root": str(seeded.source_path.parent),
                "plex_server_root": "/music",
                "plex_refresh_metadata": False,
            }
        )
        preview = service.preview_plex_sync([seeded.source_path])
        result = service.execute_plex_sync(
            [seeded.source_path],
            confirmation_id=str(preview["confirmation_id"]),
        )
    finally:
        service.close()

    assert fake.updated == []
    assert fake.refreshed == []
    assert result["metadata_update_count"] == 0
    assert "disabled" in str(preview["effect"]).lower()


def test_automatic_post_apply_plex_sync_coalesces_exact_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    paths = [tmp_path / "Music" / "one.mp3", tmp_path / "Music" / "two.mp3"]
    calls: list[tuple[str, list[Path], bool, list[Path] | None]] = []
    try:
        service.update_settings({"plex_enabled": True, "plex_sync_mode": "automatic"})

        def preview(
            selected: list[Path],
            *,
            scan_required: bool,
            scan_roots: list[Path] | None,
            **_kwargs: object,
        ) -> dict[str, str]:
            calls.append(("preview", selected, scan_required, scan_roots))
            return {"confirmation_id": "confirmation"}

        def execute(
            selected: list[Path],
            *,
            confirmation_id: str,
            scan_required: bool,
            scan_roots: list[Path] | None,
            **_kwargs: object,
        ) -> dict[str, str]:
            assert confirmation_id == "confirmation"
            calls.append(("execute", selected, scan_required, scan_roots))
            return {"status": "accepted"}

        monkeypatch.setattr(service, "preview_plex_sync", preview)
        monkeypatch.setattr(service, "execute_plex_sync", execute)

        result = service._automatic_plex_after_apply(paths, scan_required=True)
    finally:
        service.close()

    assert result == {"status": "accepted"}
    expected_roots = [tmp_path / "Music"]
    assert calls == [
        ("preview", paths, True, expected_roots),
        ("execute", paths, True, expected_roots),
    ]


def test_full_auto_plex_lanes_bind_preserved_release_scope_to_exact_members(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "full-auto-plex-scopes"))
    stable = tmp_path / "Stable.mp3"
    renamed = tmp_path / "Renamed.mp3"
    canonical = tmp_path / "Canonical.mp3"
    manual = tmp_path / "Manual.mp3"
    restrictions = {normalize_path(path): {"title", "artist"} for path in (stable, renamed)}
    calls = []
    monkeypatch.setattr(
        service,
        "_automatic_plex_after_apply",
        lambda paths, **kwargs: calls.append((paths, kwargs["allowed_fields_by_path"])),
    )
    try:
        service._automatic_plex_after_full_auto(
            stable_paths=[stable, canonical],
            renamed_paths=[renamed, manual],
            scan_roots=[tmp_path],
            event_callback=None,
            is_cancelled=None,
            restricted_fields_by_path=restrictions,
        )
    finally:
        service.close()
    assert len(calls) == 2
    for paths, scopes in calls:
        assert set(scopes) == {normalize_path(path) for path in paths}
        for path in paths:
            expected = (
                {"title", "artist"}
                if path in (stable, renamed)
                else {"title", "artist", "album_artist", "album", "date", "artwork"}
            )
            assert scopes[normalize_path(path)] == expected
    assert restrictions == {normalize_path(path): {"title", "artist"} for path in (stable, renamed)}


def test_full_auto_plex_lanes_run_concurrently_and_merge_exact_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "full-auto-plex-lanes"))
    stable = tmp_path / "stable.mp3"
    renamed = tmp_path / "renamed.mp3"
    barrier = Barrier(2)
    calls: list[tuple[tuple[Path, ...], bool, tuple[Path, ...] | None]] = []
    events: list[dict[str, object]] = []

    def automatic(
        paths: list[Path],
        *,
        scan_required: bool,
        scan_roots: list[Path] | None,
        progress: object,
        **_kwargs: object,
    ) -> dict[str, object]:
        calls.append(
            (
                tuple(paths),
                scan_required,
                None if scan_roots is None else tuple(scan_roots),
            )
        )
        barrier.wait(timeout=2)
        assert callable(progress)
        progress(1, 2, "Updating · ETA 4s")
        return {
            "status": "accepted",
            "operation_id": f"operation-{paths[0].stem}",
            "track_count": 1,
            "plex_mutation_concurrency": {
                "shared_process_scope": True,
                "mutation_count": 2 if scan_required else 1,
            },
            "verification": {"items": [{"source_path": str(paths[0]), "status": "synchronized"}]},
        }

    monkeypatch.setattr(service, "_automatic_plex_after_apply", automatic)
    try:
        result = service._automatic_plex_after_full_auto(
            stable_paths=[stable],
            renamed_paths=[renamed],
            scan_roots=[renamed.parent],
            event_callback=events.append,
            is_cancelled=None,
        )
    finally:
        service.close()

    assert result is not None
    assert result["lane_count"] == 2
    assert result["track_count"] == 2
    assert result["plex_mutation_concurrency"]["mutation_count"] == 2
    assert result["verification"]["counts"] == {
        "synchronized": 2,
        "different": 0,
        "not_in_plex": 0,
    }
    assert set(calls) == {
        ((stable,), False, None),
        ((renamed,), True, (renamed.parent,)),
    }
    assert {event["plex_lane"] for event in events} == {"path_stable", "renamed"}


def test_full_auto_path_stable_sync_updates_track_artist_when_album_artist_is_already_correct(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-artist-sync")
    fake = _FakePlexClient(
        PlexTrack(
            rating_key="42",
            file_path=f"/music/{seeded.source_path.name}",
            title="MP3 Cleaner UAT",
            artist=None,
            album="Synthetic Source Album",
            date="2024",
            has_artwork=True,
            album_artist="MP3 Cleaner UAT",
            artist_rating_key="artist-42",
        )
    )
    service = AutomationService.open(seeded.app_paths)
    monkeypatch.setattr(automation_module, "PlexPathMapper", _PortablePlexPathMapper)
    monkeypatch.setattr(service, "_plex_client", lambda _settings, **_kwargs: fake)
    monkeypatch.setattr(automation_module, "time", clock_with_sleep())

    expected = {
        "title": "MP3 Cleaner UAT",
        "artist": "MP3 Cleaner UAT",
        "album_artist": "MP3 Cleaner UAT",
        "album": "Synthetic Source Album",
        "date": "2024",
        "artwork": "present",
    }

    def comparison(_paths: list[Path], **_kwargs: object) -> dict[str, object]:
        differences = {} if fake.updated else {"artist": ("MP3 Cleaner UAT", None)}
        status = "synchronized" if not differences else "different"
        return {
            "items": [
                {
                    "source_path": str(seeded.source_path),
                    "plex_path": f"/music/{seeded.source_path.name}",
                    "rating_key": "42",
                    "artist_rating_key": "artist-42",
                    "artwork_rating_key": "album-42",
                    "status": status,
                    "differences": differences,
                    "expected": expected,
                    "effective_expected": expected,
                    "empty_field_policy": "preserve_plex",
                }
            ],
            "counts": {
                "synchronized": int(status == "synchronized"),
                "different": int(status == "different"),
                "not_in_plex": 0,
            },
            "cancelled": False,
            "progress_events": [],
            "progress_event_count": 0,
        }

    monkeypatch.setattr(service, "compare_plex", comparison)
    try:
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_sync_mode": "automatic",
                "plex_refresh_metadata": True,
                "plex_library_key": "1",
                "plex_windows_root": str(seeded.source_path.parent),
                "plex_server_root": "/music",
            }
        )
        result = service._automatic_plex_after_full_auto(
            stable_paths=[seeded.source_path],
            renamed_paths=[],
            scan_roots=None,
            event_callback=None,
            is_cancelled=None,
        )
    finally:
        service.close()

    assert result is not None
    assert result["status"] == "accepted"
    lane = result["lanes"]["path_stable"]
    assert lane["metadata_update_count"] == 1
    assert lane["artist_metadata_refresh_count"] == 1
    assert lane["attention_count"] == 0
    assert fake.updated == [("1", "42", {"artist": "MP3 Cleaner UAT"})]
    assert fake.refreshed == ["artist-42"]


def test_automatic_plex_artist_scope_does_not_publish_uncertain_album_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-artist-only-sync")
    fake = _FakePlexClient(
        PlexTrack(
            rating_key="42",
            file_path=f"/music/{seeded.source_path.name}",
            title="MP3 Cleaner UAT",
            artist=None,
            album="Contextual Collection",
            date="2024",
            has_artwork=True,
            album_artist="Various Artists",
            artist_rating_key="artist-42",
        )
    )
    service = AutomationService.open(seeded.app_paths)
    monkeypatch.setattr(automation_module, "PlexPathMapper", _PortablePlexPathMapper)
    monkeypatch.setattr(service, "_plex_client", lambda _settings, **_kwargs: fake)
    monkeypatch.setattr(automation_module, "time", clock_with_sleep())
    expected = {
        "title": "MP3 Cleaner UAT",
        "artist": "MP3 Cleaner UAT",
        "album_artist": "MP3 Cleaner UAT",
        "album": "Synthetic Source Album",
        "date": "2024",
        "artwork": "present",
    }

    def comparison(_paths: list[Path], **_kwargs: object) -> dict[str, object]:
        differences = {
            "album_artist": ("MP3 Cleaner UAT", "Various Artists"),
            "album": ("Synthetic Source Album", "Contextual Collection"),
        }
        if not fake.updated:
            differences["artist"] = ("MP3 Cleaner UAT", None)
        return {
            "items": [
                {
                    "source_path": str(seeded.source_path),
                    "plex_path": f"/music/{seeded.source_path.name}",
                    "rating_key": "42",
                    "artist_rating_key": "artist-42",
                    "artwork_rating_key": "album-42",
                    "status": "different",
                    "differences": differences,
                    "expected": expected,
                    "effective_expected": expected,
                    "empty_field_policy": "preserve_plex",
                }
            ],
            "counts": {"synchronized": 0, "different": 1, "not_in_plex": 0},
            "cancelled": False,
            "progress_events": [],
            "progress_event_count": 0,
        }

    monkeypatch.setattr(service, "compare_plex", comparison)
    try:
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_sync_mode": "automatic",
                "plex_refresh_metadata": True,
                "plex_library_key": "1",
                "plex_windows_root": str(seeded.source_path.parent),
                "plex_server_root": "/music",
            }
        )
        result = service._automatic_plex_after_apply(
            [seeded.source_path],
            scan_required=False,
            allowed_fields_by_path={normalize_path(seeded.source_path): {"artist"}},
        )
    finally:
        service.close()

    assert result is not None
    assert result["allowed_fields"] == ["artist"]
    assert result["attention_count"] == 0
    assert result["artist_repaired_count"] == 1
    assert result["album_identity_repaired_count"] == 0
    assert result["repaired_paths"] == [str(seeded.source_path)]
    assert result["field_repaired_paths"] == {"artist": [str(seeded.source_path)]}
    assert result["verification"]["items"][0]["status"] == "synchronized"
    assert result["verification"]["items"][0]["differences"] == {}
    assert fake.updated == [("1", "42", {"artist": "MP3 Cleaner UAT"})]


def test_plex_verification_scopes_each_path_independently() -> None:
    artist_only = str(Path("C:/Music/Artist Only.mp3"))
    album_identity = str(Path("C:/Music/Album Identity.mp3"))
    comparison: dict[str, object] = {
        "items": [
            {
                "source_path": artist_only,
                "status": "different",
                "differences": {
                    "artist": ("Artist", None),
                    "album_artist": ("Artist", "Various Artists"),
                },
            },
            {
                "source_path": album_identity,
                "status": "different",
                "differences": {"album_artist": ("Band", "Various Artists")},
            },
        ]
    }

    scoped = automation_module._scope_plex_comparison_fields(
        comparison,
        allowed_fields={"artist", "album_artist", "album"},
        allowed_fields_by_path={
            normalize_path(artist_only): {"artist"},
            normalize_path(album_identity): {"artist", "album_artist", "album"},
        },
    )

    items = scoped["items"]
    assert items[0]["differences"] == {"artist": ("Artist", None)}
    assert items[0]["verification_field_scope"] == ["artist"]
    assert items[1]["differences"] == {"album_artist": ("Band", "Various Artists")}


@plex_path_cases
def test_combined_plex_lanes_count_each_repaired_path_once(case_variant: bool) -> None:
    path = "C:/Music/One.mp3"
    post_apply_path = "c:/music/ONE.mp3" if case_variant else path
    combined = automation_module._combine_plex_lane_results(
        {
            "repair_first": {
                "status": "accepted",
                "repaired_paths": [path],
                "album_identity_repaired_paths": [],
                "field_repaired_paths": {"artist": [path]},
                "verification": {"items": []},
            },
            "post_apply": {
                "status": "accepted",
                "repaired_paths": [post_apply_path, "C:/Music/Two.mp3"],
                "album_identity_repaired_paths": ["C:/Music/Two.mp3"],
                "field_repaired_paths": {
                    "artist": [post_apply_path],
                    "album_artist": ["C:/Music/Two.mp3"],
                    "album": ["C:/Music/Two.mp3"],
                },
                "verification": {"items": []},
            },
        }
    )

    assert combined is not None
    assert combined["tracks_repaired_count"] == 2
    assert combined["artist_repaired_count"] == 1
    assert combined["album_identity_repaired_count"] == 1
    assert combined["field_repaired_counts"] == {
        "artist": 1,
        "album_artist": 1,
        "album": 1,
    }


@pytest.mark.parametrize("artist_only", [False, True])
def test_full_auto_overlaps_repair_first_plex_with_read_only_preparation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, artist_only: bool
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-repair-first")
    service = AutomationService.open(seeded.app_paths)
    plex_started = Event()
    preparation_released_plex = Event()
    calls: list[tuple[Path, ...]] = []
    events: list[dict[str, object]] = []
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
                "path_update_mode": "keep_current",
                "plex_enabled": True,
                "plex_sync_mode": "automatic",
            }
        )

        def automatic(paths: list[Path], **_kwargs: object) -> dict[str, object]:
            calls.append(tuple(paths))
            plex_started.set()
            assert preparation_released_plex.wait(timeout=2)
            progress = _kwargs.get("progress")
            assert callable(progress)
            progress(1, 1, "Repairing current Plex metadata")
            return {
                "status": "accepted",
                "track_count": 1,
                "verification": {
                    "items": [
                        {
                            "source_path": str(seeded.source_path.absolute()),
                            "status": "synchronized",
                            **(
                                {
                                    "verification_field_scope": ["artist"],
                                    "full_comparison_status": "different",
                                    "full_comparison_differences": {"album": ["Album", "Other"]},
                                }
                                if artist_only
                                else {}
                            ),
                        }
                    ]
                },
            }

        def process(_paths: list[Path], **_kwargs: object) -> dict[str, int]:
            assert plex_started.wait(timeout=2)
            preparation_released_plex.set()
            return {"requested": 1}

        monkeypatch.setattr(service, "_automatic_plex_after_apply", automatic)
        monkeypatch.setattr(
            automation_module,
            "_full_auto_integrity_audit_is_current",
            lambda _record: True,
        )
        monkeypatch.setattr(
            automation_module,
            "_full_auto_repair_first_paths",
            lambda paths, **_kwargs: list(paths),
        )
        monkeypatch.setattr(service, "process_library", process)
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (None, False))
        monkeypatch.setattr(
            service,
            "_full_auto_expected_outcome",
            lambda _path: {
                "outcome": "no_changes",
                "requires_attention": False,
                "message": "Current values are already supported.",
            },
        )
        preview = service.preview_full_auto([seeded.source_path])
        result = service.execute_full_auto(
            [seeded.source_path],
            confirmation_id=str(preview["confirmation_id"]),
            event_callback=events.append,
        )
    finally:
        service.close()

    assert calls == [(seeded.source_path.absolute(),)]
    assert result["plex_sync"]["lane_count"] == 1
    assert set(result["plex_sync"]["lanes"]) == {"repair_first"}
    assert result["items"][0]["outcome"] == (
        "no_changes_plex_partially_synchronized" if artist_only else "no_changes_plex_synchronized"
    )
    assert result["items"][0]["requires_attention"] is artist_only
    assert result["timing"]["plex_repair_first_elapsed_seconds"] >= 0
    assert any(event.get("plex_lane") == "repair_first" for event in events)


def test_full_auto_repair_first_excludes_unverified_and_unreadable_sources(
    tmp_path: Path,
) -> None:
    trusted = tmp_path / "trusted.mp3"
    unverified = tmp_path / "historical-compilation.mp3"
    unreadable = tmp_path / "unreadable.mp3"

    assert automation_module._full_auto_repair_first_paths(
        [trusted, unverified, unreadable],
        source_recovery_preflight={unreadable: {"outcome": "source_recovery_required"}},
        trusted_local_metadata={trusted: object()},
    ) == [trusted]


@pytest.mark.parametrize("integrity_state", ["pass", "attention"])
def test_full_auto_no_change_retains_structural_attention(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, integrity_state: str
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-structural-attention")
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory() as session:
            current = InventoryRepository(session).get_by_path(seeded.source_path)
        assert current is not None
        current = replace(
            current,
            review_state=type(current.review_state)("not_ready"),
            audio_integrity_state=integrity_state,
            audio_integrity_version=automation_module.AUDIT_VERSION,
        )
        monkeypatch.setattr(InventoryRepository, "get_by_path", lambda *_a, **_k: current)
        outcome = service._full_auto_expected_outcome(seeded.source_path)
        assert outcome["outcome"] == "no_changes"
        assert outcome["requires_attention"] is (integrity_state == "attention")
        if integrity_state == "attention":
            assert "audio-integrity" in outcome["message"].lower()
        current = replace(
            current, provider_lookup_state=type(current.provider_lookup_state)("failed_retryable")
        )
        retry = service._full_auto_expected_outcome(seeded.source_path)
        assert retry["outcome"] == "provider_retry_queued"
        assert "retry" in retry["message"]
    finally:
        service.close()


def test_integrity_policy_version_requires_reaudit_of_old_attention(tmp_path: Path) -> None:
    source = tmp_path / "source.mp3"
    source.write_bytes(b"synthetic source identity")
    st = source.stat()
    record = SimpleNamespace(
        path=source,
        size_bytes=st.st_size,
        modified_time_ns=st.st_mtime_ns,
        audio_integrity_state="attention",
        audio_integrity_version="media-structural-v2",
    )
    assert not automation_module._full_auto_integrity_audit_is_current(record)
    record.audio_integrity_version = automation_module.AUDIT_VERSION
    assert automation_module._full_auto_integrity_audit_is_current(record)
    source.write_bytes(b"changed synthetic source identity")
    assert not automation_module._full_auto_integrity_audit_is_current(record)


def test_full_auto_repair_first_lanes_publish_only_artist_without_release_proof(
    tmp_path: Path,
) -> None:
    album_source = tmp_path / "Band - Album Song.mp3"
    contextual_source = tmp_path / "Singer - Collection Song.mp3"
    reviewed_source = tmp_path / "Reviewed - Song.mp3"
    for source in (album_source, contextual_source, reviewed_source):
        source.write_bytes(b"source-bound media")

    def record(
        source: Path,
        *,
        artist: str,
        album_artist: str,
        album: str,
        review_state: str = "not_ready",
    ) -> SimpleNamespace:
        stat = source.stat()
        return SimpleNamespace(
            path=source,
            status="ok",
            metadata_state="read",
            audio_integrity_state="pass",
            audio_integrity_version=automation_module.AUDIT_VERSION,
            size_bytes=stat.st_size,
            modified_time_ns=stat.st_mtime_ns,
            review_state=review_state,
            title=source.stem.split(" - ", 1)[1],
            artist=artist,
            album_artist=album_artist,
            album=album,
        )

    records = {
        album_source: record(
            album_source,
            artist="Band",
            album_artist="Band",
            album="Original Album",
        ),
        contextual_source: record(
            contextual_source,
            artist="Singer",
            album_artist="Various Artists",
            album="Greatest Hits Collection",
        ),
        reviewed_source: record(
            reviewed_source,
            artist="Reviewed",
            album_artist="Reviewed",
            album="Reviewed Album",
            review_state="required",
        ),
    }

    lanes = automation_module._full_auto_repair_first_lanes(
        [album_source, contextual_source, reviewed_source],
        source_recovery_preflight={},
        trusted_local_metadata={},
        inventory_by_path=records,
    )

    assert lanes == {
        "artist_identity": ([album_source, contextual_source], {"artist"}),
    }


def test_full_auto_skips_provider_research_only_after_trusted_local_plex_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-trusted-local-plex")
    service = AutomationService.open(seeded.app_paths)
    events: list[dict[str, object]] = []
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
                "path_update_mode": "keep_current",
                "plex_enabled": True,
                "plex_sync_mode": "automatic",
            }
        )
        monkeypatch.setattr(
            automation_module,
            "_full_auto_can_use_trusted_local_plex_fast_path",
            lambda _record, _candidate: True,
        )
        monkeypatch.setattr(
            automation_module,
            "_full_auto_local_tags_are_complete_for_fast_path",
            lambda _record: True,
        )
        monkeypatch.setattr(
            automation_module,
            "_full_auto_integrity_audit_is_current",
            lambda _record: True,
        )
        monkeypatch.setattr(
            service,
            "_automatic_plex_after_apply",
            lambda paths, **_kwargs: {
                "status": "accepted",
                "track_count": len(paths),
                "verification": {
                    "items": [
                        {"source_path": str(path.absolute()), "status": "synchronized"}
                        for path in paths
                    ]
                },
            },
        )
        monkeypatch.setattr(
            service,
            "process_library",
            lambda *_args, **_kwargs: pytest.fail("trusted Plex metadata was researched again"),
        )
        monkeypatch.setattr(
            service,
            "_full_auto_review_selection",
            lambda _path: pytest.fail("trusted Plex metadata entered Review"),
        )
        preview = service.preview_full_auto([seeded.source_path])

        result = service.execute_full_auto(
            [seeded.source_path],
            confirmation_id=str(preview["confirmation_id"]),
            event_callback=events.append,
        )
    finally:
        service.close()

    assert result["trusted_local_plex_fast_path_count"] == 1
    assert result["processed_count"] == 1
    assert result["items"][0]["outcome"] == "no_changes_plex_synchronized"
    assert result["items"][0]["provider"] == "trusted-local-tags"
    assert any(event.get("event") == "trusted_local_metadata_verified" for event in events)


def test_full_auto_batches_trusted_local_plex_fallback_research(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "trusted-local-fallback-batch"))
    paths = [tmp_path / f"trusted-{index}.mp3" for index in range(3)]
    records = [SimpleNamespace(path=path, recording_check_pending=False) for path in paths]
    processing_calls: list[list[Path]] = []
    inventory_calls = 0
    cached_backup_events = (object(),)
    health_calls: list[tuple[Path, object, object]] = []
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(tmp_path / "backups"),
                "path_update_mode": "keep_current",
                "plex_enabled": True,
                "plex_sync_mode": "automatic",
            }
        )
        monkeypatch.setattr(
            service,
            "preview_full_auto",
            lambda _paths: {
                "preview_id": "confirmed",
                "confirmation_id": "confirmed",
                "preview": {"paths": [str(path) for path in paths]},
            },
        )

        def inventory_records(*_args: object, **_kwargs: object) -> list[SimpleNamespace]:
            nonlocal inventory_calls
            inventory_calls += 1
            return records

        monkeypatch.setattr(service, "_inventory_records", inventory_records)
        monkeypatch.setattr(
            service,
            "_recent_application_backup_events",
            lambda: cached_backup_events,
        )

        def source_health(
            path: Path, *, inventory: object, backup_events: object, **_kwargs: object
        ) -> None:
            health_calls.append((path, inventory, backup_events))

        monkeypatch.setattr(service, "_full_auto_source_health_outcome", source_health)
        monkeypatch.setattr(
            automation_module,
            "_full_auto_integrity_audit_is_current",
            lambda _record: True,
        )
        monkeypatch.setattr(
            automation_module,
            "_full_auto_can_use_trusted_local_plex_fast_path",
            lambda _record, _candidate: True,
        )
        monkeypatch.setattr(
            automation_module,
            "_full_auto_local_tags_are_complete_for_fast_path",
            lambda _record: True,
        )
        monkeypatch.setattr(
            IdentificationReviewRepository,
            "list_current_candidates",
            lambda *_args, **_kwargs: [object()],
        )
        monkeypatch.setattr(
            service,
            "_automatic_plex_after_apply",
            lambda selected, **_kwargs: {
                "status": "accepted",
                "verification": {
                    "items": [
                        {"source_path": str(path), "status": "different"} for path in selected
                    ]
                },
            },
        )
        monkeypatch.setattr(
            service,
            "process_library",
            lambda selected, **_kwargs: processing_calls.append(list(selected)) or {},
        )
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (None, False))
        monkeypatch.setattr(
            service,
            "_full_auto_expected_outcome",
            lambda _path: {
                "outcome": "no_changes",
                "requires_attention": False,
                "message": "Current values are already supported.",
            },
        )

        result = service.execute_full_auto(paths, confirmation_id="confirmed")
    finally:
        service.close()

    assert processing_calls == [paths]
    assert inventory_calls == 2
    expected_health_calls = [
        (path, record, cached_backup_events) for path, record in zip(paths, records, strict=True)
    ]
    assert health_calls == expected_health_calls * 2
    fallback_batches = [
        batch
        for batch in result["timing"]["preparation_batches"]
        if batch.get("mode") == "trusted_local_plex_fallback"
    ]
    assert fallback_batches == [
        {
            "count": 3,
            "prepared_count": 3,
            "failed_count": 0,
            "elapsed_seconds": fallback_batches[0]["elapsed_seconds"],
            "mode": "trusted_local_plex_fallback",
        }
    ]


def test_full_auto_retry_followup_counts_without_materializing_queue_items(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "retry-count-summary"))
    monkeypatch.setattr(
        service,
        "provider_retry_status",
        lambda **_kwargs: pytest.fail("Full Auto finalization materialized retry rows."),
    )
    try:
        result = service._provider_retry_followup_summary()
    finally:
        service.close()

    assert result["queued_path_count"] == 0
    assert result["due_path_count"] == 0
    assert result["failure_kind_job_counts"] == {}
    assert result["mode"] == "durable_nonblocking_queue"


def test_due_provider_retry_drain_stays_inside_exact_path_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "scoped-retry-drain"))
    first = (tmp_path / "first.mp3").absolute()
    second = (tmp_path / "second.mp3").absolute()
    queued_at = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=10)
    with service.session_factory() as session:
        inventory_repository = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        for index, path in enumerate((first, second), start=1):
            inventory = inventory_repository.upsert_discovered_file(
                path=path,
                size_bytes=index,
                modified_time_ns=index,
                status="ok",
            )
            fingerprint = work.attach_fingerprint(
                inventory_record_id=inventory.id,
                fingerprint_payload=f"fingerprint-{index}",
                duration_seconds=180,
                generated_at=queued_at,
            )
            run = work.begin_identification_run(
                inventory_record_id=inventory.id,
                resolver_version="test",
                scoring_policy_version="test",
                now=queued_at,
            )
            job = work.enqueue_provider_lookup(
                fingerprint_id=fingerprint.id,
                identification_run_id=run.id,
                provider="musicbrainz",
                lookup_kind="recording",
                request_summary="exact synthetic request",
                now=queued_at,
            )
            work.finish_provider_lookup(
                job.id,
                attempt_id=job.attempt_id,
                status="failed_retryable",
                error="MusicBrainz request failed [network]",
                now=queued_at,
            )
        session.commit()
    processed: list[list[Path]] = []
    monkeypatch.setattr(automation_module, "shared_provider_circuit_status", lambda: [])
    monkeypatch.setattr(
        service,
        "process_library",
        lambda paths, **_kwargs: processed.append(list(paths)) or {"requested": len(paths)},
    )
    try:
        plan = service._plan_due_provider_retries(paths=[first])
        assert processed == []
        assert plan["selected_paths"] == [str(first)]
        result = service.run_due_provider_retries(paths=[first])
    finally:
        service.close()

    assert processed == [[first]]
    assert result["processed_paths"] == [str(first)]
    assert result["scope"] == "exact_paths"
    assert result["scope_path_count"] == 1
    assert result["failure_kind_job_counts"] == {"network": 1}


def test_due_provider_retry_drain_uses_exact_closed_provider_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "provider-aware-retry-drain"))
    musicbrainz_path = (tmp_path / "musicbrainz.mp3").absolute()
    acoustid_path = (tmp_path / "acoustid.mp3").absolute()
    queued_at = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=10)
    with service.session_factory() as session:
        inventory_repository = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        for index, (path, provider) in enumerate(
            ((musicbrainz_path, "musicbrainz"), (acoustid_path, "acoustid")),
            start=1,
        ):
            inventory = inventory_repository.upsert_discovered_file(
                path=path,
                size_bytes=index,
                modified_time_ns=index,
                status="ok",
            )
            fingerprint = work.attach_fingerprint(
                inventory_record_id=inventory.id,
                fingerprint_payload=f"provider-aware-fingerprint-{index}",
                duration_seconds=180,
                generated_at=queued_at,
            )
            run = work.begin_identification_run(
                inventory_record_id=inventory.id,
                resolver_version="test",
                scoring_policy_version="test",
                now=queued_at,
            )
            job = work.enqueue_provider_lookup(
                fingerprint_id=fingerprint.id,
                identification_run_id=run.id,
                provider=provider,
                lookup_kind="recording",
                request_summary="exact synthetic request",
                now=queued_at,
            )
            work.finish_provider_lookup(
                job.id,
                attempt_id=job.attempt_id,
                status="failed_retryable",
                error=f"{provider} request failed [network]",
                now=queued_at,
            )
        session.commit()
    processed: list[list[Path]] = []
    monkeypatch.setattr(
        automation_module,
        "shared_provider_circuit_status",
        lambda: [{"provider": "MusicBrainz", "state": "open"}],
    )
    monkeypatch.setattr(
        service,
        "process_library",
        lambda paths, **_kwargs: processed.append(list(paths)) or {"requested": len(paths)},
    )
    try:
        result = service.run_due_provider_retries(paths=[musicbrainz_path, acoustid_path])
    finally:
        service.close()

    assert processed == [[acoustid_path]]
    assert result["processed_paths"] == [str(acoustid_path)]
    assert result["deferred_open_circuit_providers"] == ["musicbrainz"]


def test_plex_sync_preview_fails_before_work_without_a_secure_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-plex-token")
    service = AutomationService.open(seeded.app_paths)
    monkeypatch.setattr(automation_module, "PlexPathMapper", _PortablePlexPathMapper)
    try:
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_library_key": "1",
                "plex_windows_root": str(seeded.source_path.parent),
                "plex_server_root": "/music",
            }
        )

        with pytest.raises(ValueError, match="Store a valid Plex token securely"):
            service.preview_plex_sync([seeded.source_path])
    finally:
        service.close()


def test_plex_sync_can_cancel_before_sending_any_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-plex-cancel-before")
    service = AutomationService.open(seeded.app_paths)
    plex_path = f"/music/{seeded.source_path.name}"
    fake = _FakePlexClient(
        PlexTrack(
            rating_key="42",
            file_path=plex_path,
            title="Old title",
            artist="Old artist",
            album="Old Plex Album",
            date="1999",
            has_artwork=False,
        )
    )
    monkeypatch.setattr(service, "_plex_client", lambda _settings, **_kwargs: fake)
    try:
        result = service.preview_plex_sync([seeded.source_path], is_cancelled=lambda: True)
    finally:
        service.close()

    assert result["status"] == "cancelled"
    assert result["cancelled"] is True
    assert fake.scanned == []
    assert fake.refreshed == []


def test_plex_sync_cancellation_stops_unsent_requests_and_records_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-plex-cancel-active")
    service = AutomationService.open(seeded.app_paths)
    plex_path = f"/music/{seeded.source_path.name}"
    fake = _FakePlexClient(
        PlexTrack(
            rating_key="42",
            file_path=plex_path,
            title="Old title",
            artist="Old artist",
            album="Old Plex Album",
            date="1999",
            has_artwork=False,
        )
    )
    monkeypatch.setattr(automation_module, "PlexPathMapper", _PortablePlexPathMapper)
    monkeypatch.setattr(service, "_plex_client", lambda _settings, **_kwargs: fake)
    cancelled = False
    original_scan = fake.scan_directory

    def cancelling_scan(library_key: str, directory: str) -> None:
        nonlocal cancelled
        original_scan(library_key, directory)
        cancelled = True

    fake.scan_directory = cancelling_scan  # type: ignore[method-assign]
    try:
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_library_key": "1",
                "plex_windows_root": str(seeded.source_path.parent),
                "plex_server_root": "/music",
            }
        )
        preview = service.preview_plex_sync(
            [seeded.source_path], scan_roots=[seeded.source_path.parent]
        )
        result = service.execute_plex_sync(
            [seeded.source_path],
            confirmation_id=str(preview["confirmation_id"]),
            is_cancelled=lambda: cancelled,
            scan_roots=[seeded.source_path.parent],
        )
        history = service.history(limit=20)
    finally:
        service.close()

    assert result["status"] == "cancelled"
    assert result["cancelled"] is True
    assert result["targeted_scan_count"] == 1
    assert result["item_refresh_count"] == 0
    assert fake.scanned == [("1", "/music")]
    assert fake.refreshed == []
    plex_activity = [item for item in history["activity"] if item["operation_kind"] == "plex_sync"]
    assert [item["event_type"] for item in plex_activity] == ["CANCELLED", "STARTED"]


def test_plex_progress_eta_never_reports_zero_while_work_is_active(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ticks = iter((0.0, 0.05, 0.1, 0.15, 0.2))
    monkeypatch.setattr(automation_module.time, "monotonic", lambda: next(ticks))
    updates: list[tuple[int, int, str]] = []
    tracker = automation_module._PlexProgressTracker(
        total=3,
        callback=lambda completed, total, message: updates.append((completed, total, message)),
    )

    tracker.advance("updating", "Updated one track")
    assert tracker.events[-1]["eta_seconds"] is not None
    assert tracker.events[-1]["eta_seconds"] >= 1
    assert "ETA 0s" not in updates[-1][2]

    tracker.emit("verifying", "Waiting for Plex", remaining_seconds=7.5)
    assert tracker.events[-1]["eta_seconds"] == 7.5
    assert "ETA 8s" in updates[-1][2]

    tracker.emit("scanning", "Plex scan is active", eta_unknown=True)
    assert tracker.events[-1]["eta_seconds"] is None
    assert "ETA calculating" in updates[-1][2]


def test_plex_progress_eta_does_not_charge_previous_phase_to_first_item(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [0.0]
    monkeypatch.setattr(automation_module.time, "monotonic", lambda: clock[0])
    tracker = automation_module._PlexProgressTracker(total=5, callback=None)

    clock[0] = 1.0
    tracker.advance("scanning", "Scanned root")
    assert tracker.events[-1]["eta_seconds"] == 4.0

    clock[0] = 121.0
    tracker.advance("resolving", "Resolved first item")
    assert tracker.events[-1]["eta_seconds"] is None
    assert tracker.events[-1]["rate_per_second"] is None

    clock[0] = 122.0
    tracker.advance("resolving", "Resolved second item")
    assert tracker.events[-1]["eta_seconds"] == 2.0
    assert tracker.events[-1]["rate_per_second"] == 1.0


def test_full_auto_preview_is_disabled_by_default_and_binds_exact_source(
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-preview")
    service = AutomationService.open(seeded.app_paths)
    try:
        with pytest.raises(ValueError, match="disabled"):
            service.preview_full_auto([seeded.source_path])
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        preview = service.preview_full_auto([seeded.source_path])
        assert preview["count"] == 1
        assert preview["confirmation_id"] == preview["preview_id"]
        assert preview["preview"]["sources"][0]["sha256"] == seeded.source_sha256

        seeded.source_path.write_bytes(seeded.source_path.read_bytes() + b"changed")
        with pytest.raises(ValueError, match="current exact batch"):
            service.execute_full_auto(
                [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
            )
    finally:
        service.close()


def test_full_auto_preview_retries_transient_source_visibility_and_preserves_hash_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-preview-retry")
    service = AutomationService.open(seeded.app_paths)
    events: list[dict[str, object]] = []
    sleeps: list[float] = []
    original_capture = automation_module.capture_source_identity
    attempts = 0

    def flaky_capture(path: Path) -> object:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            try:
                raise FileNotFoundError(path)
            except FileNotFoundError as exc:
                raise automation_module.MetadataMutationError("temporary source loss") from exc
        return original_capture(path)

    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        monkeypatch.setattr(automation_module, "capture_source_identity", flaky_capture)
        monkeypatch.setattr(automation_module, "time", clock_with_sleep(sleeps.append))

        preview = service.preview_full_auto([seeded.source_path], event_callback=events.append)

        assert attempts == 3
        assert sleeps == [0.25, 1.0]
        assert preview["preview"]["sources"][0]["sha256"] == seeded.source_sha256
        assert [event["event"] for event in events] == [
            "source_identity_retry_scheduled",
            "source_identity_retry_scheduled",
            "source_identity_recovered",
        ]
    finally:
        service.close()


def test_full_auto_preview_does_not_retry_non_regular_source_policy_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-preview-policy")
    service = AutomationService.open(seeded.app_paths)
    events: list[dict[str, object]] = []
    sleeps: list[float] = []
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        monkeypatch.setattr(
            automation_module,
            "capture_source_identity",
            lambda _path: (_ for _ in ()).throw(
                automation_module.MetadataMutationError("not a regular file")
            ),
        )
        monkeypatch.setattr(automation_module, "time", clock_with_sleep(sleeps.append))

        with pytest.raises(automation_module.MetadataMutationError, match="regular file"):
            service.preview_full_auto([seeded.source_path], event_callback=events.append)

        assert sleeps == []
        assert events == []
    finally:
        service.close()


@pytest.mark.parametrize("invalid_naming", [False, True])
@pytest.mark.parametrize("independent", [False, True])
def test_full_auto_execute_orchestrates_best_artwork_approval_and_apply(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    invalid_naming: bool,
    independent: bool,
) -> None:
    from tests.unit.automation.test_v0782_full_auto_plan import database_state

    from beatneat.db.rehearsal import active_rehearsal

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-execute")
    service = AutomationService.open(seeded.app_paths)
    calls: list[str] = []
    try:
        if independent:
            with service.session_factory.begin() as session:
                row = session.get(IdentificationCandidateModel, seeded.candidate_id)
                assert row is not None
                row.provider = "independent-original-album"
                row.provider_release_id = "itunes-collection-42"
                row.release_group_id = None
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        review_item = service._review_queue_item(seeded.source_path)
        assert review_item is not None
        auto_eligible_item = replace(
            review_item,
            review_state="required",
            provider="independent-original-album" if independent else review_item.provider,
            reason="High-confidence provider evidence agrees with the explicit filename.",
        )
        preparation_options: list[dict[str, object]] = []
        monkeypatch.setattr(
            service,
            "process_library",
            lambda _paths, **kwargs: (
                preparation_options.append(kwargs) or calls.append("process") or {"requested": 1}
            ),
        )
        monkeypatch.setattr(
            service,
            "_full_auto_review_selection",
            lambda _path: (auto_eligible_item, False),
        )
        real_approve = service.approve
        rehearsed: list[str] = []

        def approve(path: Path, candidate_id: str, **options: Any) -> dict[str, Any]:
            # Standardized paths rehearse the companion destination during preview
            # and its confirmation check. Only the real run belongs in the call order.
            rehearsal = active_rehearsal()
            if rehearsal is not None and rehearsal.covers(service.engine):
                approval = real_approve(path, candidate_id, **options)
                rehearsed.append(candidate_id)
                return approval
            calls.append("approve")
            return {"approved": True}

        monkeypatch.setattr(service, "approve", approve)
        monkeypatch.setattr(
            service,
            "discover_artwork",
            lambda _path, _candidate_id: (
                calls.append("discover")
                or {"recommended_candidate": {"image": {"image_id": 42, "provider_key": "itunes"}}}
            ),
        )

        def exact_artwork_preview(*_args, **kwargs):
            assert kwargs["scope_paths"] == (seeded.source_path,)
            calls.append("artwork_preview")
            return {"confirmation_id": "art-plan"}

        monkeypatch.setattr(service, "_preview_artwork_embed", exact_artwork_preview)
        monkeypatch.setattr(
            service,
            "execute_artwork_embed",
            lambda *_args, **_kwargs: (
                calls.append("artwork_execute")
                or {"receipts": [{"operation_id": "artwork-operation"}]}
            ),
        )
        monkeypatch.setattr(
            service,
            "preview_review_apply",
            lambda *_args, **_kwargs: (
                calls.append("apply_preview")
                or {
                    "confirmation_id": "apply-plan",
                    "source_removal_confirmation_id": None,
                }
            ),
        )
        monkeypatch.setattr(
            service,
            "execute_review_apply",
            lambda *_args, **_kwargs: (
                calls.append("apply_execute") or {"operation_id": "metadata-operation"}
            ),
        )
        circuit_snapshots = iter(
            [
                [
                    {
                        "provider": "MusicBrainz",
                        "state": "open",
                        "cooldown_remaining_seconds": 30.0,
                    }
                ],
                [],
            ]
        )
        sleep_calls: list[float] = []
        monkeypatch.setattr(
            automation_module,
            "shared_provider_circuit_status",
            lambda: next(circuit_snapshots, []),
        )
        monkeypatch.setattr(automation_module, "time", clock_with_sleep(sleep_calls.append))
        if invalid_naming:
            service.update_settings({"path_update_mode": "standardized"})

            def invalid_name(*args, **kwargs):
                raise automation_module.NamingError("component exceeds the Windows length limit")

            monkeypatch.setattr(automation_module, "_preflight_full_auto_naming", invalid_name)
        before = database_state(service)
        preview = service.preview_full_auto([seeded.source_path])
        assert database_state(service) == before
        assert calls == []
        events: list[dict[str, object]] = []

        result = service.execute_full_auto(
            [seeded.source_path],
            confirmation_id=str(preview["confirmation_id"]),
            event_callback=events.append,
        )

        if invalid_naming:
            assert set(rehearsed) == {seeded.candidate_id}
            assert database_state(service) == before
            assert calls == ["process", "approve"]
            assert result["failed_count"] == 0
            assert result["items"][0]["outcome"] == "filename_review_required"
            return
        assert calls == [
            "process",
            "approve",
            "discover",
            "artwork_preview",
            "artwork_execute",
            "apply_preview",
            "apply_execute",
        ]
        assert result["processed_count"] == 1
        assert result["approved_count"] == 1
        assert result["artwork_embedded_count"] == 1
        assert result["applied_count"] == 1
        assert result["failed_count"] == 0
        assert result["items"][0]["metadata_operation_id"] == "metadata-operation"
        assert result["items"][0]["target_path"] == str(seeded.source_path)
        metadata_event = next(event for event in events if event["event"] == "metadata_applied")
        assert metadata_event["target_path"] == str(seeded.source_path)
        assert result["items"][0]["artwork_operation_ids"] == ["artwork-operation"]
        assert result["items"][0]["elapsed_seconds"] >= 0
        assert result["timing"]["total_seconds"] >= 0
        assert result["timing"]["preparation_seconds"] >= 0
        assert result["timing"]["decision_and_apply_seconds"] >= 0
        assert result["timing"]["plex_seconds"] >= 0
        assert result["timing"]["preparation_batches"][0]["count"] == 1
        assert result["provider_retry_followup"]["mode"] == "durable_nonblocking_queue"
        assert preparation_options[0]["research_artwork"] is False
        assert preparation_options[0]["wait_for_provider_recovery"] is True
        assert sleep_calls == [1.0]
        cooldown_events = [event for event in events if event["event"] == "provider_cooldown_wait"]
        assert cooldown_events[0]["eta_seconds"] == 5
        assert "at most 5s" in str(cooldown_events[0]["message"])
        assert "30s" not in str(cooldown_events[0]["message"])
        event_names = [event["event"] for event in events]
        assert event_names == [
            "batch_started",
            "provider_cooldown_wait",
            "preparation_started",
            "preparation_completed",
            "track_started",
            "decision_proposed",
            "decision_approved",
            "artwork_selected",
            "artwork_applied",
            "metadata_applied",
            "track_completed",
            "batch_completed",
        ]
        assert events[5]["current"]
        assert events[5]["proposed"]
        assert set(events[5]["proposed"]) >= {
            "album_artist",
            "composer",
            "producer",
            "publisher",
            "track_number",
            "disc_number",
        }
    finally:
        service.close()


@pytest.mark.parametrize("rename_mode", ["none", "metadata", "metadata_failed", "filename"])
def test_full_auto_artwork_failure_is_actionable_and_retained_for_exact_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rename_mode: str
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-artwork-retry")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        review_item = service._review_queue_item(seeded.source_path)
        assert review_item is not None
        eligible = replace(
            review_item,
            review_state="required",
            current_artwork_count=0,
            reason="High-confidence provider evidence agrees with the explicit filename.",
        )
        monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 1})
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (eligible, False))
        monkeypatch.setattr(service, "approve", lambda *_a, **_k: {"approved": True})
        # The chosen cover fails, so the automatic album change is re-approved identity-only
        # (0.7.8); approve is stubbed here, so stand in for that re-approval.
        monkeypatch.setattr(
            service, "_full_auto_defer_album_change", lambda _source, _candidate, **_k: eligible
        )
        monkeypatch.setattr(
            service,
            "discover_artwork",
            lambda *_a, **_k: {
                "recommended_candidate": {"image": {"image_id": 42, "provider_key": "itunes"}}
            },
        )
        monkeypatch.setattr(
            service,
            "_preview_artwork_embed",
            lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("temporary artwork outage")),
        )
        monkeypatch.setattr(
            automation_module,
            "_review_item_has_metadata_changes",
            lambda _item: rename_mode.startswith("metadata"),
        )
        target = seeded.source_path.with_name("Verified Artist - Verified Title.mp3")
        monkeypatch.setattr(
            service,
            "preview_review_apply",
            lambda *_a, **_k: {
                "confirmation_id": "metadata-plan",
                "source_removal_confirmation_id": None,
            },
        )

        def execute_metadata(*_args: object, **_kwargs: object) -> dict[str, object]:
            if rename_mode == "metadata_failed":
                raise RuntimeError("metadata transaction did not commit")
            return {"operation_id": "metadata-operation", "target_path": str(target)}

        monkeypatch.setattr(service, "execute_review_apply", execute_metadata)
        monkeypatch.setattr(
            service,
            "_apply_full_auto_filename_only",
            lambda *_a, **_k: {
                "changed": rename_mode == "filename",
                "operation_id": "filename-operation",
                "target_path": str(target),
            },
        )
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)

        preview = service.preview_full_auto([seeded.source_path])
        result = service.execute_full_auto(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
    finally:
        service.close()

    assert result["artwork_retry_required_count"] == 1
    assert result["attention_count"] == 1
    assert result["items"][0]["artwork_retry_required"] is True
    assert result["items"][0]["requires_attention"] is True
    assert "temporary artwork outage" in result["items"][0]["warnings"][0]
    expected = target if rename_mode in {"metadata", "filename"} else seeded.source_path
    assert result["artwork_retry_paths"] == [str(expected)]
    assert result["items"][0]["artwork_retry_paths"] == [str(expected)]


@pytest.mark.parametrize(
    ("renamed", "failed_other"), [(False, False), (True, False), (False, True)]
)
def test_full_auto_partial_artwork_failure_does_not_count_failed_current_path_as_embedded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, renamed: bool, failed_other: bool
) -> None:
    root = tmp_path / "beatneat-uat-Maße"
    seeded = seed_synthetic_uat(root)
    neighbor = tmp_path / "beatneat-uat-Masse" / seeded.source_path.relative_to(root)
    failed = neighbor if failed_other else seeded.source_path
    embedded = seeded.source_path if failed_other else neighbor
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        review_item = service._review_queue_item(seeded.source_path)
        assert review_item is not None
        eligible = replace(
            review_item,
            review_state="required",
            current_artwork_count=0,
            reason="High-confidence provider evidence agrees with the explicit filename.",
        )
        monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 1})
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (eligible, False))
        monkeypatch.setattr(service, "approve", lambda *_a, **_k: {"approved": True})
        monkeypatch.setattr(
            service,
            "discover_artwork",
            lambda *_a, **_k: {
                "recommended_candidate": {"image": {"image_id": 42, "provider_key": "itunes"}}
            },
        )
        monkeypatch.setattr(
            service,
            "_preview_artwork_embed",
            lambda *_a, **_k: {"confirmation_id": "artwork-plan"},
        )
        monkeypatch.setattr(
            service,
            "execute_artwork_embed",
            lambda *_a, **_k: {
                "receipts": [{"source_path": str(embedded), "operation_id": "sibling-op"}],
                "failed_paths": [str(failed), str(tmp_path / "other-failed.mp3")],
                "projection_pending_paths": [],
            },
        )
        monkeypatch.setattr(
            automation_module, "_review_item_has_metadata_changes", lambda _item: False
        )
        # 0.7.96 part A: written track numbers are a tag change of their own; none here.
        monkeypatch.setattr(automation_module, "_positions_change", lambda *_a: False)
        target = seeded.source_path.with_name("Renamed.mp3")
        monkeypatch.setattr(
            service,
            "_apply_full_auto_filename_only",
            lambda *_a, **_k: {
                "changed": renamed,
                "operation_id": "filename-operation",
                "target_path": str(target),
            },
        )
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)

        preview = service.preview_full_auto([seeded.source_path])
        result = service.execute_full_auto(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
    finally:
        service.close()

    assert result["artwork_embedded_count"] == int(failed_other)
    assert result["artwork_retry_required_count"] == 1
    assert result["items"][0]["artwork_embedded"] is failed_other
    assert result["items"][0]["outcome"] == ("applied" if renamed or failed_other else "no_changes")
    assert result["artwork_retry_paths"] == [
        str(target if renamed else failed),
        str(tmp_path / "other-failed.mp3"),
    ]


@pytest.mark.parametrize("write_kind", ["none", "metadata", "filename"])
def test_full_auto_preserves_an_existing_field_locked_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, write_kind: str
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-locked-approval")
    service = AutomationService.open(seeded.app_paths)
    plex_calls = []
    classical_apply_flags = []
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "classical_work_tags": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        review_item = service._review_queue_item(seeded.source_path)
        assert review_item is not None
        locked = replace(
            review_item,
            review_state="approved",
            proposed_title=review_item.current_title or review_item.proposed_title,
            proposed_artist=review_item.current_artist or review_item.proposed_artist,
            current_album_artist=review_item.current_artist or review_item.proposed_artist,
            proposed_album=review_item.current_album,
            proposed_date=review_item.current_date,
            proposed_genre=review_item.current_genre,
            proposed_composer=review_item.current_composer,
            proposed_producer=review_item.current_producer,
            proposed_publisher=review_item.current_publisher,
            current_artwork_count=1,
        )
        monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {"requested": 1})
        monkeypatch.setattr(
            service,
            "_full_auto_review_selection",
            lambda _path: (locked, True),
        )
        monkeypatch.setattr(
            service,
            "approve",
            lambda *_args, **_kwargs: pytest.fail(
                "Full Auto must not renew and discard an existing field-locked approval."
            ),
        )
        target = seeded.source_path.with_name("Renamed identity.mp3")
        monkeypatch.setattr(
            automation_module,
            "_review_item_has_metadata_changes",
            lambda _: write_kind == "metadata",
        )
        monkeypatch.setattr(
            service,
            "preview_review_apply",
            lambda *_a, **kwargs: (
                classical_apply_flags.append(kwargs.get("include_classical_tags"))
                or {
                    "confirmation_id": "preview",
                    "source_removal_confirmation_id": None,
                }
            ),
        )
        monkeypatch.setattr(
            service,
            "execute_review_apply",
            lambda *_a, **kwargs: (
                classical_apply_flags.append(kwargs.get("include_classical_tags"))
                or {
                    "operation_id": "metadata-op",
                    "target_path": str(seeded.source_path),
                }
            ),
        )
        monkeypatch.setattr(
            service,
            "_apply_full_auto_filename_only",
            lambda *_a, **_k: {
                "changed": write_kind == "filename",
                "operation_id": "filename-op",
                "target_path": str(target),
            },
        )
        monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
        monkeypatch.setattr(
            service,
            "_automatic_plex_after_apply",
            lambda paths, **kwargs: plex_calls.append((paths, kwargs)),
        )

        preview = service.preview_full_auto([seeded.source_path])
        result = service.execute_full_auto(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
    finally:
        service.close()

    assert classical_apply_flags == ([False, False] if write_kind == "metadata" else [])
    assert result["failed_count"] == 0
    assert result["approved_count"] == 1
    assert result["items"][0]["release_preserved"] is True
    assert result["items"][0]["proposed"]["album"] == locked.current_album
    assert not result["items"][0]["artwork_embedded"]
    if write_kind == "none":
        assert plex_calls == []
    else:
        expected = target if write_kind == "filename" else seeded.source_path
        assert len(plex_calls) == 1 and plex_calls[0][0] == [expected]
        assert plex_calls[0][1]["allowed_fields_by_path"] == {
            normalize_path(expected): {"title", "artist"}
        }


@pytest.mark.parametrize("count", [1, 12, 13, 23])
def test_full_auto_prepares_exact_cohorts_concurrently_but_keeps_decisions_ordered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, count: int
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "full-auto-cohorts"))
    paths = [tmp_path / f"track-{index:02}.mp3" for index in range(count)]
    processing_calls: list[list[Path]] = []
    try:
        monkeypatch.setattr(
            service,
            "preview_full_auto",
            lambda _paths: {
                "preview_id": "confirmed",
                "confirmation_id": "confirmed",
                "preview": {"paths": [str(path) for path in paths]},
            },
        )
        monkeypatch.setattr(
            service,
            "process_library",
            lambda selected, **_kwargs: (
                processing_calls.append(list(selected)) or {"requested": len(selected)}
            ),
        )
        monkeypatch.setattr(service, "_inventory_records", lambda *_a, **_k: [])
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (None, False))
        monkeypatch.setattr(
            service,
            "_full_auto_expected_outcome",
            lambda _path: {
                "outcome": "no_changes",
                "requires_attention": False,
                "message": "Current values are already supported.",
            },
        )
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)

        result = service.execute_full_auto(paths, confirmation_id="confirmed")
    finally:
        service.close()

    assert [len(call) for call in processing_calls] == [count]
    assert [item["path"] for item in result["items"]] == [str(path) for path in paths]
    assert result["processed_count"] == count
    assert result["no_change_count"] == count


def test_full_auto_default_preparation_wave_keeps_provider_lanes_full_without_96_track_barrier(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "full-auto-default-wave"))
    paths = [tmp_path / f"track-{index:03}.mp3" for index in range(97)]
    processing_calls: list[list[Path]] = []
    try:
        monkeypatch.setattr(
            service,
            "preview_full_auto",
            lambda _paths: {
                "preview_id": "confirmed",
                "confirmation_id": "confirmed",
                "preview": {"paths": [str(path) for path in paths]},
            },
        )
        monkeypatch.setattr(
            service,
            "process_library",
            lambda selected, **_kwargs: (
                processing_calls.append(list(selected)) or {"requested": len(selected)}
            ),
        )
        monkeypatch.setattr(service, "_inventory_records", lambda *_a, **_k: [])
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (None, False))
        monkeypatch.setattr(
            service,
            "_full_auto_expected_outcome",
            lambda _path: {
                "outcome": "no_changes",
                "requires_attention": False,
                "message": "Current values are already supported.",
            },
        )
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)

        result = service.execute_full_auto(paths, confirmation_id="confirmed")
    finally:
        service.close()

    assert [len(call) for call in processing_calls] == [48, 48, 1]
    assert result["processed_count"] == 97
    assert result["failed_count"] == 0


def test_full_auto_isolates_failed_preparation_path_without_replaying_successes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "full-auto-bisect"))
    paths = [tmp_path / f"track-{index}.mp3" for index in range(8)]
    failing = paths[6]
    processing_calls: list[list[Path]] = []
    events: list[dict[str, object]] = []

    def process(selected: list[Path], **_kwargs: object) -> dict[str, int]:
        processing_calls.append(list(selected))
        if failing in selected:
            raise RuntimeError("synthetic cohort failure")
        return {"requested": len(selected)}

    try:
        monkeypatch.setattr(automation_module, "_FULL_AUTO_PREPARATION_BATCH_SIZE", 8)
        monkeypatch.setattr(
            service,
            "preview_full_auto",
            lambda _paths: {
                "preview_id": "confirmed",
                "confirmation_id": "confirmed",
                "preview": {"paths": [str(path) for path in paths]},
            },
        )
        monkeypatch.setattr(service, "process_library", process)
        monkeypatch.setattr(service, "_inventory_records", lambda *_a, **_k: [])
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (None, False))
        monkeypatch.setattr(
            service,
            "_full_auto_expected_outcome",
            lambda _path: {
                "outcome": "no_changes",
                "requires_attention": False,
                "message": "Current values are already supported.",
            },
        )
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)

        result = service.execute_full_auto(
            paths,
            confirmation_id="confirmed",
            event_callback=events.append,
        )
    finally:
        service.close()

    assert processing_calls[0] == paths
    assert sorted(processing_calls[1:]) == sorted([[path] for path in paths])
    assert result["processed_count"] == 7
    assert result["failed_count"] == 1
    assert result["timing"]["preparation_batches"][0]["isolation_split_count"] == 1
    assert [event["event"] for event in events].count("preparation_cohort_split") == 0
    assert [event["event"] for event in events].count("preparation_cohort_isolation") == 1
    isolated = [event for event in events if event["event"] == "preparation_path_isolated"]
    assert len(isolated) == 1
    assert isolated[0]["path"] == str(failing)
    assert isolated[0]["error_type"] == "RuntimeError"


@pytest.mark.parametrize(
    ("count", "wave"), [(24, 12), (25, 13), (31, 16), (32, 16), (48, 24), (96, 48)]
)
def test_full_auto_production_sized_chunk_enables_preparation_lookahead(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, count: int, wave: int
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "production-sized-lookahead"))
    paths = [tmp_path / f"track-{index}.mp3" for index in range(count)]
    next_started = Event()
    finish_next = Event()
    calls: list[list[Path]] = []
    decisions: list[Path] = []

    def process(selected: list[Path], **_kwargs: object) -> dict[str, int]:
        calls.append(list(selected))
        if selected[0] == paths[wave]:
            next_started.set()
            assert finish_next.wait(2.0)
        return {"requested": len(selected)}

    def outcome(path: Path) -> dict[str, object]:
        decisions.append(path)
        if path == paths[0]:
            assert next_started.wait(2.0), "the production-sized chunk had no lookahead"
            finish_next.set()
        return {"outcome": "no_changes", "requires_attention": False, "message": "Supported."}

    try:
        monkeypatch.setattr(
            service,
            "preview_full_auto",
            lambda _paths: {
                "preview_id": "confirmed",
                "confirmation_id": "confirmed",
                "preview": {"paths": [str(path) for path in paths]},
            },
        )
        monkeypatch.setattr(service, "process_library", process)
        monkeypatch.setattr(service, "_inventory_records", lambda *_a, **_k: [])
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (None, False))
        monkeypatch.setattr(service, "_full_auto_expected_outcome", outcome)
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
        result = service.execute_full_auto(paths, confirmation_id="confirmed")
    finally:
        finish_next.set()
        service.close()

    assert calls == [paths[:wave], paths[wave:]]
    assert decisions == paths
    assert result["failed_count"] == 0
    assert [b["count"] for b in result["timing"]["preparation_batches"]] == [wave, count - wave]


def test_full_auto_overlaps_next_preparation_wave_with_serial_decisions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "full-auto-overlap"))
    paths = [tmp_path / "track-1.mp3", tmp_path / "track-2.mp3"]
    second_started = Event()
    allow_second_to_finish = Event()
    decision_order: list[Path] = []

    def process(selected: list[Path], **_kwargs: object) -> dict[str, int]:
        if selected == [paths[1]]:
            second_started.set()
            assert allow_second_to_finish.wait(2.0)
        return {"requested": len(selected)}

    def outcome(path: Path) -> dict[str, object]:
        decision_order.append(path)
        if path == paths[0]:
            assert second_started.wait(2.0), "the next preparation wave did not overlap"
            allow_second_to_finish.set()
        return {
            "outcome": "no_changes",
            "requires_attention": False,
            "message": "Current values are already supported.",
        }

    try:
        monkeypatch.setattr(automation_module, "_FULL_AUTO_PREPARATION_BATCH_SIZE", 1)
        monkeypatch.setattr(
            service,
            "preview_full_auto",
            lambda _paths: {
                "preview_id": "confirmed",
                "confirmation_id": "confirmed",
                "preview": {"paths": [str(path) for path in paths]},
            },
        )
        monkeypatch.setattr(service, "process_library", process)
        monkeypatch.setattr(service, "_inventory_records", lambda *_a, **_k: [])
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (None, False))
        monkeypatch.setattr(service, "_full_auto_expected_outcome", outcome)
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)

        result = service.execute_full_auto(paths, confirmation_id="confirmed")
    finally:
        allow_second_to_finish.set()
        service.close()

    assert decision_order == paths
    assert result["failed_count"] == 0
    assert result["timing"]["preparation_overlap_seconds"] >= 0


def test_full_auto_capacity_stop_cancels_overlapped_preparation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "full-auto-capacity-cancel"))
    paths = [tmp_path / "track-1.mp3", tmp_path / "track-2.mp3"]
    second_started = Event()
    cancellation_observed = Event()
    assessment = automation_module.RecoveryCapacityAssessment(
        current_file_count=1,
        current_bytes=15_000,
        projected_file_count=2,
        projected_bytes=16_000,
        disk_total_bytes=100_000,
        disk_free_bytes=80_000,
        projected_disk_free_bytes=79_000,
        disk_free_percent=80.0,
        projected_disk_free_percent=79.0,
        minimum_free_percent=5,
        low_disk_warning=False,
        allowed=False,
        message="The configured recovery ceiling would be exceeded.",
    )

    def process(selected: list[Path], **kwargs: object) -> dict[str, int]:
        if selected == [paths[1]]:
            callback = kwargs.get("is_cancelled")
            assert callable(callback)
            second_started.set()
            for _ in range(200):
                if callback():
                    cancellation_observed.set()
                    break
                automation_module.time.sleep(0.01)
            assert cancellation_observed.is_set(), "lookahead did not observe the capacity stop"
        return {"requested": len(selected)}

    def filename_only(path: Path, **_kwargs: object) -> dict[str, object]:
        assert path == paths[0]
        assert second_started.wait(2.0), "the next preparation wave did not overlap"
        raise automation_module._RecoveryCapacityBlocked(assessment)

    try:
        monkeypatch.setattr(automation_module, "_FULL_AUTO_PREPARATION_BATCH_SIZE", 1)
        monkeypatch.setattr(
            service,
            "preview_full_auto",
            lambda _paths: {
                "preview_id": "confirmed",
                "confirmation_id": "confirmed",
                "preview": {"paths": [str(path) for path in paths]},
            },
        )
        monkeypatch.setattr(service, "process_library", process)
        monkeypatch.setattr(service, "_inventory_records", lambda *_a, **_k: [])
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (None, False))
        monkeypatch.setattr(
            service,
            "_full_auto_expected_outcome",
            lambda _path: {
                "outcome": "no_changes",
                "requires_attention": False,
                "message": "Current values are already supported.",
            },
        )
        monkeypatch.setattr(service, "_apply_full_auto_filename_only", filename_only)
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)

        result = service.execute_full_auto(paths, confirmation_id="confirmed")
    finally:
        service.close()

    assert cancellation_observed.is_set()
    assert result["count"] == 1
    assert result["recovery_capacity_required_count"] == 1
    assert result["stop_reason"] == "recovery_capacity_blocked"


def test_full_auto_lookahead_progress_never_regresses_behind_completed_decisions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "full-auto-progress"))
    paths = [tmp_path / f"track-{number}.mp3" for number in range(1, 4)]
    release_lookahead = Event()
    lookahead_reported = Event()
    events: list[dict[str, object]] = []

    def process(selected: list[Path], **kwargs: object) -> dict[str, int]:
        if selected == [paths[2]]:
            assert release_lookahead.wait(2.0)
            progress = kwargs.get("progress")
            assert callable(progress)
            progress(
                LibraryProcessingProgress(
                    stage="Identify & research",
                    completed=0,
                    total=1,
                    path=paths[2],
                    message="Lookahead remains active.",
                    active=True,
                )
            )
            lookahead_reported.set()
        return {"requested": len(selected)}

    def event_callback(event: dict[str, object]) -> None:
        events.append(event)
        if event.get("event") == "track_completed" and event.get("path") == str(paths[1]):
            release_lookahead.set()
            assert lookahead_reported.wait(2.0)

    try:
        monkeypatch.setattr(automation_module, "_FULL_AUTO_PREPARATION_BATCH_SIZE", 2)
        monkeypatch.setattr(
            service,
            "preview_full_auto",
            lambda _paths: {
                "preview_id": "confirmed",
                "confirmation_id": "confirmed",
                "preview": {"paths": [str(path) for path in paths]},
            },
        )
        monkeypatch.setattr(service, "process_library", process)
        monkeypatch.setattr(service, "_inventory_records", lambda *_a, **_k: [])
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (None, False))
        monkeypatch.setattr(
            service,
            "_full_auto_expected_outcome",
            lambda _path: {
                "outcome": "no_changes",
                "requires_attention": False,
                "message": "Current values are already supported.",
            },
        )
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)

        result = service.execute_full_auto(
            paths,
            confirmation_id="confirmed",
            event_callback=event_callback,
        )
    finally:
        release_lookahead.set()
        service.close()

    lookahead_events = [
        event
        for event in events
        if event.get("event") == "preparation_progress" and event.get("path") == str(paths[2])
    ]
    assert result["processed_count"] == 3
    assert lookahead_events
    assert min(int(event["completed"]) for event in lookahead_events) >= 2


def test_full_auto_coalesces_fast_provider_stage_counters_without_losing_eta_heartbeat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "full-auto-counter-coalesce"))
    path = tmp_path / "track.mp3"
    events: list[dict[str, object]] = []

    def process(_selected: list[Path], **kwargs: object) -> dict[str, int]:
        progress = kwargs.get("progress")
        assert callable(progress)
        for completed in (1, 2, 3):
            progress(
                LibraryProcessingProgress(
                    stage="Identify & research",
                    completed=completed,
                    total=3,
                    path=path,
                    message=f"Identification active · {completed} of 3 completed.",
                    active=True,
                    stage_completed=completed,
                    stage_total=3,
                )
            )
        return {"requested": 1}

    try:
        monkeypatch.setattr(
            service,
            "preview_full_auto",
            lambda _paths: {
                "preview_id": "confirmed",
                "confirmation_id": "confirmed",
                "preview": {"paths": [str(path)]},
            },
        )
        monkeypatch.setattr(service, "process_library", process)
        monkeypatch.setattr(service, "_inventory_records", lambda *_a, **_k: [])
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (None, False))
        monkeypatch.setattr(
            service,
            "_full_auto_expected_outcome",
            lambda _path: {
                "outcome": "no_changes",
                "requires_attention": False,
                "message": "Current values are already supported.",
            },
        )
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)

        result = service.execute_full_auto(
            [path],
            confirmation_id="confirmed",
            event_callback=events.append,
        )
    finally:
        service.close()

    counters = [
        event
        for event in events
        if event.get("event") == "preparation_progress"
        and event.get("pipeline_stage") == "Identify & research"
    ]
    assert result["processed_count"] == 1
    assert len(counters) == 1
    assert counters[0]["stage_completed"] == 1
    assert counters[0]["stage_total"] == 3


def test_full_auto_throttles_stagnant_provider_counters_but_emits_changed_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "full-auto-counter-stalls"))
    path = tmp_path / "track.mp3"
    events: list[dict[str, object]] = []
    clock = [100.0]

    def process(_selected: list[Path], **kwargs: object) -> dict[str, int]:
        progress = kwargs.get("progress")
        assert callable(progress)

        def report(completed: int) -> None:
            progress(
                LibraryProcessingProgress(
                    stage="Deep Research",
                    completed=completed,
                    total=42,
                    path=path,
                    message=f"Deep Research active · {completed} of 42 completed.",
                    active=True,
                    stage_completed=completed,
                    stage_total=42,
                )
            )

        report(13)
        clock[0] += 2.1
        report(13)
        clock[0] += 13.0
        report(13)
        clock[0] += 2.1
        report(14)
        return {"requested": 1}

    try:
        monkeypatch.setattr(automation_module.time, "monotonic", lambda: clock[0])
        monkeypatch.setattr(
            service,
            "preview_full_auto",
            lambda _paths: {
                "preview_id": "confirmed",
                "confirmation_id": "confirmed",
                "preview": {"paths": [str(path)]},
            },
        )
        monkeypatch.setattr(service, "process_library", process)
        monkeypatch.setattr(service, "_inventory_records", lambda *_a, **_k: [])
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (None, False))
        monkeypatch.setattr(
            service,
            "_full_auto_expected_outcome",
            lambda _path: {
                "outcome": "no_changes",
                "requires_attention": False,
                "message": "Current values are already supported.",
            },
        )
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)

        result = service.execute_full_auto(
            [path],
            confirmation_id="confirmed",
            event_callback=events.append,
        )
    finally:
        service.close()

    counters = [
        event
        for event in events
        if event.get("event") == "preparation_progress"
        and event.get("pipeline_stage") == "Deep Research"
    ]
    assert result["processed_count"] == 1
    assert [event["stage_completed"] for event in counters] == [13, 13, 14]


def test_full_auto_classifies_capacity_stops_and_emits_one_actionable_alert(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-capacity-alert")
    service = AutomationService.open(seeded.app_paths)
    events: list[dict[str, object]] = []
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
                "recovery_limit_mode": "disk_space",
                "recovery_max_bytes": 1,
                "path_update_mode": "keep_current",
            }
        )
        review_item = service._review_queue_item(seeded.source_path)
        assert review_item is not None
        eligible = replace(
            review_item,
            review_state="required",
            reason="High-confidence provider evidence agrees with the explicit filename.",
        )
        monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 1})
        monkeypatch.setattr(
            service,
            "_full_auto_review_selection",
            lambda _path: (eligible, True),
        )
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)

        preview = service.preview_full_auto([seeded.source_path])
        result = service.execute_full_auto(
            [seeded.source_path],
            confirmation_id=str(preview["confirmation_id"]),
            event_callback=events.append,
        )
    finally:
        service.close()

    assert result["failed_count"] == 0
    assert result["recovery_capacity_required_count"] == 1
    assert result["items"][0]["outcome"] == "recovery_capacity_required"
    assert result["cancelled"] is True
    assert result["stop_reason"] == "recovery_capacity_blocked"
    alerts = [event for event in events if event["event"] == "recovery_capacity_blocked"]
    assert len(alerts) == 1
    assert "clear" in str(alerts[0]["message"]).casefold()
    assert "recovery" in str(alerts[0]["message"]).casefold()


def test_full_auto_review_lookup_uses_one_exact_path_query(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "full-auto-exact-review"))
    source = (tmp_path / "exact.mp3").absolute()
    expected = object()
    calls: list[Path] = []

    def exact_lookup(_repository: object, path: Path) -> object:
        calls.append(path)
        return expected

    monkeypatch.setattr(
        IdentificationReviewRepository,
        "get_queue_item",
        exact_lookup,
        raising=False,
    )
    monkeypatch.setattr(
        IdentificationReviewRepository,
        "list_queue",
        lambda *_args, **_kwargs: pytest.fail(
            "Full Auto must not page the complete Review queue for one exact path."
        ),
    )
    try:
        result = service._review_queue_item(source)
    finally:
        service.close()

    assert result is expected
    assert calls == [source]


@pytest.mark.parametrize("verified", [True, False])
@pytest.mark.parametrize("provider", ["independent-original-album", "musicbrainz-deep-research"])
def test_full_auto_same_album_proof_repairs_plex_without_media_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, verified: bool, provider: str
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-independent-same-album")
    tags = ID3(seeded.source_path)
    tags.add(TDRC(encoding=3, text=["2004-11-30"]))
    tags.save(seeded.source_path)
    original_bytes = seeded.source_path.read_bytes()
    service = AutomationService.open(seeded.app_paths)
    plex_calls: list[list[Path]] = []
    try:
        service.scan(selected_files=[seeded.source_path])
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            assert inventory is not None
            # The seed's proposal stays with a changed file until its new lookup. This is it.
            inventory.current_identification_run_id = None
            IdentificationReviewRepository(session).replace_candidates(
                seeded.source_path,
                (
                    CandidateProposal(
                        provider=provider,
                        provider_recording_id="itunes-track-7",
                        provider_release_id="itunes-collection-8",
                        title=inventory.title,
                        artist=inventory.artist,
                        album=inventory.album,
                        release_group_id="release-group"
                        if provider == "musicbrainz-deep-research"
                        else None,
                        release_date="2004-11-30",
                        original_release_date="2004-11-30",
                        edition="Official",
                        source_url=None,
                        confidence_score=0.98,
                        recording_confidence_score=0.98,
                        release_confidence_score=(
                            0.44999999999999996 if provider == "musicbrainz-deep-research" else 0.50
                        ),
                        rank=1,
                        query_summary=(
                            "original-album verification v18; precision-guards policy v1; "
                            + (
                                (
                                    "independent structured catalog evidence. "
                                    if provider == "musicbrainz-deep-research"
                                    else "independent studio album proof v1. "
                                )
                                if verified
                                else ""
                            )
                            + "Human review remains required."
                        ),
                        retrieved_at=datetime.now(UTC),
                    ),
                ),
            )
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
                "backup_strategy": "database_history",
                "path_update_mode": "keep_current",
                "plex_enabled": True,
                "plex_sync_mode": "automatic",
            }
        )
        monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 1})
        monkeypatch.setattr(
            automation_module, "_full_auto_integrity_audit_is_current", lambda _: True
        )

        def forbidden(*_a, **_k):
            pytest.fail("Exact media no-op must not write tags, artwork or filenames")

        monkeypatch.setattr(service, "discover_artwork", forbidden)
        monkeypatch.setattr(service, "preview_review_apply", forbidden)
        monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
        monkeypatch.setattr(
            service,
            "_automatic_plex_after_apply",
            lambda paths, **_kwargs: plex_calls.append(paths),
        )
        preview = service.preview_full_auto([seeded.source_path])
        result = service.execute_full_auto(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
        assert result["failed_count"] == 0
        item = result["items"][0]
        assert item["outcome"] == "no_changes"
        assert bool(item.get("release_preserved")) is not verified
        assert plex_calls == ([[seeded.source_path]] if verified else [])
        assert not item.get("metadata_operation_id") and not item.get("artwork_operation_ids")
        assert not item.get("filename_operation_id")
        assert seeded.source_path.read_bytes() == original_bytes
        # A saved automatic identity-only approval must retain its release boundary
        # on replay, not turn unchanged tags into canonical Plex authority.
        replay_preview = service.preview_full_auto([seeded.source_path])
        replay = service.execute_full_auto(
            [seeded.source_path], confirmation_id=str(replay_preview["confirmation_id"])
        )
        assert replay["failed_count"] == 0
        assert bool(replay["items"][0].get("release_preserved")) is not verified
        assert plex_calls == ([[seeded.source_path]] * 2 if verified else [])
        assert seeded.source_path.read_bytes() == original_bytes
    finally:
        service.close()


@pytest.mark.parametrize("origin", ["full_auto", "manual"])
@pytest.mark.parametrize("same_album", [True, False])
def test_full_auto_reconstructs_automatic_release_lock_after_restart(
    tmp_path: Path, origin: str, same_album: bool
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-restarted-release-lock")
    service = AutomationService.open(seeded.app_paths)
    original_bytes = seeded.source_path.read_bytes()
    try:
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert inventory is not None and candidate is not None
            candidate.title = inventory.title
            candidate.artist = inventory.artist
            candidate.album = inventory.album if same_album else "Unproven Original Album"
            candidate.provider = "musicbrainz-deep-research"
            candidate.provider_recording_id = "recording-id"
            candidate.provider_release_id = "release-id"
            candidate.release_group_id = "release-group-id"
            candidate.edition = "Official"
            candidate.release_date = "2000"
            candidate.original_release_date = "2000"
            candidate.recording_confidence_score = 0.83
            candidate.confidence_score = 0.83
            candidate.release_confidence_score = 0.49
            candidate.query_summary = (
                "original-album verification v18; precision-guards policy v1"
                "; canonical primary Album release context; "
                "independent structured catalog evidence. Human review remains required."
            )
            candidate_id = candidate.id
        service.approve(
            seeded.source_path,
            candidate_id,
            lock_album=True,
            lock_date=True,
            lock_genre=True,
            lock_composer=True,
            lock_producer=True,
            lock_publisher=True,
            decision_origin=origin,
        )
        with service.session_factory() as session:
            before = IdentificationReviewRepository(session).get_approved_decision(
                seeded.source_path, candidate_id
            )
        assert before is not None
    finally:
        service.close()
    service = AutomationService.open(seeded.app_paths)
    try:
        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
        assert item is not None and item.review_state == "approved"
        assert release_preserved is (origin == "full_auto")
        assert item.proposed_album == item.current_album
        with service.session_factory() as session:
            after = IdentificationReviewRepository(session).get_approved_decision(
                seeded.source_path, candidate_id
            )
        assert after is not None and after.id == before.id
        assert seeded.source_path.read_bytes() == original_bytes
    finally:
        service.close()


def test_full_auto_treats_unverified_no_action_as_success_without_republishing_to_plex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-no-change")
    service = AutomationService.open(seeded.app_paths)
    plex_calls: list[list[Path]] = []
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
                "plex_enabled": True,
                "plex_sync_mode": "automatic",
            }
        )
        monkeypatch.setattr(
            automation_module,
            "_full_auto_integrity_audit_is_current",
            lambda _record: True,
        )
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            assert inventory is not None
            inventory.review_state = "not_ready"
            inventory.identification_state = "identified"
            inventory.provider_lookup_state = "completed"
            inventory.unresolved_reason = (
                "Provider identification matches current managed tags and existing artwork."
            )
        monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {"requested": 1})
        monkeypatch.setattr(service, "_review_queue_item", lambda _path: None)
        monkeypatch.setattr(
            service,
            "_automatic_plex_after_apply",
            lambda paths, **_kwargs: (
                plex_calls.append(paths)
                or {
                    "status": "accepted",
                    "verification": {
                        "items": [
                            {
                                "source_path": str(seeded.source_path.absolute()),
                                "status": "synchronized",
                            }
                        ]
                    },
                }
            ),
        )
        preview = service.preview_full_auto([seeded.source_path])

        result = service.execute_full_auto(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
    finally:
        service.close()

    assert result["failed_count"] == 0
    assert result["no_change_count"] == 1
    assert result["items"][0]["outcome"] == "no_changes"
    assert "plex_sync_status" not in result["items"][0]
    assert plex_calls == []


@pytest.mark.parametrize("with_companion", [False, True])
def test_full_auto_uses_saved_filename_settings_for_no_change_tracks_and_can_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, with_companion: bool
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-filename")
    sidecar = seeded.source_path.with_suffix(".lrc")
    if with_companion:
        sidecar.write_bytes(b"synthetic lyrics")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
                "path_update_mode": "standardized",
                "naming_template": "{artist} - {title}.mp3",
            }
        )
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            assert inventory is not None
            inventory.review_state = "not_ready"
            inventory.identification_state = "identified"
            inventory.provider_lookup_state = "completed"
        monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {"requested": 1})
        monkeypatch.setattr(service, "_review_queue_item", lambda _path: None)
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)

        preview = service.preview_full_auto([seeded.source_path])
        assert preview["preview"]["settings"]["naming_source"] == "saved_settings"
        assert preview["preview"]["settings"]["naming_template"] == ("{artist} - {title}.mp3")
        if with_companion:
            plans = preview["preview"]["companion_moves"]
            assert len(plans) == 1
            assert plans[0]["companions"][0]["source"]["path"] == str(sidecar)
            status = sidecar.stat()
            sidecar.write_bytes(b"different lyrics")
            os.utime(sidecar, ns=(status.st_atime_ns, status.st_mtime_ns))
            with pytest.raises(ValueError, match="current exact batch"):
                service.execute_full_auto(
                    [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
                )
            assert seeded.source_path.is_file()
            sidecar.write_bytes(b"synthetic lyrics")
            preview = service.preview_full_auto([seeded.source_path])
        override = service.invoke(
            "library.full_auto.preview",
            {
                "paths": [str(seeded.source_path)],
                "naming_template": "{title}.mp3",
                "path_update_mode": "standardized",
            },
        )
        assert override["preview"]["settings"]["naming_source"] == "request_override"
        assert override["preview_id"] != preview["preview_id"]

        result = service.execute_full_auto(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
        item = result["items"][0]
        target = Path(item["target_path"])
        assert item["outcome"] == "applied"
        assert isinstance(item["filename_operation_id"], str)
        assert result["applied_count"] == 1
        assert not seeded.source_path.exists()
        assert target.name == "MP3 Cleaner UAT - Synthetic Source.mp3"
        assert target.is_file()
        if with_companion:
            assert not sidecar.exists()
            assert target.with_suffix(".lrc").read_bytes() == b"synthetic lyrics"
            assert item["companions"][0]["target_path"] == str(target.with_suffix(".lrc"))

        undo_preview = service.preview_full_auto_item_undo(
            metadata_operation_id=None,
            filename_operation_id=item["filename_operation_id"],
            artwork_operation_ids=[],
        )
        undo = service.execute_full_auto_item_undo(
            metadata_operation_id=None,
            filename_operation_id=item["filename_operation_id"],
            artwork_operation_ids=[],
            confirmation_id=str(undo_preview["confirmation_id"]),
        )
        assert undo["operation_count"] == 1
        assert seeded.source_path.is_file()
        assert not target.exists()
        if with_companion:
            assert sidecar.read_bytes() == b"synthetic lyrics"
            assert not target.with_suffix(".lrc").exists()
    finally:
        service.close()


def test_full_auto_late_filename_companion_holds_only_its_song(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-late-filename")
    source = seeded.source_path
    original = source.read_bytes()
    sidecar = source.with_suffix(".lrc")
    other = source.with_name("Second.mp3")
    shutil.copy2(source, other)
    tags = ID3(other)
    tags.setall("TIT2", [TIT2(encoding=3, text=["Second Song"])])
    tags.save(other)
    service = AutomationService.open(seeded.app_paths)
    try:
        assert service.scan(selected_files=[other])["files_seen"] == 1
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "path_update_mode": "standardized",
                "naming_template": "{artist} - {title}.mp3",
            }
        )
        with service.session_factory.begin() as session:
            IdentificationReviewRepository(session).replace_candidates(
                other,
                (
                    CandidateProposal(
                        provider="synthetic",
                        provider_recording_id="synthetic-second",
                        provider_release_id="synthetic-release",
                        title="Second Song",
                        artist="MP3 Cleaner UAT",
                        album=inspect_mp3(other).metadata.album,
                        release_group_id="synthetic-release-group",
                        release_date="2026-01-01",
                        original_release_date="2026-01-01",
                        edition="Synthetic",
                        source_url=None,
                        confidence_score=0.95,
                        rank=1,
                        query_summary="Synthetic second song",
                        retrieved_at=datetime.now(UTC),
                    ),
                ),
            )
            for inventory in session.scalars(select(InventoryRecordModel)):
                inventory.review_state = "not_ready"
                inventory.identification_state = "identified"
                inventory.provider_lookup_state = "completed"

        def research(*_args, **_kwargs):
            if not sidecar.exists():
                sidecar.write_bytes(b"new lyrics")
            return {"requested": 2}

        monkeypatch.setattr(service, "process_library", research)
        monkeypatch.setattr(service, "_review_queue_item", lambda _path: None)
        paths = [str(source), str(other)]
        preview = service.invoke("library.full_auto.preview", {"paths": paths})
        assert "companion_moves" not in preview["preview"]
        result = service.invoke(
            "library.full_auto.execute",
            {"paths": paths, "confirmation_id": preview["confirmation_id"]},
        )
        assert result["failed_count"] == 0 and result["applied_count"] == 1, [
            (item["outcome"], item["warnings"]) for item in result["items"]
        ]
        assert result["companion_review_count"] == 1
        assert source.read_bytes() == original and sidecar.read_bytes() == b"new lyrics"
        assert not other.exists() and other.with_name("MP3 Cleaner UAT - Second Song.mp3").exists()
        held = next(item for item in result["items"] if item["path"] == str(source))
        assert held["outcome"] == "companion_review_required"
        assert held["filename_operation_id"] is None
        planned = held["companion_review"]
        assert planned["companions"][0]["source"]["path"] == str(sidecar)
        retry = service.preview_full_auto([source])
        assert retry["preview"]["companion_moves"][0]["companions"] == planned["companions"]
        status = sidecar.stat()
        sidecar.write_bytes(b"bad lyrics")
        os.utime(sidecar, ns=(status.st_atime_ns, status.st_mtime_ns))
        with pytest.raises(ValueError, match="current exact batch"):
            service.execute_full_auto([source], confirmation_id=retry["confirmation_id"])
        assert source.read_bytes() == original and sidecar.read_bytes() == b"bad lyrics"
    finally:
        service.close()


@pytest.mark.parametrize("already_approved", [False, True])
@pytest.mark.parametrize("companion_name", [".lrc", "Folder.jpg"])
def test_full_auto_metadata_carries_only_companions_bound_before_identification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, already_approved: bool, companion_name: str
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-plan-companions")
    source = seeded.source_path
    original = source.read_bytes()

    def companion_of(path: Path) -> Path:
        return (
            path.with_suffix(companion_name)
            if companion_name == ".lrc"
            else path.with_name(companion_name)
        )

    sidecar = companion_of(source)
    sidecar.write_bytes(b"Synthetic exact companion bytes")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "path_update_mode": "standardized",
                "naming_template": "{artist}/{title}.mp3",
                "backup_strategy": "database_history",
            }
        )
        approve = service.approve
        if already_approved:
            approve(source, seeded.candidate_id, lock_album=True)
        review = service._review_queue_item(source)
        assert review is not None
        review = replace(
            review,
            proposed_album=review.current_album,
            current_artwork_count=1,
            review_state="approved",
        )

        def research(*_args, **_options):
            if not already_approved:
                approve(source, seeded.candidate_id, lock_album=True)
            return {"requested": 1}

        monkeypatch.setattr(service, "process_library", research)
        monkeypatch.setattr(service, "discover_artwork", lambda *_a, **_k: {})
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (review, True))
        preview = service.preview_full_auto([source])
        plans = preview["preview"]["companion_moves"]
        assert any(plan["route"] == "approved_metadata" for plan in plans) is already_approved
        result = service.execute_full_auto(
            [source], confirmation_id=str(preview["confirmation_id"])
        )
        assert result["failed_count"] == 0
        item = result["items"][0]
        if not already_approved:
            assert item["outcome"] == "companion_review_required", item
            assert item["requires_attention"] and not item["applied"]
            assert "Full Auto" in item["path_change_hold"]
            assert result["companion_review_paths"] == [str(source)]
            assert item["metadata_operation_id"] is None
            assert source.read_bytes() == original
            assert sidecar.read_bytes() == b"Synthetic exact companion bytes"
            pending = item["companion_review"]
            destination = Path(pending["target_path"])
            assert destination != source and not destination.exists()
            assert pending["companions"][0]["target_path"] == str(companion_of(destination))
            retry = service.preview_full_auto([source])
            assert retry["confirmation_id"] != preview["confirmation_id"]
            assert any(
                plan["target_path"] == str(destination)
                and plan["companions"] == pending["companions"]
                for plan in retry["preview"]["companion_moves"]
            )
            with pytest.raises(ValueError, match="current exact batch"):
                service.execute_full_auto([source], confirmation_id=preview["confirmation_id"])
            monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 1})
            result = service.execute_full_auto([source], confirmation_id=retry["confirmation_id"])
            item = result["items"][0]
        assert isinstance(item["metadata_operation_id"], str), item
        target = Path(item["target_path"])
        assert inspect_mp3(target).metadata.title == "Synthetic Verified Title"
        assert target != source and not source.exists()
        assert not sidecar.exists()
        assert companion_of(target).read_bytes() == b"Synthetic exact companion bytes"
        assert item["backup_retained"] is True
        service.undo_review_apply(item["metadata_operation_id"])
        assert source.read_bytes() == original
        assert sidecar.read_bytes() == b"Synthetic exact companion bytes"
    finally:
        service.close()


@pytest.mark.parametrize("metadata_route", [False, True])
@pytest.mark.parametrize(
    ("undo_scope", "change_first_target"),
    [
        ("track", False),
        ("track", True),
        ("album", False),
        ("album", True),
        ("album_without_images", False),
        ("album_stop_continue", False),
    ],
)
def test_full_auto_binds_all_known_album_departures_before_carrying_shared_images(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    change_first_target: bool,
    metadata_route: bool,
    undo_scope: str,
) -> None:
    from beatneat.application.file_projection import FileProjectionService
    from beatneat.application.filename_rename import FilenameRenameError, FilenameRenameService
    from beatneat.application.metadata_mutation import MetadataMutationError

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-album-group")
    first = seeded.source_path
    second = first.with_name("Synthetic Second Source.mp3")
    shutil.copy2(first, second)
    tags = ID3(second)
    tags.setall("TIT2", [TIT2(encoding=3, text=["Synthetic Second"])])
    tags.save(second)
    images = {
        first.with_name("Folder.jpg"): b"Synthetic folder cover",
        first.with_name("back.png"): b"Synthetic back cover",
        first.with_name("disc1.jpg"): b"Synthetic disc image",
    }
    group_enabled = undo_scope != "track"
    if undo_scope == "album_without_images":
        images = {}
    for path, content in images.items():
        path.write_bytes(content)
    service = AutomationService.open(seeded.app_paths)
    try:
        assert service.scan(selected_files=[second])["files_seen"] == 1
        with service.session_factory.begin() as session:
            second_candidate = IdentificationReviewRepository(session).replace_candidates(
                second,
                (
                    CandidateProposal(
                        provider="synthetic",
                        provider_recording_id="full-auto-album-group-two",
                        provider_release_id="full-auto-album-group-release",
                        title="Verified Synthetic Second" if metadata_route else "Synthetic Second",
                        artist="MP3 Cleaner UAT",
                        album=inspect_mp3(second).metadata.album,
                        release_group_id="full-auto-album-group-test",
                        release_date="2026-01-01",
                        original_release_date="2026-01-01",
                        edition="Synthetic album",
                        source_url=None,
                        confidence_score=0.94,
                        rank=1,
                        query_summary="Offline Full Auto album fixture.",
                        retrieved_at=datetime.now(UTC),
                    ),
                ),
            )[0]
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "path_update_mode": "standardized",
                "naming_template": "{artist}/{title}.mp3",
            }
        )
        if group_enabled:
            service.update_settings({"full_auto_album_move_undo": True})
        monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 2})
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
        if metadata_route:
            service.approve(first, seeded.candidate_id, lock_album=True)
            service.approve(second, second_candidate.id, lock_album=True)
            reviews = {}
            for source in (first, second):
                review = service._review_queue_item(source)
                assert review is not None
                reviews[source] = replace(review, current_artwork_count=1)
            monkeypatch.setattr(
                service, "_full_auto_review_selection", lambda path: (reviews[path], True)
            )
            monkeypatch.setattr(service, "discover_artwork", lambda *_a, **_k: {})
        else:
            with service.session_factory.begin() as session:
                for inventory in session.scalars(select(InventoryRecordModel)):
                    inventory.review_state = "not_ready"
                    inventory.identification_state = "identified"
                    inventory.provider_lookup_state = "completed"
            monkeypatch.setattr(service, "_review_queue_item", lambda _path: None)
        if group_enabled:
            partial = service.preview_full_auto([first])
            assert not partial["preview"].get("album_undo_groups")
        preview = service.preview_full_auto([first, second])
        if group_enabled:
            (expected_group,) = preview["preview"]["album_undo_groups"]
            assert len(expected_group) == 2
        if not images:
            expected_first, expected_last = expected_group
            grouped = {
                "path": expected_last["source"]["path"],
                "target_path": expected_last["target_path"],
                "companions": [],
                "folder_departures": [expected_first],
            }
        else:
            grouped = next(
                plan
                for plan in preview["preview"]["companion_moves"]
                if plan.get("folder_departures")
            )
        assert {move["source"]["path"] for move in grouped["companions"]} == {
            str(path) for path in images
        }
        leader = Path(grouped["path"])
        previous = Path(grouped["folder_departures"][0]["source"]["path"])
        leader_target = Path(grouped["target_path"])
        previous_target = Path(grouped["folder_departures"][0]["target_path"])
        if change_first_target:
            changed = False

            def change_previous() -> None:
                nonlocal changed
                if previous_target.is_file() and not changed:
                    original = previous_target.read_bytes()
                    file_stat = previous_target.stat()
                    previous_target.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
                    os.utime(previous_target, ns=(file_stat.st_atime_ns, file_stat.st_mtime_ns))
                    changed = True

            if metadata_route:
                project = FileProjectionService.project

                def change_after_projection(projection, operation_id):
                    receipt = project(projection, operation_id)
                    change_previous()
                    return receipt

                monkeypatch.setattr(FileProjectionService, "project", change_after_projection)
            else:
                rename = FilenameRenameService.execute

                def change_after_move(executor, plan, **options):
                    receipt = rename(executor, plan, **options)
                    change_previous()
                    return receipt

                monkeypatch.setattr(FilenameRenameService, "execute", change_after_move)
        result = service.execute_full_auto(
            [first, second], confirmation_id=preview["confirmation_id"]
        )
        assert previous_target.is_file() and not previous.exists()
        if change_first_target:
            assert not result.get("album_undo_groups")
            refused = next(item for item in result["items"] if item["path"] == str(leader))
            assert "earlier audio owner" in str((refused.get("error"), refused["warnings"]))
            assert leader.is_file() and not leader_target.exists()
            for path, content in images.items():
                assert path.read_bytes() == content
            return
        assert result["applied_count"] == 2, [
            (item["outcome"], item.get("path_change_hold"), item.get("error"), item.get("warnings"))
            for item in result["items"]
        ]
        assert leader_target.is_file() and not leader.exists()
        for path, content in images.items():
            assert not path.exists()
            assert (leader_target.parent / path.name).read_bytes() == content
        if group_enabled:
            (album_group,) = result["album_undo_groups"]
            group_id = album_group["group_id"]
            undo = service.invoke("library.full_auto.album_undo.preview", {"group_id": group_id})
            assert [row["target"] for row in undo["moves"]] == [str(leader), str(previous)]
            with pytest.raises(ValueError, match="confirmation"):
                service.invoke(
                    "library.full_auto.album_undo.execute",
                    {"group_id": group_id, "confirmation_id": "0" * 64},
                )
            original = previous_target.read_bytes()
            previous_target.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
            with pytest.raises(ValueError, match="changed"):
                service.invoke(
                    "library.full_auto.album_undo.execute",
                    {"group_id": group_id, "confirmation_id": undo["confirmation_id"]},
                )
            assert leader_target.is_file() and not leader.exists()
            previous_target.write_bytes(original)
            arguments = {"group_id": group_id, "confirmation_id": undo["confirmation_id"]}
            operation = "library.full_auto.album_undo.execute"
            if undo_scope == "album_stop_continue":
                restored_one, release = Event(), Event()
                undo_method = "undo_review_apply" if metadata_route else "undo_filename_rename"
                undo_track = getattr(service, undo_method)

                def pause_after_first(operation_id: str, **options: Any):
                    result = undo_track(operation_id, **options)
                    if operation_id == undo["moves"][0]["operation_id"]:
                        restored_one.set()
                        assert release.wait(20)
                    return result

                monkeypatch.setattr(service, undo_method, pause_after_first)
                service.operation_runs.background = True
                run_id = service.submit_operation_run(operation, arguments)["run_id"]
                try:
                    assert restored_one.wait(20)
                    service.stop_operation_run(run_id)
                finally:
                    release.set()
                stopped = service.get_operation_run(run_id, wait_seconds=20)
                assert stopped["status"] == "paused", stopped.get("error")
                assert stopped["result"]["restored_paths"] == [str(leader)]
                assert leader.is_file() and previous_target.is_file()
                with pytest.raises(ValueError, match="original album Undo"):
                    service.resume_operation_run(run_id, arguments={"group_id": "0" * 32})
                service.resume_operation_run(run_id)
                done = service.get_operation_run(run_id, wait_seconds=20)
                assert done["status"] == "completed", done.get("error")
                restored = done["result"]
            else:
                service.close()
                service = AutomationService.open(seeded.app_paths)
                restored = service.invoke(operation, arguments)
            assert restored["restored_paths"] == [str(leader), str(previous)]
            assert previous.is_file() and leader.is_file()
            assert not leader_target.exists() and not previous_target.exists()
            assert all(path.read_bytes() == content for path, content in images.items())
            with pytest.raises(ValueError, match="Undo"):
                service.invoke("library.full_auto.album_undo.preview", {"group_id": group_id})
            return
        assert not result.get("album_undo_groups")
        activities = service.invoke("history.activity", {})["entries"]
        assert any(
            track["path"] == str(leader_target) and "Undo this track last" in track["detail"]
            for entry in activities
            if entry["key"].startswith(("file:", "filename:", "workflow:"))
            for track in service.activity_row_detail(entry["key"])["tracks"]
        )
        for path in (previous, leader):
            item = next(item for item in result["items"] if item["path"] == str(path))
            undo_options = {
                "filename_operation_id": item["filename_operation_id"],
                "metadata_operation_id": item["metadata_operation_id"],
                "artwork_operation_ids": [],
            }
            undo = service.preview_full_auto_item_undo(**undo_options)
            if path == leader:
                extra = leader.with_name("Unconfirmed Synthetic Owner.mp3")
                shutil.copy2(leader_target, extra)
                with pytest.raises(
                    (FilenameRenameError, MetadataMutationError), match="ownership has changed"
                ):
                    service.execute_full_auto_item_undo(
                        **undo_options, confirmation_id=undo["confirmation_id"]
                    )
                assert extra.is_file() and leader_target.is_file()
                assert all((leader_target.parent / image.name).is_file() for image in images)
                extra.unlink()
                undo = service.preview_full_auto_item_undo(**undo_options)
            service.execute_full_auto_item_undo(
                **undo_options, confirmation_id=undo["confirmation_id"]
            )
            assert path.is_file()
        for path, content in images.items():
            assert path.read_bytes() == content
            assert not (leader_target.parent / path.name).exists()
    finally:
        service.close()


def test_full_auto_does_not_attach_plex_status_when_no_canonical_change_was_published(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-plex-attention")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
                "plex_enabled": True,
                "plex_sync_mode": "automatic",
            }
        )
        monkeypatch.setattr(
            automation_module,
            "_full_auto_integrity_audit_is_current",
            lambda _record: True,
        )
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            assert inventory is not None
            inventory.review_state = "not_ready"
            inventory.identification_state = "identified"
            inventory.provider_lookup_state = "completed"
            inventory.unresolved_reason = "Current managed tags are already correct."
        monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {"requested": 1})
        monkeypatch.setattr(service, "_review_queue_item", lambda _path: None)
        monkeypatch.setattr(
            service,
            "_automatic_plex_after_apply",
            lambda _paths, **_kwargs: {
                "status": "accepted",
                "verification": {
                    "items": [
                        {
                            "source_path": str(seeded.source_path.absolute()),
                            "status": "different",
                        }
                    ]
                },
            },
        )
        preview = service.preview_full_auto([seeded.source_path])

        result = service.execute_full_auto(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
    finally:
        service.close()

    assert result["items"][0]["outcome"] == "no_changes"
    assert "plex_sync_status" not in result["items"][0]
    assert result["items"][0]["requires_attention"] is False
    assert result["attention_count"] == 0


def test_full_auto_never_applies_a_candidate_marked_for_mandatory_human_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-human-review")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        review_item = service._review_queue_item(seeded.source_path)
        assert review_item is not None
        review_item = replace(
            review_item,
            review_state="required",
            reason=(
                "The proposed artist and title are a last-resort filename assumption. "
                "Human review remains required."
            ),
        )
        monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {"requested": 1})
        monkeypatch.setattr(
            service,
            "_full_auto_review_selection",
            lambda _path: (review_item, False),
        )
        monkeypatch.setattr(
            service,
            "approve",
            lambda *_args, **_kwargs: pytest.fail("mandatory Review candidate was approved"),
        )
        preview = service.preview_full_auto([seeded.source_path])

        result = service.execute_full_auto(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
    finally:
        service.close()

    assert result["failed_count"] == 0
    assert result["approved_count"] == 0
    assert result["applied_count"] == 0
    assert result["manual_release_review_count"] == 1
    assert result["items"][0]["requires_attention"] is True


def test_full_auto_defers_retryable_provider_outcome_without_counting_a_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-provider-retry")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
                "plex_enabled": True,
                "plex_sync_mode": "automatic",
            }
        )
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            assert inventory is not None
            inventory.review_state = "not_ready"
            inventory.identification_state = "failed"
            inventory.provider_lookup_state = "partial"
            inventory.unresolved_reason = "MusicBrainz returned HTTP 503 after bounded retries."
        monkeypatch.setattr(service, "_full_auto_source_health_outcome", lambda *_a, **_k: None)
        preparation_calls: list[list[Path]] = []
        monkeypatch.setattr(
            service,
            "process_library",
            lambda paths, **_kwargs: (
                preparation_calls.append(list(paths)) or {"requested": len(paths)}
            ),
        )
        monkeypatch.setattr(service, "_review_queue_item", lambda _path: None)
        monkeypatch.setattr(
            service,
            "_full_auto_expected_outcome",
            lambda _path: {
                "outcome": "provider_retry_queued",
                "requires_attention": False,
                "message": "A retryable provider outage remains queued.",
            },
        )
        monkeypatch.setattr(
            automation_module,
            "_full_auto_repair_first_paths",
            lambda _paths, **_kwargs: [],
        )
        monkeypatch.setattr(
            service,
            "_automatic_plex_after_apply",
            lambda *_args, **_kwargs: pytest.fail(
                "A deferred provider outcome must not be republished to Plex."
            ),
        )
        preview = service.preview_full_auto([seeded.source_path])

        result = service.execute_full_auto(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
    finally:
        service.close()

    assert result["failed_count"] == 0
    assert result["items"][0]["outcome"] == "provider_retry_queued", result["items"][0]
    assert result["provider_retry_queued_count"] == 1, result
    assert result["items"][0]["requires_attention"] is False
    assert preparation_calls == [[seeded.source_path]]


def test_full_auto_classifies_unreadable_source_without_guessing_or_writing(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-source-recovery")
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            assert inventory is not None
            inventory.metadata_state = "failed"
            inventory.fingerprint_state = "blocked"
            inventory.error_message = "Container could not be decoded."

        outcome = service._full_auto_source_health_outcome(seeded.source_path)
    finally:
        service.close()

    assert outcome is not None
    assert outcome["outcome"] == "source_recovery_required"
    assert outcome["requires_attention"] is True
    assert outcome["classification"]["status"] == "external_known_good_source_required"
    assert outcome["classification"]["automatic_restore_performed"] is False


def test_full_auto_preflight_skips_provider_research_for_unreadable_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-source-recovery-preflight")
    service = AutomationService.open(seeded.app_paths)
    events: list[dict[str, object]] = []
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            assert inventory is not None
            inventory.metadata_state = "failed"
            inventory.fingerprint_state = "blocked"
            inventory.error_message = "Container could not be decoded."
        monkeypatch.setattr(
            service,
            "process_library",
            lambda *_args, **_kwargs: pytest.fail(
                "Unreadable sources must be quarantined before provider research."
            ),
        )
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)

        preview = service.preview_full_auto([seeded.source_path])
        result = service.execute_full_auto(
            [seeded.source_path],
            confirmation_id=str(preview["confirmation_id"]),
            event_callback=events.append,
        )
    finally:
        service.close()

    assert result["source_recovery_preflight_count"] == 1
    assert result["source_recovery_required_count"] == 1
    assert result["processed_count"] == 0
    assert result["timing"]["source_recovery_preflight_seconds"] >= 0
    assert any(event["event"] == "source_recovery_preflight_completed" for event in events)


def test_full_auto_rechecks_source_health_after_bulk_integrity_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "full-auto-integrity-preflight"))
    source = (tmp_path / "became-unreadable.mp3").absolute()
    record = SimpleNamespace(path=source, recording_check_pending=False)
    audit_completed = False
    events: list[dict[str, object]] = []

    def audit(*_args: object, **_kwargs: object) -> object:
        nonlocal audit_completed
        audit_completed = True
        return SimpleNamespace(
            results=(object(),), passed=0, attention=1, failed=0, cancelled=False
        )

    def source_health(_source: Path, **_kwargs: object) -> dict[str, object] | None:
        if not audit_completed:
            return None
        return {
            "outcome": "source_recovery_required",
            "requires_attention": True,
            "classification": {"status": "external_known_good_source_required"},
            "message": "The bulk integrity audit found an unreadable source.",
        }

    monkeypatch.setattr(
        service,
        "preview_full_auto",
        lambda _paths: {
            "preview_id": "confirmed",
            "confirmation_id": "confirmed",
            "preview": {"paths": [str(source)]},
        },
    )
    monkeypatch.setattr(service, "_inventory_records", lambda *_a, **_k: [record])
    monkeypatch.setattr(service, "_full_auto_source_health_outcome", source_health)
    monkeypatch.setattr(automation_module.AudioIntegrityAuditService, "audit", audit)
    monkeypatch.setattr(
        automation_module,
        "_full_auto_integrity_audit_is_current",
        lambda _record: False,
    )
    monkeypatch.setattr(
        service,
        "process_library",
        lambda *_args, **_kwargs: pytest.fail(
            "Newly unreadable sources must be removed before provider preparation."
        ),
    )
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
    service.update_settings({"plex_enabled": True, "plex_sync_mode": "automatic"})
    try:
        result = service.execute_full_auto(
            [source],
            confirmation_id="confirmed",
            event_callback=events.append,
        )
    finally:
        service.close()

    assert result["failed_count"] == 0
    assert result["source_recovery_preflight_count"] == 1
    assert result["source_recovery_required_count"] == 1
    assert result["processed_count"] == 0
    assert any(event["event"] == "source_recovery_preflight_completed" for event in events)


def test_full_auto_bulk_rechecks_source_health_after_preparation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "post-preparation-health"))
    source = (tmp_path / "became-unreadable-during-preparation.mp3").absolute()
    record = SimpleNamespace(path=source, recording_check_pending=False)
    prepared = False
    events: list[dict[str, object]] = []

    def process(*_args: object, **_kwargs: object) -> dict[str, int]:
        nonlocal prepared
        prepared = True
        return {"requested": 1}

    def source_health(_source: Path, **_kwargs: object) -> dict[str, object] | None:
        if not prepared:
            return None
        return {
            "outcome": "source_recovery_required",
            "requires_attention": True,
            "classification": {"status": "external_known_good_source_required"},
            "message": "Preparation proved the exact source unreadable.",
        }

    monkeypatch.setattr(
        service,
        "preview_full_auto",
        lambda _paths: {
            "preview_id": "confirmed",
            "confirmation_id": "confirmed",
            "preview": {"paths": [str(source)]},
        },
    )
    monkeypatch.setattr(service, "_inventory_records", lambda *_a, **_k: [record])
    monkeypatch.setattr(service, "_full_auto_source_health_outcome", source_health)
    monkeypatch.setattr(service, "process_library", process)
    monkeypatch.setattr(
        service,
        "_full_auto_review_selection",
        lambda _path: pytest.fail("Unreadable source reached the decision query."),
    )
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
    try:
        result = service.execute_full_auto(
            [source], confirmation_id="confirmed", event_callback=events.append
        )
    finally:
        service.close()

    assert result["source_recovery_preflight_count"] == 1
    assert result["source_recovery_required_count"] == 1
    assert any(
        event["event"] == "source_recovery_preflight_completed"
        and event.get("phase") == "post_preparation"
        for event in events
    )


def test_negative_application_backup_lookup_is_cached(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "backup-negative-cache"))
    source = (tmp_path / "missing.mp3").absolute()

    class CountingEvents:
        def __init__(self) -> None:
            self.iterations = 0

        def __iter__(self):  # type: ignore[no-untyped-def]
            self.iterations += 1
            return iter(())

    events = CountingEvents()
    cache: dict[str, Path | None] = {}
    try:
        first = service._known_good_application_backup(
            source,
            events=events,  # type: ignore[arg-type]
            lookup_cache=cache,
        )
        second = service._known_good_application_backup(
            source,
            events=events,  # type: ignore[arg-type]
            lookup_cache=cache,
        )
    finally:
        service.close()

    assert first is None
    assert second is None
    assert events.iterations == 1


def test_source_recovery_review_exposes_health_without_authorizing_restore(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-source-recovery-review")
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            assert inventory is not None
            inventory.metadata_state = "failed"
            inventory.fingerprint_state = "blocked"
            inventory.error_message = "Container could not be decoded."

        result = service.source_recovery_review([seeded.source_path])
    finally:
        service.close()

    assert result["count"] == 1
    assert result["mutated_media"] is False
    assert result["counts"] == {
        "healthy": 0,
        "exact_verified_application_backup_available": 0,
        "external_known_good_source_required": 1,
        # 0.7.38: a row whose file changed since inventory, without or with a transaction that
        # still needs recovery attention.
        "inventory_stale": 0,
        "transaction_recovery_pending": 0,
        # 0.8.64: an older audit's failure today's audit could not check again.
        "integrity_outdated": 0,
    }
    assert result["items"][0]["recommended_action"] == "obtain_external_known_good_source"
    assert result["items"][0]["automatic_restore_performed"] is False


def test_plex_alias_verification_reverse_resolves_unambiguous_provider_name(
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-reverse-alias")
    service = AutomationService.open(seeded.app_paths)
    now = datetime(2026, 9, 1, tzinfo=UTC)
    try:
        with service.session_factory.begin() as session:
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert candidate is not None
            candidate.provider_recording_id = None
            session.add_all(
                [
                    ProviderArtistAliasModel(
                        provider="musicbrainz",
                        provider_artist_id="artist-1",
                        normalized_alias="theyoungrascals",
                        alias="The Young Rascals",
                        retrieved_at=now,
                    ),
                    ProviderArtistAliasModel(
                        provider="musicbrainz",
                        provider_artist_id="artist-1",
                        normalized_alias="therascals",
                        alias="The Rascals",
                        retrieved_at=now,
                    ),
                ]
            )

        aliases = service._provider_backed_artist_aliases(
            seeded.source_path, expected_artist="The Young Rascals"
        )
        aliases_again = service._provider_backed_artist_aliases(
            seeded.source_path, expected_artist="The Young Rascals"
        )
        cache = service._provider_artist_alias_cache_snapshot()
    finally:
        service.close()

    assert aliases == ("The Rascals",)
    assert aliases_again == aliases
    assert cache == {"cache_hits": 1, "cache_misses": 1, "cached_artist_cohorts": 1}


def test_plex_alias_verification_caches_an_empty_provider_result(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-empty-alias-cache")
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory.begin() as session:
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert candidate is not None
            candidate.provider_recording_id = None
        first = service._provider_backed_artist_aliases(
            seeded.source_path, expected_artist="No Known Provider Alias"
        )
        second = service._provider_backed_artist_aliases(
            seeded.source_path, expected_artist="No Known Provider Alias"
        )
        cache = service._provider_artist_alias_cache_snapshot()
    finally:
        service.close()

    assert first == ()
    assert second == ()
    assert cache == {"cache_hits": 1, "cache_misses": 1, "cached_artist_cohorts": 1}


def test_full_auto_can_accept_supported_identity_while_preserving_uncertain_release_fields(
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-field-level")
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert inventory is not None and candidate is not None
            assert inventory.title and inventory.artist and inventory.album
            candidate.title = inventory.title
            candidate.artist = inventory.artist
            candidate.album = "Uncertain Provider Release"
            candidate.recording_confidence_score = 0.96
            candidate.release_confidence_score = 0.31
            candidate.confidence_score = 0.90
            candidate.status = "proposed"
            inventory.review_state = "required"
            inventory.current_identification_run_id = candidate.identification_run_id

        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
    finally:
        service.close()

    assert item is not None
    assert release_preserved is True
    assert item.review_state == "approved"
    assert item.proposed_title == item.current_title
    assert item.proposed_artist == item.current_artist
    assert item.proposed_album == item.current_album


@pytest.mark.parametrize(
    "source_album",
    [
        "Synthetic Source Album",
        "KCRW Radio FM Broadcast",
        "Greatest Hits Redux",
        "Variant Source Album",
    ],
)
@pytest.mark.parametrize("decision_origin", [None, "full_auto", "manual"])
@pytest.mark.parametrize("release_date", [None, "1977-10-01"])
@pytest.mark.parametrize("edition", ["US · Official", "US · Bootleg"])
def test_full_auto_accepts_canonical_original_release_despite_generic_review_notice(
    tmp_path: Path,
    source_album: str,
    decision_origin: str | None,
    release_date: str | None,
    edition: str,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-canonical-release")
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert inventory is not None and candidate is not None
            assert inventory.title and inventory.artist
            inventory.album = source_album
            candidate.provider = "musicbrainz-deep-research"
            candidate.provider_recording_id = "recording-id"
            candidate.provider_release_id = "release-id"
            candidate.release_group_id = "release-group-id"
            candidate.title = inventory.title
            candidate.artist = inventory.artist
            candidate.album = "Canonical Original Album"
            if source_album == "Variant Source Album":
                # Keep the shared title recognizable so the specific version check runs.
                candidate.title = "The Last Boat Across the Harbor"
                inventory.title = candidate.title + " (Dutch single version: alternate take)"
            candidate.release_date = release_date
            candidate.edition = edition
            candidate.original_release_date = None
            candidate.recording_confidence_score = 0.98
            candidate.release_confidence_score = 0.49
            candidate.confidence_score = 0.98
            candidate.query_summary = (
                "Deep Research used canonical recording data and original-release chronology "
                "(original-album verification v18; precision-guards policy v1"
                "). Human review remains required."
            )
            candidate.status = "proposed"
            inventory.review_state = "required"
            inventory.current_identification_run_id = candidate.identification_run_id

        if decision_origin == "full_auto" and release_date is None:
            # 0.7.77 (full_auto_proposal_without_release=review): Full Auto never approves an
            # album change without its date; the approval itself is refused.
            with pytest.raises(automation_module._FullAutoExpectedOutcome) as refused:
                service.approve(
                    seeded.source_path, seeded.candidate_id, decision_origin=decision_origin
                )
            assert (refused.value.classification or {}).get("reason") == (
                "proposal_without_release"
            )
            return
        if decision_origin is not None:
            service.approve(
                seeded.source_path, seeded.candidate_id, decision_origin=decision_origin
            )
        if source_album != "Synthetic Source Album" and decision_origin != "manual":
            with pytest.raises(automation_module._FullAutoExpectedOutcome) as held:
                service._full_auto_review_selection(seeded.source_path)
            assert held.value.outcome == "manual_release_review"
            assert "version" in held.value.message
            assert held.value.classification == {"reason": "source_version_context_conflict"}
            return
        if "Bootleg" in edition and decision_origin != "manual":
            with pytest.raises(automation_module._FullAutoExpectedOutcome) as held:
                service._full_auto_review_selection(seeded.source_path)
            assert held.value.outcome == "manual_release_review"
            assert held.value.classification == {"reason": "non_original_release_status"}
            return
        if release_date is None and decision_origin != "manual":
            with pytest.raises(automation_module._FullAutoExpectedOutcome) as held:
                service._full_auto_review_selection(seeded.source_path)
            assert held.value.outcome == "manual_release_review"
            assert held.value.classification == {"reason": "missing_original_release_chronology"}
            return
        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
    finally:
        service.close()

    assert item is not None
    assert release_preserved is False
    assert item.review_state == "approved"
    assert item.proposed_album == "Canonical Original Album"


@pytest.mark.parametrize("origin", [None, "full_auto", "manual"])
@pytest.mark.parametrize("same_album", [False, True])
def test_full_auto_reissue_membership_hold_preserves_manual_authority_and_media(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, origin, same_album: bool
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-reissue-membership")
    service = AutomationService.open(seeded.app_paths)
    original_bytes = seeded.source_path.read_bytes()
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
                "backup_strategy": "database_history",
            }
        )
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert inventory is not None and candidate is not None
            candidate.provider = "musicbrainz-deep-research"
            candidate.title, candidate.artist = inventory.title, inventory.artist
            candidate.album = inventory.album if same_album else "Original Album"
            candidate.release_date, candidate.original_release_date = "2009-03-30", "1979-05"
            candidate.edition = "Official"
            candidate.provider_recording_id, candidate.provider_release_id = "recording", "reissue"
            candidate.release_group_id = "group"
            candidate.confidence_score = candidate.recording_confidence_score = 0.99
            candidate.release_confidence_score = 0.49
            candidate.query_summary = (
                "original-album verification v18; precision-guards policy v1"
                "; canonical primary Album release context. "
                "Human review remains required."
            )
            inventory.review_state = "required"
        if origin is not None:
            service.approve(seeded.source_path, seeded.candidate_id, decision_origin=origin)
        if origin == "manual":
            row, _ = service._full_auto_review_selection(seeded.source_path)
            assert row is not None and row.review_state == "approved"
            assert row.proposed_date == "1979-05"
        else:
            monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 1})
            monkeypatch.setattr(
                automation_module, "_full_auto_integrity_audit_is_current", lambda _: True
            )

            def forbidden(*_a, **_k):
                pytest.fail(
                    "Held later-edition candidate must not write artwork/media or publish Plex"
                )

            monkeypatch.setattr(service, "discover_artwork", forbidden)
            monkeypatch.setattr(service, "preview_review_apply", forbidden)
            monkeypatch.setattr(service, "_automatic_plex_after_apply", forbidden)
            preview = service.preview_full_auto([seeded.source_path])
            result = service.execute_full_auto(
                [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
            )
            item = result["items"][0]
            assert item["outcome"] == "manual_release_review"
            assert (
                item["recovery_classification"]["reason"]
                == "original_recording_membership_unproven"
            )
            assert not item["metadata_operation_id"] and not item["artwork_operation_ids"]
            assert not item.get("filename_operation_id")
        assert seeded.source_path.read_bytes() == original_bytes
    finally:
        service.close()


@pytest.mark.parametrize("origin", [None, "full_auto", "manual"])
@pytest.mark.parametrize("same_album", [False, True])
def test_full_auto_catalog_identifier_hold_preserves_manual_authority_and_media(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, origin, same_album: bool
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-catalog-identifier")
    if same_album:
        tags = ID3(seeded.source_path)
        tags.delall("TALB")
        tags.add(TALB(encoding=3, text=["012345678905"]))
        tags.save(seeded.source_path)
    service = AutomationService.open(seeded.app_paths)
    original_bytes = seeded.source_path.read_bytes()
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
                "backup_strategy": "database_history",
            }
        )
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert inventory is not None and candidate is not None
            candidate.provider = "musicbrainz-deep-research"
            candidate.title, candidate.artist = inventory.title, inventory.artist
            candidate.album = "012345678905"
            if same_album:
                inventory.album = candidate.album
                # The row describes the retagged file (0.7.38 rescans a row that does not).
                current = seeded.source_path.stat()
                inventory.size_bytes = current.st_size
                inventory.modified_time_ns = current.st_mtime_ns
            candidate.release_date, candidate.original_release_date = "2001", "2001"
            candidate.edition = "Official"
            candidate.provider_recording_id, candidate.provider_release_id = "recording", "reissue"
            candidate.release_group_id = "group"
            candidate.confidence_score = candidate.recording_confidence_score = 0.99
            candidate.release_confidence_score = 0.49
            candidate.query_summary = (
                "original-album verification v18; precision-guards policy v1"
                "; canonical primary Album release context. "
                "Human review remains required."
            )
            inventory.review_state = "required"
        if origin is not None:
            service.approve(seeded.source_path, seeded.candidate_id, decision_origin=origin)
        if origin == "manual":
            row, _ = service._full_auto_review_selection(seeded.source_path)
            assert row is not None and row.review_state == "approved"
            assert row.proposed_date == "2001"
        else:
            monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 1})
            monkeypatch.setattr(
                automation_module, "_full_auto_integrity_audit_is_current", lambda _: True
            )

            def forbidden(*_a, **_k):
                pytest.fail(
                    "Held barcode-like candidate must not write artwork/media or publish Plex"
                )

            monkeypatch.setattr(service, "discover_artwork", forbidden)
            monkeypatch.setattr(service, "preview_review_apply", forbidden)
            monkeypatch.setattr(service, "_automatic_plex_after_apply", forbidden)
            preview = service.preview_full_auto([seeded.source_path])
            result = service.execute_full_auto(
                [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
            )
            item = result["items"][0]
            assert item["outcome"] == "manual_release_review"
            assert item["recovery_classification"]["reason"] == "catalog_identifier_album_title"
            assert not item["metadata_operation_id"] and not item["artwork_operation_ids"]
            assert not item.get("filename_operation_id")
        assert seeded.source_path.read_bytes() == original_bytes
    finally:
        service.close()


@pytest.mark.parametrize("origin", [None, "full_auto", "full_auto_locked", "manual"])
def test_full_auto_named_mix_hold_preserves_manual_authority_and_media(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, origin
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-named-mix")
    tags = ID3(seeded.source_path)
    tags.delall("TALB")
    tags.add(TALB(encoding=3, text=["Fixture Album... Naked"]))
    tags.save(seeded.source_path)
    service = AutomationService.open(seeded.app_paths)
    original_bytes = seeded.source_path.read_bytes()
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_strategy": "database_history",
            }
        )
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert inventory is not None and candidate is not None
            inventory.album = "Fixture Album... Naked"
            # The row describes the retagged file (0.7.38 rescans a row that does not).
            current = seeded.source_path.stat()
            inventory.size_bytes = current.st_size
            inventory.modified_time_ns = current.st_mtime_ns
            candidate.provider = "musicbrainz-deep-research"
            candidate.title, candidate.artist = inventory.title, inventory.artist
            candidate.album = "Fixture Album"
            candidate.release_date, candidate.original_release_date = "1970", "1970"
            candidate.edition = "Official"
            candidate.provider_recording_id, candidate.provider_release_id = "recording", "release"
            candidate.release_group_id = "group"
            candidate.confidence_score = candidate.recording_confidence_score = 0.99
            candidate.release_confidence_score = 0.49
            candidate.query_summary = (
                "original-album verification v18; precision-guards policy v1"
                "; canonical primary Album release context. "
                "Human review remains required."
            )
            inventory.review_state = "required"
        if origin is not None:
            service.approve(
                seeded.source_path,
                seeded.candidate_id,
                decision_origin="full_auto" if origin == "full_auto_locked" else origin,
                lock_album=origin == "full_auto_locked",
            )
        if origin == "manual":
            row, preserved = service._full_auto_review_selection(seeded.source_path)
            assert row is not None and row.review_state == "approved"
            assert row.proposed_album == "Fixture Album" and not preserved
        else:
            monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 1})
            monkeypatch.setattr(
                automation_module, "_full_auto_integrity_audit_is_current", lambda _: True
            )

            def forbidden(*_a, **_k):
                pytest.fail("Unverified named mix must not write media/artwork or publish release")

            monkeypatch.setattr(service, "discover_artwork", forbidden)
            monkeypatch.setattr(service, "preview_review_apply", forbidden)
            monkeypatch.setattr(service, "_automatic_plex_after_apply", forbidden)
            preview = service.preview_full_auto([seeded.source_path])
            result = service.execute_full_auto(
                [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
            )
            item = result["items"][0]
            assert item["outcome"] == "manual_release_review"
            assert item["recovery_classification"]["reason"] == "source_version_context_conflict"
            assert not item["metadata_operation_id"] and not item["artwork_operation_ids"]
            assert not item.get("filename_operation_id")
        assert seeded.source_path.read_bytes() == original_bytes
    finally:
        service.close()


def test_full_auto_refreshes_automatic_collection_lock_for_new_canonical_album(
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-refresh-automatic-collection")
    tags = ID3(seeded.source_path)
    tags.delall("TALB")
    tags.add(TALB(encoding=3, text=["Synthetic Motion Picture Soundtrack"]))
    tags.save(seeded.source_path)
    service = AutomationService.open(seeded.app_paths)
    activity = WorkflowActivityEventStore(service.session_factory)
    operation_id = "a" * 32
    source_scope = "1 Library track(s)"
    try:
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert inventory is not None and candidate is not None
            inventory.album = "Synthetic Motion Picture Soundtrack"
            candidate.provider = "musicbrainz-deep-research"
            candidate.provider_recording_id = "recording-id"
            candidate.provider_release_id = "release-id"
            candidate.release_group_id = "release-group-id"
            candidate.album = "Canonical Original Album"
            candidate.recording_confidence_score = 0.98
            candidate.release_confidence_score = 0.49
            candidate.confidence_score = 0.98
            candidate.query_summary = (
                "Deep Research used canonical recording data and original-release chronology "
                "(original-album verification v18; precision-guards policy v1"
                "). Human review remains required."
            )
            candidate_id = candidate.id
        activity.append(
            operation_kind="full_auto",
            event_type="STARTED",
            source_path=source_scope,
            message="Confirmed Full Auto Process batch started.",
            operation_id=operation_id,
        )
        service.approve(
            seeded.source_path,
            candidate_id,
            lock_album=True,
            decision_origin="full_auto",
        )
        activity.append(
            operation_kind="full_auto",
            event_type="COMPLETED",
            source_path=source_scope,
            message="Full Auto Process completed.",
            operation_id=operation_id,
        )
        before = service._review_queue_item(seeded.source_path)
        assert before is not None and before.proposed_album == before.current_album

        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
    finally:
        service.close()

    assert item is not None
    assert release_preserved is False
    assert item.proposed_album == "Canonical Original Album"


def test_full_auto_refreshes_only_an_automatic_artist_album_lock_with_new_cross_catalog_proof(
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-refresh-automatic-artist-album")
    tags = ID3(seeded.source_path)
    tags.delall("TALB")
    tags.add(TALB(encoding=3, text=["Other Plausible Artist Album"]))
    tags.save(seeded.source_path)
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert inventory is not None and candidate is not None
            inventory.album = "Other Plausible Artist Album"
            inventory.date = "1968-07-04"
            candidate.provider = "musicbrainz-deep-research"
            candidate.provider_recording_id = "recording-id"
            candidate.provider_release_id = None
            candidate.release_group_id = "release-group-id"
            candidate.album = "Song-Titled Original Album"
            candidate.release_date = "1968-07-04"
            candidate.original_release_date = "1968-07-04"
            candidate.recording_confidence_score = 0.99
            candidate.release_confidence_score = 0.48
            candidate.confidence_score = 0.99
            candidate.query_summary = (
                "Deep Research completed original-album verification v18; "
                "precision-guards policy v1"
                ", plus independent "
                "structured catalog evidence and exact MusicBrainz artist-album "
                "classification; structured originating studio album relationship. "
                "Human review remains required."
            )
            candidate_id = candidate.id
        service.approve(
            seeded.source_path,
            candidate_id,
            lock_album=True,
            lock_date=True,
            decision_origin="full_auto",
        )
        before = service._review_queue_item(seeded.source_path)
        assert before is not None
        assert before.proposed_album == "Other Plausible Artist Album"

        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
    finally:
        service.close()

    assert item is not None
    assert release_preserved is False
    assert item.proposed_album == "Song-Titled Original Album"


def test_full_auto_refreshes_an_applied_automatic_lock_across_a_new_research_run(
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-refresh-applied-automatic-lock")
    tags = ID3(seeded.source_path)
    tags.delall("TALB")
    tags.add(TALB(encoding=3, text=["Other Plausible Artist Album"]))
    tags.save(seeded.source_path)
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert inventory is not None and candidate is not None
            inventory.album = "Other Plausible Artist Album"
            inventory.date = "1968-07-04"
            candidate_id = candidate.id
        service.approve(
            seeded.source_path,
            candidate_id,
            lock_album=True,
            lock_date=True,
            decision_origin="full_auto",
        )
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert inventory is not None and candidate is not None
            candidate.status = "proposed"
            candidate.provider = "musicbrainz-deep-research"
            candidate.provider_recording_id = "recording-id"
            candidate.provider_release_id = None
            candidate.release_group_id = "release-group-id"
            candidate.title = inventory.title
            candidate.artist = inventory.artist
            candidate.album = "Song-Titled Original Album"
            candidate.release_date = "1968-07-04"
            candidate.original_release_date = "1968-07-04"
            candidate.recording_confidence_score = 0.99
            candidate.release_confidence_score = 0.48
            candidate.confidence_score = 0.99
            candidate.query_summary = (
                "Deep Research completed original-album verification v18; "
                "precision-guards policy v1"
                ", plus independent "
                "structured catalog evidence and exact MusicBrainz artist-album "
                "classification; structured originating studio album relationship. "
                "Human review remains required."
            )
            inventory.review_state = "required"
            inventory.current_identification_run_id = candidate.identification_run_id

        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
    finally:
        service.close()

    assert item is not None
    assert release_preserved is False
    assert item.review_state == "approved"
    assert item.proposed_album == "Song-Titled Original Album"


def test_full_auto_preserves_an_applied_manual_decision_across_a_new_research_run(
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-preserve-applied-manual-lock")
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert inventory is not None and candidate is not None
            candidate_id = candidate.id
        service.approve(seeded.source_path, candidate_id, lock_album=True)
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert inventory is not None and candidate is not None
            candidate.status = "proposed"
            candidate.provider = "musicbrainz-deep-research"
            candidate.provider_recording_id = "recording-id"
            candidate.provider_release_id = None
            candidate.release_group_id = "release-group-id"
            candidate.title = inventory.title
            candidate.artist = inventory.artist
            candidate.album = "New Canonical Artist Album"
            candidate.recording_confidence_score = 0.99
            candidate.release_confidence_score = 0.48
            candidate.confidence_score = 0.99
            candidate.query_summary = (
                "Deep Research completed original-album verification v18; "
                "precision-guards policy v1"
                ", plus independent "
                "structured catalog evidence and exact MusicBrainz artist-album "
                "classification. Human review remains required."
            )
            inventory.review_state = "required"
            inventory.current_identification_run_id = candidate.identification_run_id

        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
    finally:
        service.close()

    assert item is None
    assert release_preserved is False


def test_full_auto_defers_an_automatic_current_compilation_lock_without_release_proof(
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-defer-automatic-collection")
    tags = ID3(seeded.source_path)
    tags.delall("TALB")
    tags.add(TALB(encoding=3, text=["Billboard Top 100 of 1968"]))
    tags.save(seeded.source_path)
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert inventory is not None and candidate is not None
            inventory.album = "Billboard Top 100 of 1968"
            candidate.album = "Unclassified Provider Release"
            candidate.release_confidence_score = 0.20
            candidate_id = candidate.id
        service.approve(
            seeded.source_path,
            candidate_id,
            lock_album=True,
            decision_origin="full_auto",
        )

        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
    finally:
        service.close()

    assert item is None
    assert release_preserved is False


def test_full_auto_accepts_cross_catalog_primary_album_that_predates_a_compilation(
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-cross-catalog-original")
    tags = ID3(seeded.source_path)
    tags.delall("TALB")
    tags.add(TALB(encoding=3, text=["Jukebox Hits Of 1960, Volume 2"]))
    tags.save(seeded.source_path)
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert inventory is not None and candidate is not None
            inventory.album = "Jukebox Hits Of 1960, Volume 2"
            inventory.date = "1991"
            candidate.title = inventory.title
            candidate.artist = inventory.artist
            candidate.provider = "musicbrainz-deep-research"
            candidate.provider_recording_id = "recording-id"
            candidate.provider_release_id = "release-id"
            candidate.release_group_id = "release-group-id"
            candidate.album = "Mule Skinner Blues"
            candidate.release_date = "1962"
            candidate.original_release_date = "1962"
            candidate.recording_confidence_score = 0.942
            candidate.release_confidence_score = 0.41
            candidate.confidence_score = 0.942
            candidate.query_summary = (
                "original-album verification v18; precision-guards policy v1"
                "; canonical primary album release context; "
                "independent structured catalog evidence. Human review remains required."
            )
            candidate.status = "proposed"
            inventory.review_state = "required"
            inventory.current_identification_run_id = candidate.identification_run_id

        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
    finally:
        service.close()

    assert item is not None
    assert release_preserved is False
    assert item.proposed_album == "Mule Skinner Blues"


def test_full_auto_holds_exact_classified_primary_album_with_missing_date(
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-classified-undated-original")
    tags = ID3(seeded.source_path)
    tags.delall("TALB")
    tags.add(TALB(encoding=3, text=["70 Ounces of Gold: Rock & Gold"]))
    tags.save(seeded.source_path)
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert inventory is not None and candidate is not None
            inventory.album = "70 Ounces of Gold: Rock & Gold"
            candidate.title = inventory.title
            candidate.artist = inventory.artist
            candidate.provider = "musicbrainz-deep-research"
            candidate.provider_recording_id = "recording-id"
            candidate.provider_release_id = None
            candidate.release_group_id = "release-group-id"
            candidate.album = "Come Go With Me"
            candidate.original_release_date = None
            candidate.release_date = None
            candidate.recording_confidence_score = 0.99
            candidate.release_confidence_score = 0.48
            candidate.confidence_score = 0.99
            candidate.query_summary = (
                "original-album verification v18; precision-guards policy v1"
                "; independent structured catalog evidence; "
                "exact MusicBrainz artist-album classification. Human review remains required."
            )
            candidate.status = "proposed"
            inventory.review_state = "required"
            inventory.current_identification_run_id = candidate.identification_run_id

        with pytest.raises(automation_module._FullAutoExpectedOutcome) as held:
            service._full_auto_review_selection(seeded.source_path)
        assert held.value.classification == {"reason": "original_recording_membership_unproven"}
    finally:
        service.close()


def test_full_auto_preserves_manual_collection_lock_despite_canonical_candidate(
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-preserve-manual-collection")
    tags = ID3(seeded.source_path)
    tags.delall("TALB")
    tags.add(TALB(encoding=3, text=["Synthetic Motion Picture Soundtrack"]))
    tags.save(seeded.source_path)
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert inventory is not None and candidate is not None
            inventory.album = "Synthetic Motion Picture Soundtrack"
            candidate.provider = "musicbrainz-deep-research"
            candidate.provider_recording_id = "recording-id"
            candidate.provider_release_id = "release-id"
            candidate.release_group_id = "release-group-id"
            candidate.album = "Canonical Original Album"
            candidate.recording_confidence_score = 0.98
            candidate.release_confidence_score = 0.49
            candidate.confidence_score = 0.98
            candidate.query_summary = (
                "Deep Research used canonical recording data and original-release chronology "
                "(original-album verification v18; precision-guards policy v1"
                "). Human review remains required."
            )
            candidate_id = candidate.id
        service.approve(seeded.source_path, candidate_id, lock_album=True)

        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
    finally:
        service.close()

    assert item is not None
    assert release_preserved is False
    assert item.proposed_album == "Synthetic Motion Picture Soundtrack"


def test_full_auto_holds_web_only_edition_candidate_without_original_membership(
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-web-only-release")
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert inventory is not None and candidate is not None
            assert inventory.title and inventory.artist and inventory.album
            candidate.provider = "musicbrainz-deep-research"
            candidate.provider_recording_id = "recording-id"
            candidate.provider_release_id = None
            candidate.release_group_id = None
            candidate.title = inventory.title
            candidate.artist = inventory.artist
            candidate.album = "Web Result (Remastered)"
            candidate.recording_confidence_score = 0.99
            candidate.release_confidence_score = 0.48
            candidate.confidence_score = 0.99
            candidate.query_summary = (
                "Deep Research used canonical recording data and original-release chronology "
                "(original-album verification v18; precision-guards policy v1"
                "), plus independent structured catalog "
                "evidence. Human review remains required."
            )
            candidate.status = "proposed"
            inventory.review_state = "required"
            inventory.current_identification_run_id = candidate.identification_run_id

        with pytest.raises(automation_module._FullAutoExpectedOutcome) as held:
            service._full_auto_review_selection(seeded.source_path)
        assert held.value.classification == {"reason": "original_recording_membership_unproven"}
        assert service._review_queue_item(seeded.source_path).review_state == "required"
    finally:
        service.close()


def test_full_auto_can_preserve_release_fields_for_a_normal_manual_review_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-normal-manual")
    service = AutomationService.open(seeded.app_paths)
    original_review_item = service._review_queue_item
    try:
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert inventory is not None and candidate is not None
            assert inventory.title and inventory.artist
            candidate.title = inventory.title
            candidate.artist = inventory.artist
            candidate.album = "Uncertain Compilation"
            candidate.recording_confidence_score = 0.97
            candidate.release_confidence_score = 0.22
            candidate.status = "proposed"
            inventory.review_state = "required"
            inventory.current_identification_run_id = candidate.identification_run_id

        first = True

        def manual_then_current(path: Path):
            nonlocal first
            item = original_review_item(path)
            if first and item is not None:
                first = False
                return replace(
                    item,
                    reason="Release confidence is low; human review is required.",
                )
            return item

        monkeypatch.setattr(service, "_review_queue_item", manual_then_current)
        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
    finally:
        service.close()

    assert item is not None
    assert release_preserved is True
    assert item.review_state == "approved"
    assert item.proposed_album == item.current_album


def test_full_auto_does_not_field_lock_a_filename_identity_marked_for_human_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-filename-review")
    service = AutomationService.open(seeded.app_paths)
    original_review_item = service._review_queue_item
    try:
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert inventory is not None and candidate is not None
            candidate.recording_confidence_score = 0.96
            candidate.release_confidence_score = 0.31
            candidate.confidence_score = 0.90
            candidate.status = "proposed"
            inventory.review_state = "required"
            inventory.current_identification_run_id = candidate.identification_run_id

        def mandatory_filename_review(path: Path):
            item = original_review_item(path)
            return (
                None
                if item is None
                else replace(
                    item,
                    reason=(
                        "Deep Research used filename title-only fallback. "
                        "Human review remains required."
                    ),
                )
            )

        monkeypatch.setattr(service, "_review_queue_item", mandatory_filename_review)
        monkeypatch.setattr(
            service,
            "approve",
            lambda *_args, **_kwargs: pytest.fail("mandatory identity Review was approved"),
        )

        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
    finally:
        service.close()

    assert item is None
    assert release_preserved is False


def test_plex_artwork_fingerprint_cache_survives_service_restart(tmp_path: Path) -> None:
    paths = AppPaths.from_base(tmp_path / "persistent-plex-artwork-cache")
    first = AutomationService.open(paths)
    try:
        first._plex_artwork_fingerprint_cache["/library/metadata/42/thumb/1"] = (
            automation_module._PlexArtworkFingerprintCacheEntry(
                expires_at=automation_module.time.time() + 3600,
                fingerprint="abc123",
            )
        )
        first._persist_plex_artwork_fingerprint_cache()
    finally:
        first.close()

    second = AutomationService.open(paths)
    try:
        cached = second._plex_artwork_fingerprint_cache["/library/metadata/42/thumb/1"]
        assert cached.fingerprint == "abc123"
    finally:
        second.close()


def test_plex_path_identity_cache_survives_restart_and_refreshes_live_metadata(
    tmp_path: Path,
) -> None:
    paths = AppPaths.from_base(tmp_path / "persistent-plex-path-cache")
    configuration = (
        "http://plex.test:32400",
        "keyring:beatneat/plex",
        "1",
        "M:/Music",
        "/music",
    )
    mapped_path = "/music/Artist/Track.mp3"
    first_track = PlexTrack(
        rating_key="42",
        file_path=mapped_path,
        title="Old title",
        artist="Artist",
        album="Album",
        date="2000",
        has_artwork=True,
        matched_path=mapped_path,
        match_strategy="exact_path",
        parent_rating_key="7",
    )
    first = AutomationService.open(paths)
    try:
        first._remember_plex_path_identities(
            configuration=configuration,
            tracks=(first_track,),
        )
        remaining = (
            next(iter(first._plex_path_cache.values())).expires_at - automation_module.time.time()
        )
        assert remaining >= 29 * 24 * 60 * 60
    finally:
        first.close()

    fresh_track = replace(first_track, title="Fresh live title", matched_path=None)

    class RatingKeyClient:
        def __init__(self) -> None:
            self.calls: list[list[str]] = []

        def list_tracks_by_rating_keys(
            self, rating_keys: list[str], *, is_cancelled: object = None
        ) -> tuple[PlexTrack, ...]:
            self.calls.append(rating_keys)
            return (fresh_track,)

    client = RatingKeyClient()
    second = AutomationService.open(paths)
    try:
        resolved = second._fresh_cached_plex_tracks(
            client,  # type: ignore[arg-type]
            configuration=configuration,
            mapped_paths=(mapped_path,),
            is_cancelled=None,
        )
    finally:
        second.close()

    assert client.calls == [["42"]]
    assert len(resolved) == 1
    assert resolved[0].title == "Fresh live title"
    assert resolved[0].matched_path == mapped_path
    assert resolved[0].match_strategy == "cached_rating_key"


def test_plex_artwork_equivalence_hashes_in_workers_and_reuses_incremental_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "plex-artwork-threading"))
    sources = (tmp_path / "one.mp3", tmp_path / "two.mp3")
    mapped = {str(path): f"/music/{path.name}" for path in sources}
    records = [SimpleNamespace(path=path, artwork_count=1) for path in sources]
    tracks = {
        automation_module._plex_path_key(mapped[str(path)]): PlexTrack(
            rating_key=str(index),
            file_path=mapped[str(path)],
            title=path.stem,
            artist="Artist",
            album="Album",
            date="2000",
            has_artwork=True,
            artwork_path=f"/thumb/{index}",
        )
        for index, path in enumerate(sources, start=1)
    }
    local_barrier = Barrier(2)
    remote_barrier = Barrier(2)
    byte_read_threads: set[int] = set()
    decode_threads: list[int] = []

    def local_bytes(_path: Path) -> bytes:
        byte_read_threads.add(get_ident())
        local_barrier.wait(timeout=2)
        return _ONE_PIXEL_PNG

    class ArtworkClient:
        def artwork_bytes(self, _path: str, *, maximum_bytes: int) -> bytes:
            assert maximum_bytes == automation_module.MAX_PLEX_ARTWORK_UPLOAD_BYTES
            byte_read_threads.add(get_ident())
            remote_barrier.wait(timeout=2)
            return _ONE_PIXEL_PNG

    def serialized_hash(_data: bytes) -> str:
        decode_threads.append(get_ident())
        return "0" * 16

    monkeypatch.setattr(automation_module, "_media_artwork_bytes", local_bytes)
    monkeypatch.setattr(automation_module, "_artwork_perceptual_hash", serialized_hash)
    try:
        result, performance, _findings = service._plex_artwork_equivalence(
            ArtworkClient(),  # type: ignore[arg-type]
            records=records,
            mapped=mapped,
            tracks_by_path=tracks,
        )
        monkeypatch.setattr(
            automation_module,
            "_media_artwork_bytes",
            lambda _path: pytest.fail("Persistent local fingerprint cache was not reused."),
        )

        class NoRemoteReadClient:
            def artwork_bytes(self, *_args: object, **_kwargs: object) -> bytes:
                pytest.fail("Persistent remote fingerprint cache was not reused.")

        cached_result, cached_performance, _cached_findings = service._plex_artwork_equivalence(
            NoRemoteReadClient(),  # type: ignore[arg-type]
            records=records,
            mapped=mapped,
            tracks_by_path=tracks,
        )
    finally:
        service.close()

    assert result == {str(path): True for path in sources}
    assert cached_result == result
    assert len(byte_read_threads) >= 2
    assert len(decode_threads) == 4
    assert all(thread != get_ident() for thread in decode_threads)
    assert performance["local_fingerprints_computed"] == 2
    assert performance["remote_fingerprints_computed"] == 2
    assert cached_performance["local_cache_hits"] == 2
    assert cached_performance["remote_cache_hits"] == 2


def test_artwork_perceptual_hash_uses_bounded_headless_decoder() -> None:
    assert not hasattr(automation_module, "QImage")
    assert automation_module._artwork_perceptual_hash(_ONE_PIXEL_PNG) == "0000000000000000"
    assert automation_module._artwork_perceptual_hash(b"not-an-image") is None


def test_plex_artwork_cohort_selects_one_highest_resolution_cover_per_album_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    small = tmp_path / "small.mp3"
    large = tmp_path / "large.mp3"
    other = tmp_path / "other.mp3"
    images = {
        small: (100, 100, b"small"),
        large: (1000, 1000, b"large-cover"),
        other: (500, 500, b"other-cover"),
    }

    monkeypatch.setattr(
        automation_module,
        "read_media_embedded_front_cover",
        lambda path: automation_module.EmbeddedArtwork(images[path][2], "image/jpeg"),
    )
    monkeypatch.setattr(
        automation_module,
        "_bounded_headless_image_dimensions",
        lambda data: next((value[:2] for value in images.values() if value[2] == data), None),
    )
    items = [
        {"source_path": str(small), "rating_key": "1", "artwork_rating_key": "album-a"},
        {"source_path": str(large), "rating_key": "2", "artwork_rating_key": "album-a"},
        {"source_path": str(other), "rating_key": "3", "artwork_rating_key": "album-b"},
    ]

    selected = AutomationService._album_parent_artwork_items(items)

    assert [item["source_path"] for item in selected] == [str(large), str(other)]


class _RecordingMergeJournal:
    """The 0.7.44 merge journal's ``append`` contract, recorded in memory (0.7.49)."""

    def __init__(self) -> None:
        self.events: list[tuple[str, str, str, dict[str, object]]] = []

    def append(
        self,
        *,
        operation_id: str,
        event_type: str,
        group_id: str,
        message: str,
        details: dict[str, object] | None = None,
    ) -> None:
        self.events.append((operation_id, event_type, group_id, dict(details or {})))


def _album_split_repair(client: object, journal: _RecordingMergeJournal) -> object:
    from beatneat.application.plex_album_duplicates import PlexAlbumDuplicateAuditor
    from beatneat.automation.plex_album_split_repair import PlexAlbumSplitRepair

    return PlexAlbumSplitRepair(
        client,  # type: ignore[arg-type]
        store=journal,  # type: ignore[arg-type]
        run_mutation=lambda operation, *args: operation(*args),
        auditor=PlexAlbumDuplicateAuditor(
            client,  # type: ignore[arg-type]
            library_key="1",
            mapper=None,
            session_factory=None,
        ),
        library_key="1",
        origin="plex.sync",
        batch_id="b" * 32,
        sleep=lambda _seconds: None,
    )


def test_plex_album_consolidation_merges_only_an_exact_confirmed_release_cohort() -> None:
    from beatneat.application.plex_integration import PlexAlbum

    class AlbumMergeClient:
        def __init__(self, *, include_unconfirmed_track: bool = False) -> None:
            first = PlexTrack(
                rating_key="track-1",
                file_path="/music/Artist/Album/01 First.mp3",
                title="First",
                artist="Artist",
                album="Album",
                date="1982-01-01",
                has_artwork=True,
                parent_rating_key="101",
                album_artist="Artist",
                artist_rating_key="artist-1",
            )
            second = replace(
                first,
                rating_key="track-2",
                file_path="/music/Artist/Album/02 Second.mp3",
                title="Second",
                parent_rating_key="102",
            )
            members = {"101": (first,), "102": (second,)}
            if include_unconfirmed_track:
                members["101"] = (
                    first,
                    replace(
                        first,
                        rating_key="track-outside",
                        file_path="/music/Artist/Album/03 Outside.mp3",
                        title="Outside",
                    ),
                )
            self.members = members
            self.merged: list[tuple[str, tuple[str, ...]]] = []

        def list_album_tracks(self, parent: str) -> tuple[PlexTrack, ...]:
            return self.members[parent]

        def read_albums(self, keys: list[str]) -> tuple[PlexAlbum, ...]:
            return tuple(
                PlexAlbum(
                    rating_key=key,
                    title="Album",
                    artist_rating_key="artist-1",
                    artist_title="Artist",
                    year=1982,
                    guid=f"local://{key}",
                )
                for key in keys
                if key in self.members
            )

        def list_albums_of_artist(self, library_key: str, artist: str) -> tuple[PlexAlbum, ...]:
            return self.read_albums(list(self.members))

        def merge_metadata_items(self, primary: str, duplicates: tuple[str, ...]) -> None:
            self.merged.append((primary, duplicates))
            combined = tuple(
                replace(track, parent_rating_key=primary)
                for parent in (primary, *duplicates)
                for track in self.members[parent]
            )
            self.members = {primary: combined}

        def list_tracks_by_rating_keys(self, rating_keys: tuple[str, ...]) -> tuple[PlexTrack, ...]:
            wanted = set(rating_keys)
            return tuple(
                track
                for tracks in self.members.values()
                for track in tracks
                if track.rating_key in wanted
            )

    verification = {
        "items": [
            {
                "source_path": "C:/Music/01 First.mp3",
                "plex_path": "/music/Artist/Album/01 First.mp3",
                "rating_key": "track-1",
                "artwork_rating_key": "101",
                "artist_rating_key": "artist-1",
                "status": "synchronized",
                "differences": {},
                "effective_expected": {
                    "album_artist": "Artist",
                    "album": "Album",
                    "date": "1982",
                },
            },
            {
                "source_path": "C:/Music/02 Second.mp3",
                "plex_path": "/music/Artist/Album/02 Second.mp3",
                "rating_key": "track-2",
                "artwork_rating_key": "102",
                "artist_rating_key": "artist-1",
                "status": "different",
                # Track-scoped differences do not change the proven album identity and may be
                # repaired independently after the two exact album parents are consolidated.
                "differences": {
                    "artist": ("Artist", "Legacy Artist"),
                    "title": ("Second", "Second (Legacy)"),
                    "artwork": ("present", "missing"),
                },
                "effective_expected": {
                    "album_artist": "Artist",
                    "album": "Album",
                    "date": "1982-01-01",
                },
            },
        ]
    }
    tracker = automation_module._PlexProgressTracker(total=1, callback=None)
    service = object.__new__(AutomationService)
    service._plex_mutation_coordinator = automation_module._PlexMutationCoordinator()

    client = AlbumMergeClient()
    failures: list[dict[str, str]] = []
    journal = _RecordingMergeJournal()
    result = service._consolidate_plex_album_parents(  # type: ignore[arg-type]
        client,
        verification,
        is_cancelled=None,
        tracker=tracker,
        failed_items=failures,
        repair=_album_split_repair(client, journal),  # type: ignore[arg-type]
    )

    assert result[:4] == (1, 1, 0, [])
    assert [outcome["outcome"] for outcome in result[4]] == ["verified"]
    assert client.merged == [("101", ("102",))]
    assert failures == []
    # 0.7.49: the merge is journaled before the request and its verification after.
    assert [event[1] for event in journal.events] == ["STARTED", "MERGED", "VERIFIED"]
    started = journal.events[0][3]
    assert started["cause"] == "exact_release_cohort"
    assert started["origin"] == "plex.sync"
    assert started["primary_rating_key"] == "101"
    assert started["duplicate_rating_keys"] == ["102"]

    wider_client = AlbumMergeClient(include_unconfirmed_track=True)
    wider_journal = _RecordingMergeJournal()
    skipped = service._consolidate_plex_album_parents(  # type: ignore[arg-type]
        wider_client,
        verification,
        is_cancelled=None,
        tracker=automation_module._PlexProgressTracker(total=1, callback=None),
        failed_items=[],
        repair=_album_split_repair(wider_client, wider_journal),  # type: ignore[arg-type]
    )

    assert skipped[:3] == (0, 0, 1)
    assert "wider audited cohort" in skipped[3][0]["message"]
    assert wider_client.merged == []
    assert wider_journal.events == []

    conflicting_album_identity = {
        "items": [
            verification["items"][0],
            {
                **verification["items"][1],
                "differences": {"date": ("1982-01-01", "1999-01-01")},
            },
        ]
    }
    assert AutomationService._plex_album_consolidation_groups(conflicting_album_identity) == []


def test_plex_generic_artist_repair_preserves_existing_plex_album_when_media_album_empty(
    tmp_path: Path,
) -> None:
    fake = _FakePlexClient(
        PlexTrack(
            rating_key="42",
            file_path="/music/Artist - Track.mp3",
            title="Track",
            artist="Various Artists",
            album="Existing Plex Album",
            date=None,
            has_artwork=True,
        )
    )
    item = {
        "rating_key": "42",
        "expected": {
            "title": "Track",
            "artist": "Correct Artist",
            "album_artist": "Correct Artist",
            "album": None,
        },
        "differences": {
            "artist": ("Correct Artist", "Various Artists"),
            "album_artist": ("Correct Artist", "Various Artists"),
            "album": (None, "Existing Plex Album"),
        },
    }

    service = AutomationService.open(AppPaths.from_base(tmp_path))
    try:
        updated, refreshed = service._update_plex_comparison(fake, "1", item)
    finally:
        service.close()

    assert (updated, refreshed) == (1, 0)
    assert fake.updated == [
        (
            "1",
            "42",
            {
                "artist": "Correct Artist",
                "album_artist": "Correct Artist",
                "album": "Existing Plex Album",
            },
        )
    ]
    assert item["album_preserved_warning"] == (
        "Plex Album Artist was repaired while its existing album was preserved because the media "
        "tag has no album value."
    )


@pytest.mark.parametrize(
    ("policy", "effective_album", "preserved", "suggestions"),
    (
        ("preserve_plex", "Plex Album", {"album": "Plex Album"}, {}),
        ("review_plex", None, {}, {"album": "Plex Album"}),
        ("clear_plex", None, {}, {}),
    ),
)
def test_plex_empty_media_field_policy_is_explicit_and_safety_bounded(
    policy: Literal["preserve_plex", "review_plex", "clear_plex"],
    effective_album: str | None,
    preserved: dict[str, str],
    suggestions: dict[str, str],
) -> None:
    track = PlexTrack(
        rating_key="42",
        file_path="/music/Artist - Track.mp3",
        title="Track",
        artist="Artist",
        album="Plex Album",
        date=None,
        has_artwork=True,
    )

    effective, actual_preserved, actual_suggestions = (
        automation_module._plex_empty_field_effective_expected(
            {"title": "Track", "artist": "Artist", "album": None},
            track,
            policy=policy,
        )
    )

    assert effective["album"] == effective_album
    assert actual_preserved == preserved
    assert actual_suggestions == suggestions


def test_plex_review_policy_flags_blank_field_without_clearing_it(tmp_path: Path) -> None:
    fake = _FakePlexClient(
        PlexTrack("42", "/music/Track.mp3", "Track", "Artist", "Plex Album", None, True)
    )
    item = {
        "rating_key": "42",
        "effective_expected": {"title": "Track", "artist": "Artist", "album": None},
        "differences": {"album": (None, "Plex Album")},
        "empty_field_policy": "review_plex",
        "plex_import_suggestions": {"album": "Plex Album"},
    }
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    try:
        assert service._update_plex_comparison(fake, "1", item) == (0, 0)
    finally:
        service.close()
    assert fake.updated == []


def test_plex_clear_policy_clears_only_blank_album_or_date(tmp_path: Path) -> None:
    fake = _FakePlexClient(
        PlexTrack("42", "/music/Track.mp3", "Track", "Artist", "Plex Album", None, True)
    )
    item = {
        "rating_key": "42",
        "effective_expected": {"title": "Track", "artist": "Artist", "album": None},
        "differences": {"album": (None, "Plex Album")},
        "empty_field_policy": "clear_plex",
    }
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    try:
        assert service._update_plex_comparison(fake, "1", item) == (1, 0)
    finally:
        service.close()
    assert fake.updated == [("1", "42", {"album": ""})]


def test_plex_artwork_difference_uploads_the_current_embedded_cover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _FakePlexClient(
        PlexTrack(
            rating_key="42",
            parent_rating_key="album-9",
            file_path="/music/Artist - Track.mp3",
            title="Track",
            artist="Artist",
            album="Album",
            date=None,
            has_artwork=False,
        )
    )
    source = tmp_path / "Artist - Track.mp3"
    monkeypatch.setattr(
        automation_module,
        "read_media_embedded_front_cover",
        lambda path: (
            automation_module.EmbeddedArtwork(_ONE_PIXEL_PNG, "image/png")
            if path == source
            else None
        ),
    )
    item = {
        "source_path": str(source),
        "rating_key": "42",
        "artwork_rating_key": "album-9",
        "expected": {
            "title": "Track",
            "artist": "Artist",
            "album": "Album",
            "artwork": "present",
        },
        "differences": {"artwork": ("present", "missing")},
    }

    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        notes = automation_module.SyncNotes()
        notes.seen([item])
        monkeypatch.setattr(
            fake, "list_tracks_by_rating_keys", lambda keys: (fake.track,), raising=False
        )
        updated, refreshed = service._update_plex_comparison(fake, "1", item, notes=notes)
    finally:
        service.close()

    assert (updated, refreshed) == (0, 1)
    assert fake.artwork_updates == [("album-9", _ONE_PIXEL_PNG, "image/png")]
    assert fake.refreshed == []


def test_residual_plex_artwork_is_explicitly_classified_after_exact_retry() -> None:
    item = {
        "source_path": "C:/Music/Artist - Track.mp3",
        "status": "different",
        "differences": {"artwork": ("present", "present · different Plex image")},
        "artwork_content_status": "different_image",
    }
    verification = {"items": [item]}

    count = AutomationService._classify_residual_plex_artwork(
        verification, attempted_paths={"C:/Music/Artist - Track.mp3"}
    )

    assert count == 1
    assert item["artwork_content_status"] == "alternate_valid_image_after_exact_retry"
    assert "two exact uploads" in item["artwork_sync_outcome"]


def test_plex_sync_never_adds_a_cover_after_metadata_reparent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-plex-reparent-artwork")
    fake = _FakePlexClient(
        PlexTrack(
            rating_key="42",
            file_path=f"/music/{seeded.source_path.name}",
            title="Old title",
            artist="Various Artists",
            album="Old compilation",
            date=None,
            has_artwork=False,
            parent_rating_key="old-album",
        )
    )
    service = AutomationService.open(seeded.app_paths)
    monkeypatch.setattr(automation_module, "PlexPathMapper", _PortablePlexPathMapper)
    monkeypatch.setattr(service, "_plex_client", lambda _settings, **_kwargs: fake)
    monkeypatch.setattr(automation_module, "time", clock_with_sleep())
    monkeypatch.setattr(
        automation_module,
        "read_media_embedded_front_cover",
        lambda path: (
            automation_module.EmbeddedArtwork(_ONE_PIXEL_PNG, "image/png")
            if path == seeded.source_path
            else None
        ),
    )

    expected = {
        "title": "MP3 Cleaner UAT",
        "artist": "MP3 Cleaner UAT",
        "album_artist": "MP3 Cleaner UAT",
        "album": "Synthetic Source Album",
        "date": "2024",
        "artwork": "present",
    }

    comparison_reads = 0

    def comparison(_paths: list[Path], **_kwargs: object) -> dict[str, object]:
        nonlocal comparison_reads
        comparison_reads += 1
        if fake.artwork_updates:
            differences: dict[str, tuple[str, str]] = {}
            status = "synchronized"
        elif fake.updated and comparison_reads >= 3:
            differences = {"artwork": ("present", "missing")}
            status = "different"
        else:
            differences = {
                "artist": ("MP3 Cleaner UAT", "Various Artists"),
                "album_artist": ("MP3 Cleaner UAT", "Various Artists"),
                "album": ("Synthetic Source Album", "Old compilation"),
            }
            status = "different"
        item = {
            "source_path": str(seeded.source_path),
            "plex_path": f"/music/{seeded.source_path.name}",
            "rating_key": "42",
            "artist_rating_key": "new-artist",
            "artwork_rating_key": "new-album" if fake.updated else "old-album",
            "status": status,
            "differences": differences,
            "expected": expected,
            "effective_expected": expected,
            "empty_field_policy": "preserve_plex",
        }
        return {
            "items": [item],
            "counts": {
                "synchronized": int(status == "synchronized"),
                "different": int(status == "different"),
                "not_in_plex": 0,
            },
            "cancelled": False,
            "progress_events": [],
            "progress_event_count": 0,
        }

    monkeypatch.setattr(service, "compare_plex", comparison)
    try:
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_library_key": "1",
                "plex_windows_root": str(seeded.source_path.parent),
                "plex_server_root": "/music",
            }
        )
        preview = service.preview_plex_sync([seeded.source_path])
        result = service.execute_plex_sync(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
    finally:
        service.close()

    assert result["attention_count"] == 1
    assert result["metadata_update_count"] == 1
    assert result["item_refresh_count"] == 0
    assert result["artist_metadata_refresh_count"] == 1
    assert result["artist_metadata_refresh_skipped_count"] == 0
    assert result["artist_metadata_refresh_settled"] is True
    assert fake.refreshed == ["new-artist"]
    assert fake.updated == [
        (
            "1",
            "42",
            {
                "artist": "MP3 Cleaner UAT",
                "album_artist": "MP3 Cleaner UAT",
                "album": "Synthetic Source Album",
            },
        ),
    ]
    assert not fake.artwork_updates
    assert not any(event["stage"] == "settling_metadata" for event in result["progress_events"])


def test_full_auto_can_cancel_before_the_next_track_without_changing_it(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-cancel")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        preview = service.preview_full_auto([seeded.source_path])

        result = service.execute_full_auto(
            [seeded.source_path],
            confirmation_id=str(preview["confirmation_id"]),
            is_cancelled=lambda: True,
        )

        assert result["cancelled"] is True
        assert result["count"] == 0
        assert result["applied_count"] == 0
        assert isinstance(result["operation_id"], str)
        activity = [
            item
            for item in service.history()["activity"]
            if item["operation_id"] == result["operation_id"]
        ]
        assert [item["event_type"] for item in activity] == ["CANCELLED", "STARTED"]
        assert seeded.source_path.read_bytes()
    finally:
        service.close()


def test_full_auto_pause_boundary_can_stop_before_the_next_track(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-pause")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        preview = service.preview_full_auto([seeded.source_path])
        result = service.execute_full_auto(
            [seeded.source_path],
            confirmation_id=str(preview["confirmation_id"]),
            wait_for_permission=lambda: False,
        )
        assert result["cancelled"] is True
        assert result["count"] == 0
    finally:
        service.close()


def test_full_auto_item_undo_runs_filename_metadata_then_artwork_in_reverse_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    calls: list[str] = []
    plex_asked: list[bool] = []
    try:
        monkeypatch.setattr(
            service,
            "preview_full_auto_item_undo",
            lambda **_kwargs: {"preview_id": "confirmed"},
        )
        monkeypatch.setattr(
            service,
            "undo_filename_rename",
            lambda operation_id, *, synchronize_plex: (
                calls.append(operation_id)
                or plex_asked.append(synchronize_plex)
                or {"operation_id": "filename-undo"}
            ),
        )
        monkeypatch.setattr(
            service,
            "undo_review_apply",
            lambda operation_id: calls.append(operation_id) or {"operation_id": "metadata-undo"},
        )
        monkeypatch.setattr(
            service,
            "undo_artwork",
            lambda operation_id: calls.append(operation_id) or {"operation_id": "artwork-undo"},
        )
        result = service.execute_full_auto_item_undo(
            metadata_operation_id="metadata",
            filename_operation_id="filename",
            artwork_operation_ids=["artwork-1", "artwork-2"],
            confirmation_id="confirmed",
        )
        assert calls == ["filename", "metadata", "artwork-2", "artwork-1"]
        assert plex_asked == [False]
        assert result["operation_count"] == 4
    finally:
        service.close()


def test_roots_round_trip_through_automation_service(tmp_path: Path) -> None:
    paths = AppPaths.from_base(tmp_path)
    library = tmp_path / "library"
    library.mkdir()
    service = AutomationService.open(paths)
    try:
        added = service.add_root(library, recursive=False)
        assert added["path"] == str(library.absolute())
        assert added["recursive"] is False
        assert service.list_roots()["items"] == [added]
        removed = service.remove_root(library)
        assert removed == {"removed": True, "path": str(library.absolute())}
        assert service.list_roots()["items"] == []
    finally:
        service.close()


def test_system_status_is_sanitized_and_reports_schema(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    try:
        status = service.system_status()
        checked = service.system_status(integrity_check=True)
        available_addons = service.capabilities()["optional_addons"]
    finally:
        service.close()

    assert status["status"] == "ready"
    # 0.7.54: the integrity check runs on request (it no longer copies the database each time).
    assert status["integrity"] == "not_checked"
    assert checked["integrity"] == "ok"
    assert status["schema_revision"]
    assert status["optional_addons"] == checked["optional_addons"] == available_addons
    assert "database_path" not in status


def test_review_apply_preview_execute_and_undo_use_real_transaction_services(
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-automation")
    service = AutomationService.open(seeded.app_paths)
    try:
        approval = service.approve(seeded.source_path, seeded.candidate_id)
        renewal = service.approve(seeded.source_path, seeded.candidate_id)
        assert approval["renewed"] is False
        assert renewal["renewed"] is True
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        receipt = service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
        )
        assert inspect_mp3(seeded.source_path).metadata.title == "Synthetic Verified Title"
        undo = service.undo_review_apply(str(receipt["operation_id"]))
        assert undo["parent_receipt"]["operation_id"] == receipt["operation_id"]
        assert inspect_mp3(seeded.source_path).metadata.title == "Synthetic Source"
        history = service.history()
        assert history["file_transactions"]
    finally:
        service.close()


def test_review_apply_keeps_the_configured_backup_path_in_the_plan_and_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-backup-spelling")
    service = AutomationService.open(seeded.app_paths)
    backup = seeded.backup_directory
    entered = backup.parent / "unused" / ".." / backup.name
    alias = tmp_path / "alternate-recovery-spelling"
    alias.mkdir()
    resolve = Path.resolve

    def expands_to_alias(path: Path, strict: bool = False) -> Path:
        if path == entered:
            return alias
        return resolve(path, strict=strict)

    monkeypatch.setattr(Path, "resolve", expands_to_alias)
    original = seeded.source_path.read_bytes()
    try:
        with service.session_factory.begin() as session:
            settings = UserSettingsRepository(session)
            settings.save(settings.load().model_copy(update={"backup_directory": str(entered)}))
        service.approve(seeded.source_path, seeded.candidate_id)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        planned = Path(preview["manifest"]["backup_path"])
        assert planned.parent.parent == backup

        receipt = service.execute_review_apply(
            seeded.source_path, seeded.candidate_id, confirmation_id=preview["confirmation_id"]
        )
        assert Path(receipt["backup_path"]) == planned
        assert planned.read_bytes() == original
        assert not tuple(alias.iterdir())
        service.undo_review_apply(receipt["operation_id"])
        assert seeded.source_path.read_bytes() == original
    finally:
        service.close()


def test_applied_review_list_projects_the_immutable_values_actually_written(
    tmp_path: Path,
) -> None:
    """CLI, HTTP, and MCP all consume this shared automation projection."""

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-applied-projection")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve(
            seeded.source_path,
            seeded.candidate_id,
            lock_title=True,
        )
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
        )

        item = service.list_review()["items"][0]
        assert item["candidate_status"] == "applied"
        assert item["proposed_title"] == "Synthetic Source"
        assert item["current_title"] == "Synthetic Source"
        assert item["proposed_album"] == "Synthetic Verified Album"
    finally:
        service.close()


def test_database_history_backup_strategy_releases_file_after_committed_projection(
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-database-history")
    original = seeded.source_path.read_bytes()
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings({"backup_strategy": "database_history"})
        service.approve(seeded.source_path, seeded.candidate_id)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)

        receipt = service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
        )

        assert receipt["backup_retained"] is False
        assert not Path(str(receipt["backup_path"])).exists()
        assert inspect_mp3(seeded.source_path).metadata.title == "Synthetic Verified Title"
        # 0.9.10: the old tags stay in the database, so Undo makes the earlier file again.
        service.undo_review_apply(str(receipt["operation_id"]))
        assert seeded.source_path.read_bytes() == original
    finally:
        service.close()


def test_review_apply_normalizes_legacy_out_of_range_inventory_positions(
    tmp_path: Path,
) -> None:
    """A stale legacy track zero cannot block approved tag changes in any interface."""
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-legacy-track-zero")
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory.begin() as session:
            inventory = session.scalar(
                select(InventoryRecordModel).where(
                    InventoryRecordModel.path == str(seeded.source_path)
                )
            )
            assert inventory is not None
            inventory.track_number = 0
            inventory.track_total = 12
            inventory.disc_number = 10_000
            inventory.disc_total = 10_001

        service.approve(seeded.source_path, seeded.candidate_id)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)

        values = preview["manifest"]["managed_values"]
        assert values["track_number"] is None
        assert values["track_total"] is None
        assert values["disc_number"] is None
        assert values["disc_total"] is None

        service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
        )
        metadata = inspect_mp3(seeded.source_path).metadata
        assert (metadata.track_number, metadata.track_total) == (None, None)
        assert (metadata.disc_number, metadata.disc_total) == (None, None)
    finally:
        service.close()


@pytest.mark.parametrize(
    ("companion_name", "naming_template", "should_move"),
    [
        (".lrc", "{artist} - {title}.mp3", True),
        (".png", "{artist}/{title}.mp3", True),
        ("back.jpg", "{artist}/{title}.mp3", True),
        ("disc1.png", "{artist}/{title}.mp3", True),
        ("Folder.jpg", "{artist}/{title}.mp3", True),
        ("Folder.jpg", "{artist} - {title}.mp3", False),
        (None, "{artist} - {title}.mp3", False),
    ],
)
def test_review_apply_previews_carries_and_undoes_companion_moves(
    tmp_path: Path, companion_name: str | None, naming_template: str, should_move: bool
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-apply-companion")
    source = seeded.source_path
    original = source.read_bytes()
    companion = None
    if companion_name:
        companion = (
            source.with_suffix(companion_name)
            if companion_name.startswith(".")
            else source.with_name(companion_name)
        )
        companion.write_bytes(b"synthetic companion")
    service = AutomationService.open(seeded.app_paths)
    try:
        assert service._settings().lyrics_write_lrc is False
        service.approve(source, seeded.candidate_id)
        kept = service.preview_review_apply(source, seeded.candidate_id)
        assert kept.get("path_change_hold") is None
        assert kept["companions"] == []
        options = {"path_update_mode": "standardized", "naming_template": naming_template}
        preview = service.preview_review_apply(source, seeded.candidate_id, **options)
        assert preview.get("path_change_hold") is None
        assert preview["requires_source_removal"]
        target = Path(preview["manifest"]["target_path"])
        expected_target = None
        if should_move:
            assert companion is not None and companion_name is not None
            expected_target = (
                target.with_suffix(companion_name)
                if companion_name.startswith(".")
                else target.with_name(companion_name)
            )
            assert [item["target_path"] for item in preview["companions"]] == [str(expected_target)]
            assert preview["companions"][0]["source"]["path"] == str(companion)
        else:
            assert preview["companions"] == []
        receipt = service.execute_review_apply(
            source,
            seeded.candidate_id,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            **options,
        )
        assert receipt.get("path_change_hold") is None
        assert not source.exists()
        assert (
            inspect_mp3(Path(receipt["target_path"])).metadata.title == "Synthetic Verified Title"
        )
        if expected_target is not None:
            assert companion is not None and not companion.exists()
            assert expected_target.read_bytes() == b"synthetic companion"
        service.undo_review_apply(receipt["operation_id"])
        assert source.read_bytes() == original
        assert not target.exists()
        if companion is not None:
            assert companion.read_bytes() == b"synthetic companion"
        if expected_target is not None:
            assert not expected_target.exists()
    finally:
        service.close()


def test_apply_moving_confirmation_is_stale_when_a_companion_appears(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-late-apply-companion")
    source = seeded.source_path
    original = source.read_bytes()
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings({"path_update_mode": "standardized"})
        service.approve(source, seeded.candidate_id)
        old = service.preview_review_apply(source, seeded.candidate_id)
        assert old["requires_source_removal"]
        companion = source.with_suffix(".lrc")
        companion.write_bytes(b"late companion")
        with pytest.raises(
            ValueError, match=r"what would be written for .* changed since the preview"
        ):
            service.execute_review_apply(
                source,
                seeded.candidate_id,
                confirmation_id=old["confirmation_id"],
                source_removal_confirmation_id=old["source_removal_confirmation_id"],
            )
        assert source.read_bytes() == original
        assert not Path(old["manifest"]["target_path"]).exists()
        fresh = service.preview_review_apply(source, seeded.candidate_id)
        assert fresh["companions"][0]["source"]["path"] == str(companion)
        receipt = service.execute_review_apply(
            source,
            seeded.candidate_id,
            confirmation_id=fresh["confirmation_id"],
            source_removal_confirmation_id=fresh["source_removal_confirmation_id"],
        )
        assert not companion.exists()
        assert Path(receipt["target_path"]).with_suffix(".lrc").read_bytes() == b"late companion"
    finally:
        service.close()


@pytest.mark.parametrize(("late_image", "lyrics"), [(False, False), (True, False), (True, True)])
@pytest.mark.parametrize("metadata_route", [True, False])
def test_full_auto_copies_confirmed_partial_album_images(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    metadata_route: bool,
    late_image: bool,
    lyrics: bool,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-image-copy")
    source = seeded.source_path
    remaining = source.with_name("Synthetic Remaining.mp3")
    shutil.copy2(source, remaining)
    image = source.with_name("disc.png")
    if lyrics:
        source.with_suffix(".lrc").write_bytes(b"synthetic lyrics")
    if not late_image:
        image.write_bytes(b"synthetic disc image")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "path_update_mode": "standardized",
                "naming_template": "{artist}/{title}.mp3",
            }
        )
        monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 1})
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
        if metadata_route:
            service.approve(source, seeded.candidate_id, lock_album=True)
            review = service._review_queue_item(source)
            assert review is not None
            monkeypatch.setattr(
                service,
                "_full_auto_review_selection",
                lambda _path: (replace(review, current_artwork_count=1), True),
            )
            monkeypatch.setattr(service, "discover_artwork", lambda *_a, **_k: {})
        else:
            with service.session_factory.begin() as session:
                record = session.scalar(select(InventoryRecordModel))
                assert record is not None
                record.review_state = "not_ready"
                record.identification_state = "identified"
                record.provider_lookup_state = "completed"
            monkeypatch.setattr(service, "_review_queue_item", lambda _path: None)
        preview = service.preview_full_auto([source])
        if late_image:

            def research(*_args, **_kwargs):
                image.write_bytes(b"synthetic disc image")
                return {"requested": 1}

            monkeypatch.setattr(service, "process_library", research)
            result = service.execute_full_auto([source], confirmation_id=preview["confirmation_id"])
            assert source.is_file() and remaining.is_file()
            pending = result["items"][0]["companion_review"]["companions"]
            (review_copy,) = [move for move in pending if move.get("copy")]
            assert review_copy["copy"] and review_copy["source"]["path"] == str(image)
            preview = service.preview_full_auto([source])
            monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 1})
        (copy,) = [
            move
            for option in preview["preview"]["companion_moves"]
            for move in option["companions"]
            if move.get("copy")
        ]
        if late_image:
            assert review_copy == copy
        target_image = Path(copy["target_path"])
        assert not target_image.exists()
        result = service.execute_full_auto([source], confirmation_id=preview["confirmation_id"])
        assert not source.exists(), result
        assert remaining.is_file()
        assert image.read_bytes() == b"synthetic disc image"
        assert target_image.is_file(), result
        assert target_image.read_bytes() == b"synthetic disc image"
    finally:
        service.close()


@pytest.mark.skipif(os.name != "nt", reason="Windows opens a second handle for album copies")
@pytest.mark.parametrize("changed", [False, True], ids=["same-bytes", "other-bytes"])
def test_album_copy_checks_the_bytes_when_the_stage_id_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changed: bool
) -> None:
    """A replacement and a renumbered share both need a fresh check at the name."""
    from beatneat.application import exact_files
    from beatneat.application.metadata_mutation import MetadataMutationError

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-album-stage")
    source = seeded.source_path
    shutil.copy2(source, source.with_name("Sibling.mp3"))
    source.with_name("front.png").write_bytes(b"synthetic cover")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve(source, seeded.candidate_id, lock_album=True)
        options = {"path_update_mode": "standardized", "naming_template": "{album}/{title}.mp3"}
        preview = service.preview_review_apply(source, seeded.candidate_id, **options)
        stage = Path(preview["manifest"]["staging_path"])
        saved = tmp_path / "parked.mp3"
        hold = exact_files.hold

        def swap(path, *args, **kwargs):
            if path == stage and kwargs.get("move") and not saved.exists():
                stage.rename(saved)
                shutil.copy2(saved, stage)
                if changed:
                    original = saved.read_bytes()
                    stage.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
                    shutil.copystat(saved, stage)
            return hold(path, *args, **kwargs)

        monkeypatch.setattr(exact_files, "hold", swap)

        def execute() -> None:
            service.execute_review_apply(
                source,
                seeded.candidate_id,
                confirmation_id=preview["confirmation_id"],
                source_removal_confirmation_id=preview["source_removal_confirmation_id"],
                **options,
            )

        target = Path(preview["manifest"]["target_path"])
        if changed:
            with pytest.raises(MetadataMutationError):
                execute()
            assert saved.is_file() and source.is_file()
            assert not target.exists()
            original = saved.read_bytes()
            assert stage.read_bytes() == original[:-1] + bytes([original[-1] ^ 1])
        else:
            execute()
            assert target.read_bytes() == saved.read_bytes()
            assert not source.exists()
    finally:
        service.close()


def test_apply_copies_only_shared_art_of_the_effective_album(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-partial-image-copy")
    source = seeded.source_path
    sibling = source.with_name("Synthetic Sibling.mp3")
    shutil.copy2(source, sibling)
    cover = source.with_name("front.png")
    cover.write_bytes(b"synthetic cover")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve(source, seeded.candidate_id, lock_album=True)
        options = {"path_update_mode": "standardized", "naming_template": "{album}/{title}.mp3"}
        preview = service.preview_review_apply(source, seeded.candidate_id, **options)
        (copy,) = preview["companions"]
        assert copy["copy"] and copy["source"]["path"] == str(cover)
        target = Path(copy["target_path"])
        assert not target.exists()
        result = service.execute_review_apply(
            source,
            seeded.candidate_id,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            **options,
        )
        assert target.read_bytes() == cover.read_bytes() == b"synthetic cover"
        assert sibling.is_file()
        cover.write_bytes(b"updated original cover")
        service.undo_review_apply(result["operation_id"])
        assert source.is_file() and not target.exists()
        assert cover.read_bytes() == b"updated original cover"
    finally:
        service.close()


def test_recovery_preserves_an_ambiguous_published_album_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import exact_files
    from beatneat.application.file_recovery import recover_file_transactions
    from beatneat.db.file_transaction_repository import FileTransactionEventStore

    class Interrupted(BaseException):
        pass

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-interrupted-album-copy")
    source = seeded.source_path
    original = source.read_bytes()
    shutil.copy2(source, source.with_name("Synthetic Remaining.mp3"))
    cover = source.with_name("Folder.jpg")
    cover.write_bytes(b"synthetic shared cover")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve(source, seeded.candidate_id, lock_album=True)
        options = {"path_update_mode": "standardized", "naming_template": "{album}/{title}.mp3"}
        preview = service.preview_review_apply(source, seeded.candidate_id, **options)
        (copy,) = preview["companions"]
        target_cover = Path(copy["target_path"])
        target = Path(preview["manifest"]["target_path"])
        retire = exact_files.retire

        def interrupt(path, identity, **options):
            if path == source:
                raise Interrupted("Synthetic interruption after image publication")
            retire(path, identity, **options)

        with monkeypatch.context() as patched:
            patched.setattr(exact_files, "retire", interrupt)
            with pytest.raises(Interrupted):
                service.execute_review_apply(
                    source,
                    seeded.candidate_id,
                    confirmation_id=preview["confirmation_id"],
                    source_removal_confirmation_id=preview["source_removal_confirmation_id"],
                    **options,
                )
        summary = recover_file_transactions(FileTransactionEventStore(service.session_factory))
        assert summary.recovery_required == 1
        assert source.read_bytes() == original and target.is_file()
        assert target_cover.read_bytes() == cover.read_bytes() == b"synthetic shared cover"
    finally:
        service.close()


def test_apply_leaves_shared_art_locally_with_the_sibling_track(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-apply-siblings")
    source = seeded.source_path
    sibling = source.with_name("Synthetic Sibling.mp3")
    shutil.copy2(source, sibling)
    sibling_bytes = sibling.read_bytes()
    cover = source.with_name("Folder.jpg")
    lyrics = source.with_suffix(".lrc")
    cover.write_bytes(b"Synthetic shared art")
    lyrics.write_bytes(b"Synthetic track lyrics")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve(source, seeded.candidate_id)
        options = {
            "path_update_mode": "standardized",
            "naming_template": "{artist}/{title}.mp3",
        }
        preview = service.preview_review_apply(source, seeded.candidate_id, **options)
        assert [move["source"]["path"] for move in preview["companions"]] == [str(lyrics)]
        receipt = service.execute_review_apply(
            source,
            seeded.candidate_id,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            **options,
        )
        moved = Path(receipt["target_path"])
        assert moved.with_suffix(".lrc").read_bytes() == b"Synthetic track lyrics"
        assert not (moved.parent / cover.name).exists()
        assert cover.read_bytes() == b"Synthetic shared art"
        assert sibling.read_bytes() == sibling_bytes
        service.undo_review_apply(receipt["operation_id"])
        assert lyrics.read_bytes() == b"Synthetic track lyrics"
        assert cover.read_bytes() == b"Synthetic shared art"
        assert sibling.read_bytes() == sibling_bytes
    finally:
        service.close()


def test_apply_refuses_a_folder_companion_role_that_appears_during_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.filename_rename import FilenameRenameService
    from beatneat.application.metadata_mutation import MetadataMutationError

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-apply-image-collision")
    source = seeded.source_path
    original = source.read_bytes()
    cover = source.with_name("back.jpg")
    cover.write_bytes(b"Synthetic back cover")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve(source, seeded.candidate_id)
        options = {
            "path_update_mode": "standardized",
            "naming_template": "{artist}/{title}.mp3",
        }
        preview = service.preview_review_apply(source, seeded.candidate_id, **options)
        planned = Path(preview["companions"][0]["target_path"])
        competing = planned.with_suffix(".png")
        move_member = FilenameRenameService._move_member

        def race(member, *, operation_id):
            move_member(member, operation_id=operation_id)
            if member.target_path == planned:
                competing.write_bytes(b"A late image")

        monkeypatch.setattr(FilenameRenameService, "_move_member", staticmethod(race))
        with pytest.raises(MetadataMutationError, match="destination role is occupied"):
            service.execute_review_apply(
                source,
                seeded.candidate_id,
                confirmation_id=preview["confirmation_id"],
                source_removal_confirmation_id=preview["source_removal_confirmation_id"],
                **options,
            )
        assert source.read_bytes() == original
        assert not Path(preview["manifest"]["target_path"]).exists()
        assert cover.read_bytes() == b"Synthetic back cover"
        assert not planned.exists()
        assert competing.read_bytes() == b"A late image"
    finally:
        service.close()


@pytest.mark.parametrize(
    "interruption",
    ["restart", "retirement_failure", "restart_target_replaced"],
)
def test_apply_recovery_preserves_exact_companion_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, interruption: str
) -> None:
    from beatneat.application import exact_files, filesystem_safety, recovery_retirement
    from beatneat.application.file_recovery import recover_file_transactions
    from beatneat.application.metadata_mutation import MetadataMutationError
    from beatneat.db.file_transaction_repository import FileTransactionEventStore

    class SimulatedCrash(BaseException):
        pass

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-apply-recovery")
    source = seeded.source_path
    original = source.read_bytes()
    lyrics = source.with_suffix(".lrc")
    lyrics_bytes = b"Synthetic lyrics"
    lyrics.write_bytes(lyrics_bytes)
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve(source, seeded.candidate_id)
        options = {
            "path_update_mode": "standardized",
            "naming_template": "{artist} - {title}.mp3",
        }
        preview = service.preview_review_apply(source, seeded.candidate_id, **options)
        target = Path(preview["manifest"]["target_path"])
        lyrics_target = target.with_suffix(".lrc")
        finish_removal = exact_files.retire
        restarted = interruption != "retirement_failure"

        def interrupt(path, identity, **options):
            if restarted and path == source:
                raise SimulatedCrash("Synthetic crash before audio retirement")
            if interruption == "retirement_failure" and path == lyrics:
                raise PermissionError("Synthetic sharing refusal after companion publication")
            finish_removal(path, identity, **options)

        with monkeypatch.context() as patched:
            patched.setattr(exact_files, "retire", interrupt)
            error = SimulatedCrash if restarted else MetadataMutationError
            with pytest.raises(error):
                service.execute_review_apply(
                    source,
                    seeded.candidate_id,
                    confirmation_id=preview["confirmation_id"],
                    source_removal_confirmation_id=preview["source_removal_confirmation_id"],
                    **options,
                )
        assert lyrics_target.read_bytes() == lyrics_bytes
        assert source.read_bytes() == original and target.is_file()
        backup = Path(preview["manifest"]["backup_path"])
        assert (backup.parent / "companions" / lyrics.name).read_bytes() == lyrics_bytes
        store = FileTransactionEventStore(service.session_factory)
        displaced = tmp_path / "displaced-published-audio.mp3"
        replacement = b"synthetic unrelated destination"
        published = target.read_bytes()
        # The last step that still finds the file by its name. Windows opens it there and then
        # removes the open file. Linux and macOS take the name into a private folder.
        retirement, step = (
            (filesystem_safety, "_open_shared_delete_descriptor")
            if os.name == "nt"
            else (recovery_retirement, "_take")
        )
        take = getattr(retirement, step)
        swapped = []

        def swap_before_retirement(found: Any, *rest: Any) -> Any:
            name = found if isinstance(found, Path) else target.parent / found.name
            if name == target and not swapped:
                os.rename(target, displaced)
                target.write_bytes(replacement)
                swapped.append(target)
            return take(found, *rest)

        with monkeypatch.context() as patched:
            if interruption == "restart_target_replaced":
                patched.setattr(retirement, step, swap_before_retirement)
            summary = recover_file_transactions(store)
        assert swapped == ([target] if interruption == "restart_target_replaced" else [])
        assert source.read_bytes() == original
        assert lyrics.read_bytes() == lyrics_bytes
        if interruption == "restart_target_replaced":
            assert summary.recovery_required == 1
            assert displaced.read_bytes() == published
            assert target.read_bytes() == replacement
            assert not lyrics_target.exists()
            assert [
                path.name for path in target.parent.iterdir() if path.name.startswith(".")
            ] == []
            (attention,) = service.recovery_attention()["items"]
            assert attention["event_type"] == "RECOVERY_REQUIRED"
            assert {str(source), str(target)} <= set(attention["affected_paths"])
        elif interruption == "restart":
            assert summary.recovered_not_promoted == 1
            assert not target.exists() and not lyrics_target.exists()
        else:
            assert any(event.event_type == "RECOVERY_REQUIRED" for event in store.list_attention())
            assert target.is_file() and lyrics_target.read_bytes() == lyrics_bytes
    finally:
        service.close()


def test_review_apply_collision_preserves_destination_and_previews_tag_only_fallback(
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-automation-collision")
    backup = tmp_path / "collision-backups"
    backup.mkdir()
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {
                "path_update_mode": "standardized",
                "naming_template": "{artist}/{title}.mp3",
                "backup_directory": str(backup),
                # The tag-only fallback (0.7.96); since 0.7.97 the default gives other audio a
                # numbered name (test_v0797a_title_repeats.py).
                "tranche_filename_collisions": "attention_only",
            }
        )
        service.approve(seeded.source_path, seeded.candidate_id)
        initial = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        requested_target = Path(initial["manifest"]["target_path"])
        assert initial["path_change_kind"] == "move"
        requested_target.parent.mkdir(parents=True, exist_ok=True)
        requested_target.write_bytes(b"occupied destination")

        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)

        assert preview["manifest"]["target_path"] == str(seeded.source_path)
        assert preview["requires_source_removal"] is False
        assert preview["path_change_kind"] == "none"
        assert preview["skipped_occupied_destination"] == str(requested_target)
        assert "rename" in preview["warning"].casefold()
        assert requested_target.read_bytes() == b"occupied destination"
    finally:
        service.close()


def test_library_scan_process_audit_export_and_history_use_real_services(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-library-automation")
    service = AutomationService.open(seeded.app_paths)
    try:
        scan = service.scan(selected_files=[seeded.source_path])
        assert scan["files_seen"] == 1
        jobs = service.list_jobs()
        assert jobs["count"] >= 1
        inventory = service.list_inventory(limit=10)
        assert inventory["total"] == 1
        pipeline = service.pipeline_summary()
        assert pipeline["total"] == pipeline["accounted"] == 1
        assert pipeline["reconciled"] is True
        item = service.get_inventory(seeded.source_path)
        assert item["path"] == str(seeded.source_path)

        audit = service.integrity_audit([seeded.source_path])
        assert len(audit["results"]) == 1

        class FakeFingerprintService:
            def __init__(self, *_args: object, **_kwargs: object) -> None:
                pass

            @staticmethod
            def fingerprint_file(path: Path) -> dict[str, str]:
                return {"path": str(path), "state": "ready"}

        class FakeIdentificationService:
            @staticmethod
            def identify(path: Path) -> dict[str, str]:
                return {"path": str(path), "state": "identified"}

        class FakeLibraryProcessingService:
            def __init__(self, **_kwargs: object) -> None:
                pass

            @staticmethod
            def process(
                paths: tuple[Path, ...], _cancellation: object, **_kwargs: object
            ) -> dict[str, int]:
                return {"requested": len(paths), "audited": len(paths)}

        monkeypatch.setattr(automation_module, "ChromaprintAdapter", lambda **_kwargs: object())
        monkeypatch.setattr(automation_module, "FingerprintService", FakeFingerprintService)
        monkeypatch.setattr(
            automation_module,
            "create_identification_service",
            lambda *_args, **_kwargs: FakeIdentificationService(),
        )
        monkeypatch.setattr(
            automation_module,
            "create_deep_research_service",
            lambda *_args, **_kwargs: FakeIdentificationService(),
        )
        monkeypatch.setattr(
            automation_module, "LibraryProcessingService", FakeLibraryProcessingService
        )
        assert service.fingerprint([seeded.source_path])["count"] == 1
        assert service.identify([seeded.source_path])["mode"] == "fingerprint"
        assert service.identify([seeded.source_path], deep=True)["mode"] == "deep"
        processed = service.process_library([seeded.source_path])
        assert processed == {"requested": 1, "audited": 1}

        export_path = tmp_path / "library.json"
        exported = service.export_library(export_path, export_format="json")
        assert exported["record_count"] == 1
        assert export_path.is_file()
        assert "activity" in service.history(limit=10)
    finally:
        service.close()


def test_filename_rename_preview_execute_history_and_undo_use_shared_service(
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-filename-automation")
    backup = tmp_path / "filename-backups"
    backup.mkdir()
    service = AutomationService.open(seeded.app_paths)
    original_bytes = seeded.source_path.read_bytes()
    sidecar = seeded.source_path.with_suffix(".lrc")
    sidecar.write_bytes(b"[00:04.16]Synthetic synced lyrics")
    try:
        service.update_settings(
            {
                "path_update_mode": "standardized",
                "naming_template": "{artist}/{title}.mp3",
                "backup_directory": str(backup),
            }
        )
        preview = service.invoke("library.rename.preview", {"paths": [str(seeded.source_path)]})
        assert preview["recovery_capacity"]["allowed"] is True
        assert preview["renamed_count"] == 1
        assert preview["unchanged_count"] == 0
        assert preview["skipped_count"] == 0
        assert preview["skipped"] == []
        target = Path(preview["changes"][0]["target"])
        assert preview["companion_changes"] == [
            {"source": str(sidecar), "target": str(target.with_suffix(".lrc"))}
        ]
        receipt = service.invoke(
            "library.rename.execute",
            {
                "paths": [str(seeded.source_path)],
                "confirmation_id": str(preview["confirmation_id"]),
            },
        )
        assert target.read_bytes() == original_bytes
        assert receipt["companion_changes"] == preview["companion_changes"]
        assert target.with_suffix(".lrc").read_bytes() == b"[00:04.16]Synthetic synced lyrics"
        assert service.get_inventory(target)["path"] == str(target)
        history = service.history(limit=20)
        assert history["filename_transactions"]
        undo = service.invoke("library.rename.undo", {"operation_id": str(receipt["operation_id"])})
        assert undo["restored_count"] == 1
        assert seeded.source_path.read_bytes() == original_bytes
        assert undo["restored_companion_paths"] == [str(sidecar)]
        assert sidecar.read_bytes() == b"[00:04.16]Synthetic synced lyrics"
    finally:
        service.close()


def test_recovery_capacity_is_visible_in_preview_and_blocks_execution(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-recovery-capacity")
    backup = tmp_path / "capacity-backups"
    backup.mkdir()
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {
                "backup_directory": str(backup),
                "recovery_limit_mode": "disk_space",
                "recovery_max_bytes": 1,
            }
        )
        service.approve(seeded.source_path, seeded.candidate_id)

        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)

        assert preview["recovery_capacity"]["allowed"] is False
        assert "disk-space limit" in preview["recovery_capacity"]["message"]
        with pytest.raises(ValueError, match="Recovery location limit reached"):
            service.execute_review_apply(
                seeded.source_path,
                seeded.candidate_id,
                confirmation_id=str(preview["confirmation_id"]),
            )
        assert seeded.source_path.is_file()
    finally:
        service.close()


def test_review_approval_can_freeze_kept_current_values(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-automation-lock")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve(
            seeded.source_path,
            seeded.candidate_id,
            lock_filename=True,
            lock_title=True,
            lock_artist=True,
            lock_album=True,
            lock_date=True,
            lock_genre=True,
            lock_composer=True,
            lock_producer=True,
            lock_publisher=True,
        )
        preview = service.preview_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            lock_title=True,
            lock_album=True,
        )
        managed = preview["manifest"]["managed_values"]
        assert managed["title"] == "Synthetic Source"
        assert managed["artist"] == "MP3 Cleaner UAT"
        assert managed["album"] == "Synthetic Source Album"
        assert Path(preview["manifest"]["target_path"]).name == seeded.source_path.name
        review_item = service.list_review()["items"][0]
        assert review_item["effective_change_state"] == "no_changes"
        assert review_item["proposed_title"] == "Synthetic Source"
        assert review_item["proposed_artist"] == "MP3 Cleaner UAT"
        assert review_item["proposed_album"] == "Synthetic Source Album"
    finally:
        service.close()


def test_review_approve_all_records_decisions_without_writing_media(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-approve-all")
    service = AutomationService.open(seeded.app_paths)
    try:
        result = service.approve_all()
        assert result["approved"] == 1
        assert result["media_changed"] is False
        assert inspect_mp3(seeded.source_path).metadata.title == "Synthetic Source"
    finally:
        service.close()


def test_review_approve_all_leaves_unknown_provider_proposals_for_review(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-unknown-approve-all")
    before = seeded.source_path.read_bytes()
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory.begin() as session:
            candidate = session.get(IdentificationCandidateModel, seeded.candidate_id)
            assert candidate is not None
            candidate.provider = "fake-musicbrainz-x"
        result = service.invoke("review.approve_all", {})
        assert result["approved"] == 0
        assert result["skipped_unrecognized_providers"] == 1
        assert service._review_queue_item(seeded.source_path).review_state == "required"
    finally:
        service.close()
    assert seeded.source_path.read_bytes() == before


def test_review_approve_all_skips_explicit_filename_identity_conflicts(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-approve-all-conflict")
    service = AutomationService.open(seeded.app_paths)
    try:
        renamed = seeded.source_path.with_name("MP3 Cleaner UAT - Synthetic Source.mp3")
        seeded.source_path.rename(renamed)
        with service.session_factory.begin() as session:
            candidate = session.get(IdentificationCandidateModel, seeded.candidate_id)
            assert candidate is not None
            candidate.artist = "Unrelated Artist"
            inventory = session.scalar(select(InventoryRecordModel))
            assert inventory is not None
            inventory.path = str(renamed)
            inventory.normalized_path = normalize_path(renamed)
            inventory.filename = renamed.name

        assert service.approve_all()["approved"] == 0
    finally:
        service.close()


def test_review_approval_allows_explicit_album_risk_choice_across_automation_boundary(
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-album-risk")
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory.begin() as session:
            candidate = session.get(IdentificationCandidateModel, seeded.candidate_id)
            assert candidate is not None
            candidate.album = "The Platinum Collection"
            candidate.provider = "musicbrainz-deep-research"
            candidate.query_summary = "Legacy Deep Research chronology."

        approved = service.approve(seeded.source_path, seeded.candidate_id)
        assert approved["approved"] is True
        assert approved["album_recheck_recommended"] is True
        assert service.approve_all()["approved"] == 0

        kept = service.approve(
            seeded.source_path,
            seeded.candidate_id,
            lock_album=True,
        )
        assert kept["approved"] is True
    finally:
        service.close()


def test_recheck_original_albums_uses_complete_current_review_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-original-album-recheck")
    service = AutomationService.open(seeded.app_paths)
    researched: list[Path] = []

    class Processor:
        def identify(self, path: Path) -> IdentificationOutcome:
            researched.append(path)
            return IdentificationOutcome(
                "review_required", 1, "synthetic-original-album-run", "Original album proven."
            )

    monkeypatch.setattr(
        automation_module,
        "create_deep_research_service",
        lambda *_args, **_kwargs: Processor(),
    )
    try:
        result = service.recheck_original_albums()

        assert result["requested"] == 1
        assert result["review_required"] == 1
        assert result["media_changed"] is False
        assert researched == [seeded.source_path]
    finally:
        service.close()


def test_review_reject_records_auditable_decision_without_writing_media(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-reject-automation")
    original = seeded.source_path.read_bytes()
    service = AutomationService.open(seeded.app_paths)
    try:
        result = service.reject(
            seeded.source_path,
            seeded.candidate_id,
            reason="Rejected by automation regression test.",
        )
        assert result["kept_unresolved"] is True
        assert seeded.source_path.read_bytes() == original
        assert service.history()["decisions"][0]["decision"] == "kept_unresolved"
        with pytest.raises(ValueError, match="reason is required"):
            service.reject(seeded.source_path, seeded.candidate_id, reason="   ")
    finally:
        service.close()


@pytest.mark.parametrize(
    "companion_scope", [None, "separate", "whole_album", "partial_album", "changed_predecessor"]
)
def test_bulk_review_preview_execute_and_undo_use_shared_transaction_services(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, companion_scope: str | None
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-bulk-automation")
    second_folder = (
        seeded.media_directory / "Other"
        if companion_scope == "separate"
        else seeded.media_directory
    )
    second_folder.mkdir(exist_ok=True)
    second = second_folder / "Synthetic Source Two.mp3"
    shutil.copy2(seeded.source_path, second)
    companions = {}
    if companion_scope is not None:
        companions = {
            second.with_suffix(".lrc"): b"Synthetic second lyrics",
            seeded.source_path.with_name("back.png"): b"Synthetic folder art",
        }
        if companion_scope == "separate":
            companions[seeded.source_path.with_suffix(".lrc")] = b"Synthetic first lyrics"
    if companion_scope == "partial_album":
        sibling = seeded.source_path.with_name("Synthetic Remaining.mp3")
        shutil.copy2(seeded.source_path, sibling)
    for path, payload in companions.items():
        path.write_bytes(payload)
    service = AutomationService.open(seeded.app_paths)
    try:
        assert service.scan(selected_files=[second])["files_seen"] == 1
        with service.session_factory.begin() as session:
            second_candidate = IdentificationReviewRepository(session).replace_candidates(
                second,
                (
                    CandidateProposal(
                        provider="synthetic",
                        provider_recording_id="bulk-recording-two",
                        provider_release_id="bulk-release-two",
                        title="Synthetic Bulk Two",
                        artist="MP3 Cleaner UAT",
                        album="Synthetic Verified Album",
                        release_group_id="bulk-group-two",
                        release_date="2026-01-01",
                        original_release_date="2026-01-01",
                        edition="Synthetic test edition",
                        source_url=None,
                        confidence_score=0.93,
                        rank=1,
                        query_summary="Offline bulk automation test proposal.",
                        retrieved_at=datetime.now(UTC),
                    ),
                ),
            )[0]
        lock_album = companion_scope == "partial_album"
        service.approve(seeded.source_path, seeded.candidate_id, lock_album=lock_album)
        service.approve(second, second_candidate.id, lock_album=lock_album)
        if companion_scope is not None:
            service.update_settings(
                {
                    "path_update_mode": "standardized",
                    "naming_template": "{artist}/{title}.mp3",
                    "backup_strategy": "database_history",
                }
            )
        selections = [
            {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
            {"path": str(second), "candidate_id": second_candidate.id},
        ]

        preview = service.preview_bulk_review_apply(selections)
        if companion_scope is not None:
            assert {move["source"]["path"] for move in preview["companions"]} == {
                str(path) for path in companions
            }
        with pytest.raises(ValueError, match="confirmation"):
            service.execute_bulk_review_apply(selections, confirmation_id="stale")
        if companion_scope in {"whole_album", "changed_predecessor"}:
            leader = preview["plan"]["members"][-1]["manifest"]
            assert [move["source"]["path"] for move in leader["folder_departures"]] == [
                str(seeded.source_path)
            ]
        if companion_scope == "changed_predecessor":
            from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationError
            from beatneat.application.file_projection import FileProjectionService

            first_target = Path(preview["plan"]["members"][0]["manifest"]["target_path"])
            second_target = Path(preview["plan"]["members"][1]["manifest"]["target_path"])
            project = FileProjectionService.project
            changed_bytes: bytes | None = None

            def change_first_target(projection, operation_id):
                nonlocal changed_bytes
                result = project(projection, operation_id)
                if changed_bytes is None:
                    original = first_target.read_bytes()
                    file_stat = first_target.stat()
                    changed_bytes = original[:-1] + bytes([original[-1] ^ 1])
                    first_target.write_bytes(changed_bytes)
                    os.utime(first_target, ns=(file_stat.st_atime_ns, file_stat.st_mtime_ns))
                return result

            monkeypatch.setattr(FileProjectionService, "project", change_first_target)
            with pytest.raises(
                BulkMetadataMutationError, match="an earlier audio owner does not match"
            ) as problem:
                service.execute_bulk_review_apply(
                    selections,
                    confirmation_id=preview["confirmation_id"],
                    source_removal_confirmation_id=preview["source_removal_confirmation_id"],
                )
            assert problem.value.compensated is False
            stopped = problem.value.stopped
            assert stopped is not None and stopped.set_aside.state == "unchanged"
            assert [member.target_path for member in stopped.kept] == [first_target]
            assert changed_bytes is not None and first_target.read_bytes() == changed_bytes
            assert not second_target.exists()
            assert second.is_file()
            assert seeded.source_path.with_name("back.png").read_bytes() == b"Synthetic folder art"
            assert not (second_target.parent / "back.png").exists()
            return
        receipt = service.execute_bulk_review_apply(
            selections,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
        first_target, second_target = (
            Path(member["target_path"]) for member in receipt["member_receipts"]
        )
        assert inspect_mp3(first_target).metadata.title == "Synthetic Verified Title"
        assert inspect_mp3(second_target).metadata.title == "Synthetic Bulk Two"
        for move in preview.get("companions", []):
            old, new = Path(move["source"]["path"]), Path(move["target_path"])
            expected_copy = companion_scope == "partial_album" and old.suffix == ".png"
            assert old.exists() == expected_copy
            assert bool(move.get("copy")) == expected_copy
            assert new.read_bytes() == companions[old]

        undone = service.undo_bulk_review_apply(str(receipt["operation_id"]))
        assert undone["parent_receipt"]["operation_id"] == receipt["operation_id"]
        assert inspect_mp3(seeded.source_path).metadata.title == "Synthetic Source"
        assert inspect_mp3(second).metadata.title == "Synthetic Source"
        for move in preview.get("companions", []):
            old, new = Path(move["source"]["path"]), Path(move["target_path"])
            assert old.read_bytes() == companions[old]
            assert not new.exists()
    finally:
        service.close()


@pytest.mark.parametrize("scoped", [False, True])
@pytest.mark.parametrize("independent", [False, True])
def test_artwork_discovery_preview_embed_and_undo_use_shared_transaction_services(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scoped: bool, independent: bool
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-artwork-automation")
    original = seeded.source_path.read_bytes()
    sibling = seeded.source_path.with_name("Synthetic Album Sibling.mp3")
    shutil.copy2(seeded.source_path, sibling)
    sibling_tags = ID3(sibling)
    sibling_tags.delall("TALB")
    sibling_tags.add(TALB(encoding=3, text=["Legacy Sibling Album"]))
    sibling_tags.save(sibling)
    sibling_before = sibling.read_bytes()
    image_url = (
        "https://is1-ssl.mzstatic.com/image/front.png"
        if independent
        else "https://coverartarchive.org/release/test/front"
    )
    image_provider = "itunes" if independent else "coverartarchive"
    image = CoverArtImage(
        image_id=7,
        image_url=image_url,
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Synthetic automation artwork",
        provider_key=image_provider,
    )
    discovery = ArtworkDiscovery(
        release=None,
        candidates=(
            ArtworkCandidate(
                image=image,
                thumbnail=ArtworkImageBytes(
                    url=image_url,
                    content_type="image/png",
                    data=_ONE_PIXEL_PNG,
                    width=1,
                    height=1,
                    final_url=image_url,
                ),
            ),
        ),
        context_id=seeded.candidate_id,
        collection_binding=(
            automation_module.ArtworkCollectionBinding(
                "itunes-collection-7", "MP3 Cleaner UAT", "Synthetic Verified Album"
            )
            if independent
            else None
        ),
    )

    discover_calls: list[tuple[object, ...]] = []
    fetch_calls: list[int] = []

    class SyntheticArtworkService:
        @staticmethod
        def discover(*args: object, **kwargs: object) -> ArtworkDiscovery:
            discover_calls.append((*args, kwargs))
            return discovery

        @staticmethod
        def fetch_full_resolution(
            _discovery: ArtworkDiscovery, _candidate: ArtworkCandidate
        ) -> ArtworkImageBytes:
            fetch_calls.append(1)
            return ArtworkImageBytes(
                url=image_url,
                content_type="image/png",
                data=_ONE_PIXEL_PNG,
                width=1,
                height=1,
                final_url=image_url,
            )

    monkeypatch.setattr(
        automation_module,
        "create_artwork_discovery_service",
        lambda *_args, **_kwargs: SyntheticArtworkService(),
    )
    real_replace_artwork = artwork_mutation_module.replace_artwork_in_staged_copy
    write_barrier = Barrier(1 if scoped else 2)

    def overlapping_replace(*args: object, **kwargs: object) -> None:
        write_barrier.wait(timeout=5.0)
        real_replace_artwork(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(
        artwork_mutation_module,
        "replace_artwork_in_staged_copy",
        overlapping_replace,
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        if independent:
            with service.session_factory.begin() as session:
                candidate_row = session.get(IdentificationCandidateModel, seeded.candidate_id)
                assert candidate_row is not None
                candidate_row.provider = "independent-original-album"
                candidate_row.provider_release_id = "itunes-collection-7"
                candidate_row.release_group_id = None
        service.scan(selected_files=[sibling])
        with service.session_factory.begin() as session:
            IdentificationReviewRepository(session).replace_candidates(
                sibling,
                (
                    CandidateProposal(
                        provider="synthetic",
                        provider_recording_id="artwork-sibling-recording",
                        provider_release_id="synthetic-release",
                        title="Synthetic Album Sibling",
                        artist="MP3 Cleaner UAT",
                        album="Synthetic Verified Album",
                        release_group_id="synthetic-release-group",
                        release_date="2026-01-01",
                        original_release_date="2026-01-01",
                        edition="Synthetic test edition",
                        source_url=None,
                        confidence_score=0.93,
                        recording_confidence_score=0.93,
                        release_confidence_score=0.82,
                        rank=1,
                        query_summary="Sibling proposal shares the selected original album.",
                        retrieved_at=datetime.now(UTC),
                    ),
                ),
            )
        assert service.list_review()["count"] == 2
        assert service.list_candidates(seeded.source_path)["count"] == 1
        assert service.get_dossier(seeded.candidate_id)["candidate"]["id"] == seeded.candidate_id
        found = service.discover_artwork(seeded.source_path, seeded.candidate_id)
        if independent:
            assert discover_calls[0][0] == "itunes-collection-7"
            # A retained discovery is not permission to use a different collection after
            # the current Review candidate changes, even if its context ID is unchanged.
            with service.session_factory.begin() as session:
                session.get(
                    IdentificationCandidateModel, seeded.candidate_id
                ).provider_release_id = "itunes-collection-8"
            with pytest.raises(ValueError, match="collection"):
                service._preview_artwork_embed(
                    seeded.source_path,
                    seeded.candidate_id,
                    image_id=7,
                    provider_key=image_provider,
                    scope_paths=(seeded.source_path,),
                )
            assert not fetch_calls
            with service.session_factory.begin() as session:
                session.get(
                    IdentificationCandidateModel, seeded.candidate_id
                ).provider_release_id = "itunes-collection-7"
            for field, replacement in (("artist", "Other Artist"), ("album", "Other Album")):
                with service.session_factory.begin() as session:
                    row = session.get(IdentificationCandidateModel, seeded.candidate_id)
                    previous = getattr(row, field)
                    setattr(row, field, replacement)
                with pytest.raises(ValueError, match="collection context"):
                    service._preview_artwork_embed(
                        seeded.source_path,
                        seeded.candidate_id,
                        image_id=7,
                        provider_key=image_provider,
                        scope_paths=(seeded.source_path,),
                    )
                with service.session_factory.begin() as session:
                    setattr(
                        session.get(IdentificationCandidateModel, seeded.candidate_id),
                        field,
                        previous,
                    )
            for provider in ("coverartarchive", "deezer"):
                with pytest.raises(ValueError, match="verified Apple collection"):
                    service._preview_artwork_embed(
                        seeded.source_path,
                        seeded.candidate_id,
                        image_id=7,
                        provider_key=provider,
                        scope_paths=(seeded.source_path,),
                    )
            with pytest.raises(ValueError, match="collection context"):
                service._build_artwork_plan(
                    seeded.source_path,
                    seeded.candidate_id,
                    image_id=7,
                    provider_key=image_provider,
                    discovery=replace(discovery, collection_binding=None),
                    scope_paths=(seeded.source_path,),
                )
            assert not fetch_calls
        assert found["candidates"][0]["image"]["image_id"] == 7
        assert found["recommended_candidate"] == found["candidates"][0]
        assert "highest-resolution" in str(found["recommendation_basis"])
        preview_method = service._preview_artwork_embed if scoped else service.preview_artwork_embed
        if scoped:
            monkeypatch.setattr(
                automation_module.AlbumArtworkCohortService,
                "resolve_candidate",
                lambda *_args, **_kwargs: pytest.fail(
                    "Automatic artwork scanned the global cohort"
                ),
            )
        scope_options = {"scope_paths": (seeded.source_path,)} if scoped else {}
        preview = preview_method(
            seeded.source_path,
            seeded.candidate_id,
            image_id=7,
            provider_key=image_provider,
            **scope_options,
        )
        assert preview["cohort_count"] == (1 if scoped else 2)
        assert preview["cohort_paths"] == (
            [str(seeded.source_path)]
            if scoped
            else [str(seeded.source_path), str(sibling.resolve())]
        )
        assert preview["cohort_album"] == "Synthetic Verified Album"
        assert preview["cohort_artist"] == "MP3 Cleaner UAT"
        assert preview["cohort_shareable"] is (not scoped)
        assert ("individually reviewed" if scoped else "verified") in str(
            preview["cohort_scope_reason"]
        ).lower()
        with pytest.raises(ValueError, match="confirmation"):
            service.execute_artwork_embed(
                seeded.source_path,
                seeded.candidate_id,
                image_id=7,
                provider_key=image_provider,
                confirmation_id="stale",
            )
        if independent:
            before_confirm = seeded.source_path.read_bytes()
            with service.session_factory.begin() as session:
                session.get(
                    IdentificationCandidateModel, seeded.candidate_id
                ).album = "Changed Album"
            with pytest.raises(ValueError, match="collection context"):
                service.execute_artwork_embed(
                    seeded.source_path,
                    seeded.candidate_id,
                    image_id=7,
                    provider_key=image_provider,
                    confirmation_id=str(preview["confirmation_id"]),
                    scope=preview["scope"],
                )
            assert seeded.source_path.read_bytes() == before_confirm
            assert sibling.read_bytes() == sibling_before
            with service.session_factory.begin() as session:
                session.get(
                    IdentificationCandidateModel, seeded.candidate_id
                ).album = "Synthetic Verified Album"
            preview = preview_method(
                seeded.source_path,
                seeded.candidate_id,
                image_id=7,
                provider_key=image_provider,
                **scope_options,
            )
        # 0.7.21: the confirmation is bound to the scope the preview used.
        assert preview["scope"] == ("exact" if scoped else "cohort")
        receipt = service.execute_artwork_embed(
            seeded.source_path,
            seeded.candidate_id,
            image_id=7,
            provider_key=image_provider,
            confirmation_id=str(preview["confirmation_id"]),
            scope=preview["scope"],
        )
        assert receipt["cohort_count"] == (1 if scoped else 2)
        assert len(receipt["receipts"]) == (1 if scoped else 2)
        assert len(discover_calls) == 1
        assert len(fetch_calls) == (2 if independent else 1)
        assert inspect_mp3(seeded.source_path).metadata.artwork_count >= 1
        assert inspect_mp3(sibling).metadata.artwork_count >= 1
        if scoped:
            assert sibling.read_bytes() == sibling_before

        undone = service.undo_artwork(str(receipt["operation_id"]))
        assert undone["parent_operation_id"] == receipt["operation_id"]
        assert seeded.source_path.read_bytes() == original
    finally:
        service.close()


def test_settings_cache_profile_and_database_maintenance_share_one_facade(
    tmp_path: Path,
    packaged_acoustid: Path,
) -> None:
    packaged_acoustid.write_bytes(b"A1b2C3d4E5")
    paths = AppPaths.from_base(tmp_path / "application")
    backup_root = tmp_path / "backups"
    backup_root.mkdir()
    service = AutomationService.open(paths)
    try:
        updated = service.update_settings(
            {
                "backup_directory": str(backup_root),
                "cache_ttl_days": 30,
                "recovery_limit_mode": "file_count",
                "recovery_max_file_count": 1234,
                "recovery_min_free_percent": 8,
                "featured_artist_policy": "include_featured",
                "featured_artist_join_style": "ft.",
            }
        )
        assert updated["backup_directory"] == str(backup_root)
        assert updated["recovery_limit_mode"] == "file_count"
        assert updated["recovery_max_file_count"] == 1234
        assert updated["recovery_min_free_percent"] == 8
        assert updated["featured_artist_policy"] == "include_featured"
        assert updated["featured_artist_join_style"] == "ft."
        for field in ("acoustid_client_key", "acoustid_application_key", "acoustid_app_key"):
            with pytest.raises(ValueError, match="Secret") as blocked:
                service.update_settings({field: "A1b2C3d4E5"})
            assert "A1b2C3d4E5" not in str(blocked.value)
        with pytest.raises(ValueError, match="Unknown"):
            service.update_settings({"not_a_setting": True})

        profile_path = tmp_path / "profile.json"
        exported = service.export_settings_profile(profile_path)
        assert exported["target"] == str(profile_path.absolute())
        assert "A1b2C3d4E5" not in repr((updated, exported)) + profile_path.read_text(
            encoding="utf-8"
        )
        profile_preview = service.preview_settings_import(profile_path)
        with pytest.raises(ValueError, match="Look at it again"):
            service.apply_settings_import(profile_path, confirmation_id="stale")
        imported = service.apply_settings_import(
            profile_path, confirmation_id=str(profile_preview["confirmation_id"])
        )
        assert imported["backup_directory"] == str(backup_root)

        cache = service.cache_status()
        assert cache["database_cache_bytes"] == 0
        assert cache["cache_file_bytes"] == 0
        cache_preview = service.preview_cache_prune(30)
        with pytest.raises(ValueError, match="confirmation"):
            service.prune_cache(30, confirmation_id="stale")
        pruned = service.prune_cache(30, confirmation_id=str(cache_preview["confirmation_id"]))
        assert pruned["file_count"] == 0

        backup_preview = service.preview_backup_prune(30)
        with pytest.raises(ValueError, match="confirmation"):
            service.prune_backups(30, confirmation_id="stale")
        backup_prune = service.prune_backups(
            30, confirmation_id=str(backup_preview["confirmation_id"])
        )
        assert backup_prune["operation_count"] == 0
        backup_status = service.backup_status()
        assert backup_status["configured"] is True
        assert backup_status["assessment"]["current_file_count"] == 0
        clear_preview = service.preview_backup_clear("permanent")
        with pytest.raises(ValueError, match="confirmation"):
            service.clear_backups("permanent", confirmation_id="stale")
        cleared = service.clear_backups(
            "permanent", confirmation_id=str(clear_preview["confirmation_id"])
        )
        assert cleared["file_count"] == 0
        assert len(str(cleared["operation_id"])) == 32
        backup_activity = WorkflowActivityEventStore(service.session_factory).list_recent(limit=2)
        assert [event.event_type for event in backup_activity] == ["COMPLETED", "STARTED"]
        assert all(event.operation_kind == "backup_clear" for event in backup_activity)

        database_backup = tmp_path / "database-backup.sqlite3"
        receipt = service.backup_database(database_backup)
        assert receipt["size_bytes"] > 0
        restore_preview = service.preview_database_restore(database_backup)
        with pytest.raises(ValueError, match="confirmation"):
            service.schedule_database_restore(database_backup, confirmation_id="stale")
        pending = service.schedule_database_restore(
            database_backup, confirmation_id=str(restore_preview["confirmation_id"])
        )
        assert pending["staged_path"]
        with pytest.raises(ValueError, match="regular backup"):
            service.preview_database_restore(tmp_path / "missing.sqlite3")
    finally:
        service.close()


def test_automation_settings_change_revokes_desktop_plex_verification(
    tmp_path: Path,
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "application"))
    try:
        settings = service._settings().model_copy(
            update={
                "plex_enabled": True,
                "plex_credential_ref": "keyring:beatneat/plex",
                "plex_library_key": "1",
                "plex_windows_root": str(tmp_path / "Music"),
                "plex_server_root": "/music",
            }
        )
        with service.session_factory.begin() as session:
            UserSettingsRepository(session).save(settings)
            PlexVerificationRepository(session).save_digest(
                plex_configuration_digest(plex_configuration_signature(settings))
            )

        service.update_settings({"plex_library_key": "2"})

        with service.session_factory() as session:
            assert PlexVerificationRepository(session).load_digest() is None
    finally:
        service.close()


def test_auto_deduplicate_preview_and_execute_use_recoverable_service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "application"))
    sources = (tmp_path / "A" / "copy.mp3", tmp_path / "B" / "copy.mp3")
    recovery = tmp_path / "recovery"
    recovery.mkdir()
    try:
        service.update_settings({"backup_directory": str(recovery)})
        monkeypatch.setattr(
            "beatneat.application.duplicate_recycle.is_network_path", lambda _path: True
        )
        monkeypatch.setattr("beatneat.automation.service.is_network_path", lambda _path: True)
        with service.session_factory.begin() as session:
            inventory = InventoryRepository(session)
            work = IdentificationWorkRepository(session)
            for source in sources:
                source.parent.mkdir()
                source.write_bytes(b"same audio")
                identity = source.stat()
                record = inventory.upsert_discovered_file(
                    path=source,
                    size_bytes=identity.st_size,
                    modified_time_ns=identity.st_mtime_ns,
                    status="ok",
                )
                work.attach_fingerprint(
                    inventory_record_id=record.id,
                    fingerprint_payload="same-fingerprint",
                    duration_seconds=180.0,
                    generated_at=datetime.now(UTC),
                    algorithm_version="2",
                )
        groups = service.list_duplicates()
        assert groups["count"] == 1
        assert "identified_title" in groups["items"][0]["members"][0]
        assert "identification_confidence_score" in groups["items"][0]["members"][0]
        digest = groups["items"][0]["fingerprint_digest"]
        assert service.verify_duplicates(digest)["hashed_members"] == 2

        first_plan = service.preview_auto_deduplicate()
        first_keeper = first_plan["plan"]["groups"][0]["keep_path"]
        preferred = next(source for source in sources if str(source) != first_keeper)
        service.update_settings(
            {"duplicate_copies_location_priority": [str(preferred.parent), "*"]}
        )
        preview = service.preview_auto_deduplicate()
        assert preview["plan"]["groups"][0]["keep_path"] == str(preferred)
        assert preview["confirmation_id"] == service.preview_auto_deduplicate()["confirmation_id"]
        assert preview["plan"]["removal_count"] == 1
        with pytest.raises(ValueError, match="confirmation"):
            service.execute_auto_deduplicate(confirmation_id="stale")

        result = service.execute_auto_deduplicate(confirmation_id=str(preview["confirmation_id"]))
        assert result["completed"] is True
        assert result["removal_count"] == 1
        assert sum(path.exists() for path in sources) == 1
        assert service.list_duplicates()["count"] == 0

        operation_id = result["operations"][0]["operation_id"]
        restored = service.restore_duplicate(str(operation_id))
        assert restored["receipt"]["destination"] == "managed_recovery"
        assert all(path.exists() for path in sources)
        assert service.list_duplicates()["count"] == 1
    finally:
        service.close()


def test_automation_selection_and_generic_dispatch_validation(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "application"))
    try:
        with pytest.raises(ValueError, match="Choose at least one file"):
            service.fingerprint([])
        with pytest.raises(ValueError, match="distinct"):
            service.fingerprint([tmp_path / "same.mp3", tmp_path / "same.mp3"])
        with pytest.raises(ValueError, match="Unknown inventory"):
            service.integrity_audit([tmp_path / "missing.mp3"])
        with pytest.raises(ValueError, match="not available"):
            service.invoke("not.real", {})
        with pytest.raises(ValueError, match="list of non-empty"):
            service.invoke("library.fingerprint", {"paths": "wrong"})
        with pytest.raises(ValueError, match="non-empty"):
            service.invoke("library.inventory.get", {"path": ""})
        with pytest.raises(ValueError, match="History limit"):
            service.history(limit=0)
        with pytest.raises(ValueError, match="pagination"):
            service.list_review(limit=0)
        with pytest.raises(ValueError, match="Unknown inventory path"):
            service.list_candidates(tmp_path / "missing.mp3")
        with pytest.raises(ValueError, match="Unknown Review candidate"):
            service.get_dossier("missing-candidate")
        with pytest.raises(ValueError, match="between 1 and 100"):
            service.preview_auto_deduplicate(limit=0)
        with pytest.raises(ValueError, match="No current duplicate groups"):
            service.preview_auto_deduplicate()
        with pytest.raises(ValueError, match="Unknown completed"):
            service.restore_duplicate("missing-operation")
        with pytest.raises(ValueError, match="Unknown scan job"):
            service.resume_job("missing-job")
        with pytest.raises(ValueError, match="export_format"):
            service.invoke(
                "library.export",
                {"target": "out.json", "export_format": "xml"},
            )
        with pytest.raises(ValueError, match="path_privacy"):
            service.invoke(
                "library.export",
                {
                    "target": "out.json",
                    "export_format": "json",
                    "path_privacy": "secret",
                },
            )
        with pytest.raises(ValueError, match="JSON object"):
            service.invoke("settings.update", {"changes": []})
        with pytest.raises(ValueError, match="JSON array"):
            service.invoke("review.apply.bulk_preview", {"selections": {}})
        with pytest.raises(ValueError, match="Each selection"):
            service.invoke("review.apply.bulk_preview", {"selections": ["wrong"]})
        with pytest.raises(ValueError, match="backup directory"):
            service.invoke(
                "review.apply.bulk_preview",
                {
                    "selections": [
                        {"path": "track.mp3", "candidate_id": "candidate"},
                    ]
                },
            )
        with pytest.raises(ValueError, match="Optional confirmation"):
            service.invoke(
                "review.apply.execute",
                {
                    "path": "track.mp3",
                    "candidate_id": "candidate",
                    "confirmation_id": "confirmation",
                    "source_removal_confirmation_id": "",
                },
            )
    finally:
        service.close()
