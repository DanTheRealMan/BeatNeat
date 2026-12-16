"""v0.7.16: a completed Deep Research of the current source is not repeated; VA originals stand."""

from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import beatneat.application.library_processing as processing
from beatneat.application.deep_research_service import (
    DEEP_RESEARCH_RESOLVER_VERSION,
    deep_research_scoring_policy_version,
)
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.release_policy import (
    CORROBORATING_CATALOG_POLICY_MARKER,
    ORIGINAL_ALBUM_VERIFICATION_MARKER,
    PERFORMER_PRIORITY_POLICY_MARKER,
    PRECISION_GUARDS_POLICY_MARKER,
    VA_ORIGINAL_MARKER,
    proposal_requires_original_album_recheck,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.pipeline import IdentificationState, ReviewState

_POLICY = deep_research_scoring_policy_version("earliest_album", "primary_only", "feat.")
_NOW = datetime(2026, 9, 27, tzinfo=UTC)


def test_policy_version_matches_the_stamp_research_writes() -> None:
    assert _POLICY == "deep-v12-earliest_album-primary_only-feat"
    assert deep_research_scoring_policy_version("prefer_user_edition", "primary_only", "feat.") == (
        _POLICY
    )


def test_a_deliberate_va_original_needs_no_album_recheck() -> None:
    album = "The Bodyguard: Original Soundtrack Album"
    stamped = f"{ORIGINAL_ALBUM_VERIFICATION_MARKER}; {VA_ORIGINAL_MARKER}"

    assert not proposal_requires_original_album_recheck(
        album, stamped, provider="musicbrainz-deep-research"
    )
    assert proposal_requires_original_album_recheck(
        album, ORIGINAL_ALBUM_VERIFICATION_MARKER, provider="musicbrainz-deep-research"
    )
    assert proposal_requires_original_album_recheck(
        album, VA_ORIGINAL_MARKER, provider="musicbrainz-deep-research"
    )


def _service(
    monkeypatch: pytest.MonkeyPatch, *, settled: bool, policy: str | None
) -> LibraryProcessingService:
    candidate = SimpleNamespace(
        status="proposed",
        provider="musicbrainz-deep-research",
        title="Walk This Way",
        artist="Aerosmith",
        album="Toys in the Attic",
        confidence_score=0.88,
        recording_confidence_score=0.88,
        query_summary="; ".join(
            (
                ORIGINAL_ALBUM_VERIFICATION_MARKER,
                PRECISION_GUARDS_POLICY_MARKER,
                PERFORMER_PRIORITY_POLICY_MARKER,
                CORROBORATING_CATALOG_POLICY_MARKER,
            )
        ),
    )

    class Review:
        def __init__(self, _session: object) -> None:
            pass

        def list_current_candidates(self, _path: Path, *, limit: int) -> tuple[object, ...]:
            return (candidate,)

        def get_latest_decision(self, _path: Path) -> object:
            return None

    class Work:
        def __init__(self, _session: object) -> None:
            pass

        def current_run_discogs_answers(self, _record_id: int) -> tuple[object, ...]:
            # 0.7.79: the run's stored Discogs catalog answers (none here).
            return ()

        def current_run_is_settled_research(self, _record_id: int, **_versions: str) -> bool:
            return settled

    monkeypatch.setattr(processing, "IdentificationReviewRepository", Review)
    monkeypatch.setattr(processing, "IdentificationWorkRepository", Work)
    monkeypatch.setattr(processing, "_candidate_has_unreviewed_metadata_changes", lambda *_: False)
    service = LibraryProcessingService(
        session_factory=lambda: nullcontext(object()),  # type: ignore[arg-type]
        fingerprint=object(),  # type: ignore[arg-type]
        identification_factory=lambda: None,  # type: ignore[arg-type,return-value]
        deep_research_factory=lambda: None,  # type: ignore[arg-type,return-value]
        deep_research_policy_version=policy,
    )
    monkeypatch.setattr(service, "_provider_retry_is_due", lambda _record: True)
    return service


def _record(tmp_path: Path, state: IdentificationState, count: int = 1) -> Any:
    return SimpleNamespace(
        id=1,
        path=tmp_path / "Aerosmith - Walk This Way.mp3",
        candidate_count=count,
        identification_state=state,
        review_state=ReviewState.REQUIRED,
        confidence_score=0.88,
        album="Aerosmith's Greatest Hits",
        album_artist="Aerosmith",
        artist="Aerosmith",
        title="Walk This Way",
    )


@pytest.mark.parametrize("state", [IdentificationState.AMBIGUOUS, IdentificationState.UNRESOLVED])
def test_a_settled_research_result_is_not_researched_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: IdentificationState
) -> None:
    service = _service(monkeypatch, settled=True, policy=_POLICY)
    assert service._needs_deep_research(_record(tmp_path, state)) is False
    assert service._needs_deep_research(_record(tmp_path, state, count=0)) is False


@pytest.mark.parametrize(("settled", "policy"), [(False, _POLICY), (True, None)])
def test_unsettled_or_unknown_research_is_repeated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, settled: bool, policy: str | None
) -> None:
    service = _service(monkeypatch, settled=settled, policy=policy)
    assert service._needs_deep_research(_record(tmp_path, IdentificationState.AMBIGUOUS)) is True


def test_settled_research_needs_the_current_snapshot_and_policy(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=tmp_path / "song.mp3", size_bytes=10, modified_time_ns=20, status="ok"
        )
        work = IdentificationWorkRepository(session)
        work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=10,
            generated_at=_NOW,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version=DEEP_RESEARCH_RESOLVER_VERSION,
            scoring_policy_version=_POLICY,
            now=_NOW,
        )
        work.mark_identification_running(run.id, now=_NOW)

        def settled(policy: str = _POLICY) -> bool:
            return work.current_run_is_settled_research(
                inventory.id,
                resolver_version=DEEP_RESEARCH_RESOLVER_VERSION,
                scoring_policy_version=policy,
            )

        assert not settled()  # still running
        work.finish_identification_run(
            run.id,
            status="completed",
            final_disposition="review_required",
            summary="Deep Research created 2 candidates for review.",
            now=_NOW,
        )
        assert settled()
        assert not settled("deep-v12-earliest_release-primary_only-feat")
        InventoryRepository(session).upsert_discovered_file(
            path=tmp_path / "song.mp3", size_bytes=11, modified_time_ns=21, status="ok"
        )
        assert not settled()  # the file changed after the research
