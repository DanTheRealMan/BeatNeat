"""Check matched tracks against MusicBrainz (0.8.61).

A track matched to MusicBrainz is compared with MusicBrainz's current data; each difference
goes to Review as a normal proposal and nothing is written to a file. The fixtures are the
synthetic UAT sandbox: its one track is approved and marked applied (as an Apply would leave
it, without writing the file), and a fake MusicBrainz answers with today's data. No test
reaches the network.
"""

from __future__ import annotations

import shutil
import socket
import uuid
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, text

from beatneat.application.musicbrainz_recheck import RECHECK_EVIDENCE_KIND, RECHECK_PROVIDER
from beatneat.application.provider_runtime import (
    FreshProviderCache,
    TransactionalProviderCache,
    create_musicbrainz_recheck_gateway,
)
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.automation import musicbrainz_recheck_runs
from beatneat.automation.musicbrainz_recheck_runs import (
    RECHECK_START,
    MusicBrainzRecheckRuns,
    RecheckScope,
    destination,
)
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.inventory_scope import MISSING_FROM_SCAN_REASON, UNREACHABLE_AT_SCAN_REASON
from beatneat.db.models import (
    CandidateEvidenceModel,
    FingerprintModel,
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
    ProviderCacheEntryModel,
)
from beatneat.db.operation_run_repository import OperationRunRepository
from beatneat.db.repositories import normalize_path
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal
from beatneat.domain.musicbrainz_recheck import RECHECK_MARKER
from beatneat.providers.http import (
    HttpRequest,
    HttpResponse,
    JsonHttpClient,
    ProviderHttpError,
    RateLimiter,
)
from beatneat.providers.musicbrainz import (
    MusicBrainzGateway,
    MusicBrainzRecording,
    MusicBrainzRelease,
)

# The UAT seed's MusicBrainz identities and values (application/uat_seed.py).
_RECORDING_ID = "12345678-1234-4234-9234-123456789abc"
_RELEASE_ID = "87654321-4321-4321-8321-cba987654321"
_GROUP_ID = "bbbbbbbb-cccc-4ddd-8eee-ffffffffffff"
_TITLE = "Synthetic Verified Title"
_ARTIST = "MP3 Cleaner UAT"
_ALBUM = "Synthetic Verified Album"
_DATE = "2026-01-01"


def _recording(
    *,
    title: str = _TITLE,
    artist: str = _ARTIST,
    album: str = _ALBUM,
    date: str = _DATE,
    recording_id: str = _RECORDING_ID,
) -> MusicBrainzRecording:
    return MusicBrainzRecording(
        recording_id=recording_id,
        title=title,
        artist_credit=artist,
        duration_ms=3000,
        releases=(
            MusicBrainzRelease(
                release_id=_RELEASE_ID,
                title=album,
                date=date,
                country="US",
                status="Official",
                release_group_id=_GROUP_ID,
                release_group_title=album,
                release_group_first_release_date=date,
                secondary_types=(),
                primary_type="Album",
            ),
        ),
        retrieved_at=datetime(2026, 11, 1, tzinfo=UTC),
        from_cache=False,
    )


class FakeMusicBrainz:
    """Today's MusicBrainz: one answer for every recording, or an error."""

    def __init__(self, answer: MusicBrainzRecording | Exception) -> None:
        self.answer = answer
        self.requests: list[str] = []
        self.before_request: Callable[[], None] | None = None

    def recording(
        self, recording_id: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> MusicBrainzRecording:
        if self.before_request is not None:
            self.before_request()
        self.requests.append(recording_id)
        if isinstance(self.answer, Exception):
            raise self.answer
        return replace(self.answer, recording_id=recording_id)


@dataclass
class _Controls:
    run_id: str
    arguments: dict[str, object]
    resumed_from: str | None = None
    stop_after: int | None = None
    done: int = 0
    positions: list[tuple[int, int]] = field(default_factory=list)

    def should_stop(self) -> bool:
        return self.stop_after is not None and self.done >= self.stop_after

    def position_progress(self, done: int, total: int, current: str = "") -> None:
        self.done = done
        self.positions.append((done, total))


def _record_run(service: AutomationService, controls: _Controls) -> None:
    with service.session_factory.begin() as session:
        OperationRunRepository(session.connection()).insert(
            run_id=controls.run_id,
            operation=RECHECK_START,
            lane=None,
            status="running",
            transport="test",
            arguments=controls.arguments,
            items=[],
            owner=f"{socket.gethostname()}:0:fixture",
            owner_process_id=None,
            progress={"resumed_from": controls.resumed_from},
        )


def _apply_match(service: AutomationService, path: Path, candidate_id: str) -> datetime:
    """Approve the candidate and mark it applied, with the file's record carrying its values
    (as an Apply leaves them; the file itself is not written). Returns the approval time."""

    service.approve(path, candidate_id)
    with service.session_factory.begin() as session:
        repository = IdentificationReviewRepository(session)
        decision = repository.get_latest_decision(path)
        assert decision is not None
        repository.mark_decision_applied(path, decision_id=decision.id)
        candidate = session.get(IdentificationCandidateModel, candidate_id)
        assert candidate is not None
        record = session.get(InventoryRecordModel, candidate.inventory_record_id)
        assert record is not None
        record.title = candidate.title
        record.artist = candidate.artist
        record.album = candidate.album
        record.date = candidate.original_release_date or candidate.release_date
        record.review_state = "not_ready"
        decided = decision.decided_at
    return decided if decided.tzinfo else decided.replace(tzinfo=UTC)


def _match_copy(
    service: AutomationService,
    seeded: UatSeedResult,
    name: str,
    *,
    recording_id: str = _RECORDING_ID,
    title: str = _TITLE,
    provider: str = "musicbrainz-deep-research",
) -> tuple[Path, datetime]:
    """Another matched track: a copy of the seed file with a proposal of ``recording_id`` and
    ``title`` (its run stores no recording data: with the seed's recording, the check compares
    with the seed's research of it; with another recording, it has no MusicBrainz data)."""

    path = seeded.source_path.with_name(name)
    shutil.copyfile(seeded.source_path, path)
    service.scan(roots=[path.parent])
    with service.session_factory.begin() as session:
        stored = IdentificationReviewRepository(session).replace_candidates(
            path,
            (
                CandidateProposal(
                    provider=provider,
                    provider_recording_id=recording_id,
                    provider_release_id=_RELEASE_ID,
                    title=title,
                    artist=_ARTIST,
                    album=_ALBUM,
                    release_group_id=_GROUP_ID,
                    release_date=_DATE,
                    original_release_date=_DATE,
                    edition=None,
                    source_url=None,
                    confidence_score=0.97,
                    rank=1,
                    query_summary="Deep Research used canonical recording data.",
                    retrieved_at=datetime(2026, 1, 1, tzinfo=UTC),
                    recording_confidence_score=0.97,
                    release_confidence_score=0.9,
                ),
            ),
        )
        candidate_id = stored[0].id
    return path, _apply_match(service, path, candidate_id)


@pytest.fixture
def matched(tmp_path: Path) -> Iterator[tuple[UatSeedResult, AutomationService, datetime]]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-musicbrainz-recheck")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"online_lookup_enabled": True, "musicbrainz_enabled": True})
        decided = _apply_match(service, seeded.source_path, seeded.candidate_id)
        yield seeded, service, decided


def _run(
    service: AutomationService,
    source: Any,
    now: datetime,
    *,
    run_id: str = "a" * 32,
    stop_after: int | None = None,
    scope: RecheckScope | None = None,
) -> tuple[dict[str, Any], _Controls]:
    runs = MusicBrainzRecheckRuns(
        service, gateway_factory=lambda _settings: source, now=lambda: now
    )
    chosen = scope or RecheckScope(library=True)
    controls = _Controls(run_id, runs.arguments_for_start(chosen), stop_after=stop_after)
    _record_run(service, controls)
    return runs.start(chosen, controls), controls


def _candidates(service: AutomationService) -> list[IdentificationCandidateModel]:
    with service.session_factory() as session:
        rows = list(session.scalars(select(IdentificationCandidateModel)).all())
        for row in rows:
            session.expunge(row)
        return rows


def test_changed_title_artist_and_date_become_exactly_those_proposals(matched) -> None:
    seeded, service, decided = matched
    before = seeded.source_path.read_bytes()
    fake = FakeMusicBrainz(
        _recording(title="Synthetic Corrected Title", artist="MP3 Cleaner Ensemble", date="2025")
    )
    result, _controls = _run(service, fake, decided + timedelta(days=100))

    assert result["proposed_count"] == 1 and result["checked_count"] == 1
    assert fake.requests == [_RECORDING_ID]
    proposals = [row for row in _candidates(service) if row.status == "proposed"]
    assert len(proposals) == 1
    proposal = proposals[0]
    with service.session_factory() as session:
        record = session.scalar(select(InventoryRecordModel))
        assert record is not None
        kinds = session.scalars(
            select(CandidateEvidenceModel.summary).where(
                CandidateEvidenceModel.candidate_id == proposal.id,
                CandidateEvidenceModel.kind == RECHECK_EVIDENCE_KIND,
            )
        ).all()
        queue = IdentificationReviewRepository(session).list_queue(limit=5, offset=0)
        changed = {
            name: (getattr(record, name), value)
            for name, value in (
                ("title", proposal.title),
                ("artist", proposal.artist),
                ("album", proposal.album),
                ("date", proposal.original_release_date),
                ("album_artist", proposal.album_artist),
            )
            if getattr(record, name) != value
        }
        assert record.review_state == "required"
        assert record.current_identification_run_id == proposal.identification_run_id
    # Exactly the three differences, at the file's own date precision (a full date, here).
    assert changed == {
        "title": (_TITLE, "Synthetic Corrected Title"),
        "artist": (_ARTIST, "MP3 Cleaner Ensemble"),
        "date": (_DATE, "2025"),
    }
    assert proposal.provider_recording_id == _RECORDING_ID
    assert proposal.provider_release_id == _RELEASE_ID
    assert proposal.genre is None and proposal.composer is None
    assert proposal.query_summary.endswith(f"{RECHECK_MARKER}.")
    assert len(kinds) == 3 and any("Synthetic Corrected Title" in text for text in kinds)
    assert [item.top_candidate_id for item in queue] == [proposal.id]
    # Nothing was written to the file; the match's check is remembered.
    assert seeded.source_path.read_bytes() == before
    assert result["media_changed"] is False
    status = MusicBrainzRecheckRuns(service).status("a" * 32, proposed_only=True)
    assert status["counts"]["proposed_count"] == 1
    (item,) = status["items"]
    assert {change["field"] for change in item["changes"]} == {"title", "artist", "date"}
    assert item["compared_with"] == "match_run"
    # 0.9.9: what the proposals change, by field, with one example each.
    assert {field["field"]: field["tracks"] for field in status["changed_fields"]} == {
        "title": 1,
        "artist": 1,
        "date": 1,
    }
    title = next(field for field in status["changed_fields"] if field["field"] == "title")
    assert title["example"] == {
        "path": str(seeded.source_path),
        "current": _TITLE,
        "proposed": "Synthetic Corrected Title",
    }
    assert status["replaced_recordings"] == {"count": 0, "paths": []}
    assert status["waiting_count"] == 1
    # A client that follows a running check asks for neither the Library's counts nor these.
    follow = MusicBrainzRecheckRuns(service).status("a" * 32, include_library=False)
    assert follow["changed_fields"] is None and follow["replaced_recordings"] is None
    assert follow["waiting_count"] is None
    # A decided proposal no longer waits; the check still says it proposed one.
    _reject_proposal(service)
    decided_status = MusicBrainzRecheckRuns(service).status("a" * 32)
    assert decided_status["waiting_count"] == 0
    assert decided_status["counts"]["proposed_count"] == 1


def test_an_unchanged_track_proposes_nothing_and_its_check_is_remembered(matched) -> None:
    _seeded, service, decided = matched
    before = {row.id: row.status for row in _candidates(service)}
    fake = FakeMusicBrainz(_recording())
    result, _controls = _run(service, fake, decided + timedelta(days=100))

    assert result["checked_count"] == 1
    assert result["unchanged_count"] == 1 and result["proposed_count"] == 0
    assert {row.id: row.status for row in _candidates(service)} == before
    with service.session_factory() as session:
        record = session.scalar(select(InventoryRecordModel))
        stamp = session.scalar(
            select(ProviderCacheEntryModel.retrieved_at).where(
                ProviderCacheEntryModel.provider == RECHECK_PROVIDER
            )
        )
    assert record is not None and record.review_state == "not_ready"
    assert stamp is not None
    # The next check counts the age from this check: 50 days later the match is not due.
    later, _ = _run(service, fake, decided + timedelta(days=150), run_id="b" * 32)
    assert later["due_count"] == 0 and later["not_due_count"] == 1
    assert fake.requests == [_RECORDING_ID]


def test_a_match_younger_than_the_setting_is_skipped(matched) -> None:
    _seeded, service, decided = matched
    fake = FakeMusicBrainz(_recording(title="Synthetic Corrected Title"))
    result, controls = _run(service, fake, decided + timedelta(days=10))

    assert result["matched_count"] == 1
    assert result["due_count"] == 0 and result["not_due_count"] == 1
    assert result["proposed_count"] == 0 and fake.requests == []
    assert controls.positions[-1] == (0, 0)
    # "Every match" checks it whatever its age.
    service.update_settings({"musicbrainz_recheck_age": "every_match"})
    every, _ = _run(service, fake, decided + timedelta(days=10), run_id="c" * 32)
    assert every["due_count"] == 1 and every["proposed_count"] == 1
    assert every["match_age"] == "every_match"


def test_the_matched_tracks_a_check_can_t_reach_are_counted_apart(matched) -> None:  # type: ignore[no-untyped-def]
    """0.9.9: a matched track whose drive is away was missing from the total without a word."""

    seeded, service, decided = matched
    away, _decided = _match_copy(service, seeded, "away.mp3")
    deleted, _decided = _match_copy(service, seeded, "deleted.mp3")
    removed, _decided = _match_copy(service, seeded, "removed.mp3")

    def counts(age: str = "every_match") -> tuple[int, ...]:
        service.update_settings({"musicbrainz_recheck_age": age})
        runs = MusicBrainzRecheckRuns(service, now=lambda: decided + timedelta(days=1))
        library = runs.status()["library"]
        names = ("matched_count", "due_count", "unavailable_count", "unavailable_due_count")
        return tuple(library[name] for name in (*names, "gone_count"))

    assert counts() == (4, 4, 0, 0, 0)
    with service.session_factory.begin() as session:
        for path, reason in (
            (away, UNREACHABLE_AT_SCAN_REASON),
            (deleted, MISSING_FROM_SCAN_REASON),
            # A file BeatNeat removed itself is no track of the Library any more.
            (removed, "Moved to the Recycle Bin from reviewed duplicate evidence."),
        ):
            record = session.scalar(
                select(InventoryRecordModel).where(
                    InventoryRecordModel.normalized_path == normalize_path(path)
                )
            )
            assert record is not None
            record.status, record.error_message = "unavailable", reason
    assert counts() == (1, 1, 1, 1, 1)
    # Younger than the chosen age: matched, but not due.
    assert counts("90_days") == (1, 0, 1, 0, 1)

    # The Library folder itself is not available: nobody knows what is still in it.
    with service.session_factory.begin() as session:
        session.execute(text("UPDATE scan_roots SET available = 0"))
    assert counts() == (0, 0, 3, 3, 0)


def test_existing_proposal_can_be_opened_without_claiming_it_is_new(matched) -> None:
    _, service, decided = matched
    source = FakeMusicBrainz(_recording(title="Synthetic Corrected Title"))
    now = decided + timedelta(days=100)
    first, _ = _run(service, source, now)
    assert first["proposed_count"] == 1
    run_id = "b" * 32
    second, _ = _run(service, source, now + timedelta(days=100), run_id=run_id)
    assert second["proposed_count"] == 0
    runs = MusicBrainzRecheckRuns(service)
    result = runs.status(run_id, proposed_only=True)
    assert result["waiting_count"] == 1
    assert result["earlier_waiting_count"] == 1
    assert result["items"][0]["outcome"] == "in_review"
    assert result["items"][0]["waiting"]
    with service.session_factory() as session:
        item = IdentificationReviewRepository(session).list_queue(limit=5, offset=0)[0]
    assert result["items"][0]["path"] == item.path
    assert result["items"][0]["candidate_id"] == item.top_candidate_id
    service.reject(Path(item.path), item.top_candidate_id, reason="synthetic")
    assert runs.status(run_id, proposed_only=True)["waiting_count"] == 0


def test_a_previous_match_below_the_review_floor_is_not_an_openable_proposal(matched) -> None:
    _, service, decided = matched
    source = FakeMusicBrainz(_recording(title="Synthetic Corrected Title"))
    now = decided + timedelta(days=100)
    _run(service, source, now)
    with service.session_factory.begin() as session:
        candidate = session.scalar(
            select(IdentificationCandidateModel).where(
                IdentificationCandidateModel.status == "proposed"
            )
        )
        assert candidate is not None
        candidate.release_confidence_score = 0.01
    with service.session_factory() as session:
        assert not IdentificationReviewRepository(session).list_queue(limit=5, offset=0)
    run_id = "b" * 32
    _run(service, source, now + timedelta(days=100), run_id=run_id)
    result = MusicBrainzRecheckRuns(service).status(run_id, proposed_only=True)
    assert result["waiting_count"] == 0
    assert not result["items"]


def test_a_track_waiting_in_review_or_a_field_changed_since_is_never_proposed_over(
    matched,
) -> None:
    _seeded, service, decided = matched
    with service.session_factory.begin() as session:
        record = session.scalar(select(InventoryRecordModel))
        assert record is not None
        record.title = "A title the owner typed"
    fake = FakeMusicBrainz(_recording(title="Synthetic Corrected Title"))
    result, _ = _run(service, fake, decided + timedelta(days=100))
    # MusicBrainz changed only the title, and the file no longer carries MusicBrainz's title.
    assert result["unchanged_count"] == 1 and result["proposed_count"] == 0


def test_musicbrainz_not_answering_pauses_the_run_and_continue_goes_on(matched) -> None:
    _seeded, service, decided = matched
    fake = FakeMusicBrainz(
        ProviderHttpError("MusicBrainz is not answering.", status=503, retryable=True)
    )
    result, controls = _run(service, fake, decided + timedelta(days=100))
    assert result["paused"] is True
    assert result["stop_reason"] == musicbrainz_recheck_runs.MUSICBRAINZ_UNAVAILABLE
    assert result["checked_count"] == 0 and result["remaining_count"] == 1

    fake.answer = _recording(title="Synthetic Corrected Title")
    runs = MusicBrainzRecheckRuns(
        service, gateway_factory=lambda _settings: fake, now=lambda: decided + timedelta(days=100)
    )
    resumed = runs.start(RecheckScope(library=True), replace(controls, positions=[]))
    assert resumed["checked_count"] == 1 and resumed["proposed_count"] == 1


def test_pause_and_continue_resume_at_the_next_chunk(
    matched, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service, _decided = matched
    monkeypatch.setattr(musicbrainz_recheck_runs, "CHUNK_TRACKS", 2)
    times = [_match_copy(service, seeded, f"Copy {number}.mp3")[1] for number in range(3)]
    now = max(times) + timedelta(days=100)
    fake = FakeMusicBrainz(_recording(title="Synthetic Corrected Title"))
    # Pause after the first chunk of two tracks.
    first, controls = _run(service, fake, now, stop_after=2)
    assert first["stopped"] is True
    assert first["due_count"] == 4 and first["checked_count"] == 2
    assert len(fake.requests) == 2
    runs = MusicBrainzRecheckRuns(service, gateway_factory=lambda _settings: fake, now=lambda: now)
    resumed = runs.start(RecheckScope(library=True), replace(controls, stop_after=None))
    assert resumed["stopped"] is False
    assert resumed["checked_count"] == 4 and resumed["proposed_count"] == 4
    # Continue checked only the two tracks left: none twice.
    assert len(fake.requests) == 4
    page = runs.status("a" * 32, limit=10)
    assert [item["outcome"] for item in page["items"]] == ["proposed"] * 4
    assert len({item["track_id"] for item in page["items"]}) == 4


def test_a_track_deleted_during_a_check_is_not_left_open_for_good(
    matched, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.9: it is not due any more, so no later check could take "1 not checked" away."""

    seeded, service, _decided = matched
    monkeypatch.setattr(musicbrainz_recheck_runs, "CHUNK_TRACKS", 1)
    names = ("z away", "z deleted", "a here")  # the check goes through them by name
    copies = [_match_copy(service, seeded, f"{name}.mp3") for name in names]
    now = max(decided for _path, decided in copies) + timedelta(days=100)
    fake = FakeMusicBrainz(_recording())
    first, controls = _run(service, fake, now, stop_after=1)
    assert first["checked_count"] == 1 and first["remaining_count"] == 3
    runs = MusicBrainzRecheckRuns(service, gateway_factory=lambda _settings: fake, now=lambda: now)
    assert runs.status()["gone_since"] == {}

    reasons = (UNREACHABLE_AT_SCAN_REASON, MISSING_FROM_SCAN_REASON)
    with service.session_factory.begin() as session:
        for (path, _), reason in zip(copies, reasons, strict=False):
            record = session.scalar(
                select(InventoryRecordModel).where(
                    InventoryRecordModel.normalized_path == normalize_path(path)
                )
            )
            assert record is not None
            record.status, record.error_message = "unavailable", reason
    # The check had not reached them yet.
    assert runs.status()["gone_since"] == {"remaining": 1}
    resumed = runs.start(RecheckScope(library=True), replace(controls, stop_after=None))
    assert resumed["outcomes"] == {"unavailable": 2, "unchanged": 2}
    status = runs.status()
    assert status["gone_since"] == {"unavailable": 1}
    assert status["library"]["unavailable_due_count"] == status["library"]["gone_count"] == 1
    # A client that follows a running check does not ask for it.
    assert runs.status(include_library=False)["gone_since"] is None


def test_the_run_pauses_and_continues_through_the_operation_runs(
    matched, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service, _decided = matched
    monkeypatch.setattr(musicbrainz_recheck_runs, "CHUNK_TRACKS", 1)
    _match_copy(service, seeded, "Copy run.mp3")
    service.update_settings({"musicbrainz_recheck_age": "every_match"})
    fake = FakeMusicBrainz(_recording(title="Synthetic Corrected Title"))
    run_holder: dict[str, str] = {}

    def pause_once() -> None:
        if not fake.requests and "paused" not in run_holder:
            run_holder["paused"] = "yes"
            service.pause_operation_run(run_holder["run_id"])

    fake.before_request = pause_once
    monkeypatch.setattr(
        musicbrainz_recheck_runs,
        "create_musicbrainz_recheck_gateway",
        lambda _sessions, _settings: fake,
    )
    service.operation_runs.background = True
    started = service.invoke(RECHECK_START, {"scope": {"library": True}})
    run_holder["run_id"] = started["run_id"]
    paused = service.get_operation_run(started["run_id"], wait_seconds=20)
    for _ in range(20):
        if paused["status"] not in {"queued", "running"}:
            break
        paused = service.get_operation_run(started["run_id"], wait_seconds=5)
    assert paused["status"] == "paused", paused
    assert paused["result"]["checked_count"] == 1
    with pytest.raises(ValueError, match="original tracks"):
        service.resume_operation_run(started["run_id"], arguments={"scope": {"library": True}})
    service.resume_operation_run(started["run_id"])
    done = service.get_operation_run(started["run_id"], wait_seconds=20)
    for _ in range(20):
        if done["status"] not in {"queued", "running"}:
            break
        done = service.get_operation_run(started["run_id"], wait_seconds=5)
    assert done["status"] == "completed", done
    assert done["result"]["checked_count"] == 2 and done["result"]["proposed_count"] == 2
    assert len(fake.requests) == 2
    status = service.invoke("library.musicbrainz_recheck.status", {})
    assert status["run_id"] == started["run_id"] and status["status"] == "completed"
    assert status["library"]["matched_count"] == 2


class _ClockedTransport:
    """musicbrainz.org as a fake: answers each recording lookup and notes the fake clock."""

    def __init__(self, clock: _FakeClock, body: bytes) -> None:
        self.clock = clock
        self.body = body
        self.sent: list[tuple[float, str]] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.sent.append((self.clock.monotonic(), request.url))
        return HttpResponse(status=200, headers={}, body=self.body, final_url=request.url)


class _FakeClock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


_LOOKUP_BODY = (
    b'{"id":"12345678-1234-4234-9234-123456789abc","title":"Synthetic Corrected Title",'
    b'"length":3000,"artist-credit":[{"name":"MP3 Cleaner UAT"}],'
    b'"releases":[{"id":"87654321-4321-4321-8321-cba987654321","title":"Synthetic Verified Album",'
    b'"date":"2026-01-01","country":"US","status":"Official",'
    b'"artist-credit":[{"name":"MP3 Cleaner UAT"}],'
    b'"release-group":{"id":"bbbbbbbb-cccc-4ddd-8eee-ffffffffffff",'
    b'"title":"Synthetic Verified Album","first-release-date":"2026-01-01",'
    b'"primary-type":"Album","secondary-types":[]}}]}'
)


def test_the_public_service_is_read_fresh_at_its_rate_limit(matched) -> None:
    seeded, service, _decided = matched
    times = [_match_copy(service, seeded, f"Rate {number}.mp3")[1] for number in range(2)]
    clock = _FakeClock()
    transport = _ClockedTransport(clock, _LOOKUP_BODY)
    gateway = MusicBrainzGateway(
        http_client=JsonHttpClient(
            transport=transport,
            rate_limiter=RateLimiter(requests_per_second=1.0, clock=clock),
            clock=clock,
        ),
        cache=FreshProviderCache(TransactionalProviderCache(service.session_factory)),
        now=lambda: datetime(2026, 11, 1, tzinfo=UTC),
    )
    result, _ = _run(service, gateway, max(times) + timedelta(days=100))

    assert result["checked_count"] == 3 and result["proposed_count"] == 3
    # Three tracks of one recording: three requests (never the cache), a second apart at least.
    assert len(transport.sent) == 3
    assert all(
        url.startswith("https://musicbrainz.org/ws/2/recording/") for _t, url in transport.sent
    )
    gaps = [
        later - earlier
        for (earlier, _), (later, _) in zip(transport.sent, transport.sent[1:], strict=False)
    ]
    assert gaps and all(gap >= 1.0 for gap in gaps)


def test_requests_go_to_the_mirror_when_one_is_set_else_to_musicbrainz_org(tmp_path: Path) -> None:
    from beatneat.db.engine import create_database, create_session_factory

    sessions = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    public = UserSettings(online_lookup_enabled=True, musicbrainz_enabled=True)
    gateway = create_musicbrainz_recheck_gateway(sessions, public)
    assert gateway._base == "https://musicbrainz.org/ws/2"
    assert gateway._http_client.requests_per_second <= 1.0
    assert destination(public)["service"] == "musicbrainz.org"

    mirror = public.model_copy(
        update={
            "musicbrainz_mirror_url": "http://localhost:5000",
            "musicbrainz_mirror_requests_per_second": 10.0,
        }
    )
    mirrored = create_musicbrainz_recheck_gateway(sessions, mirror)
    assert mirrored._base == "http://localhost:5000/ws/2"
    where = destination(mirror)
    assert where["service"] == "mirror" and where["requests_per_second"] == 10.0
    assert "localhost" not in str(where)

    with pytest.raises(ValueError, match="Online"):
        create_musicbrainz_recheck_gateway(
            sessions, public.model_copy(update={"musicbrainz_enabled": False})
        )


_OTHER_RECORDING = "abcdefab-1234-4234-9234-123456789abc"


def _record(service: AutomationService, path: Path) -> InventoryRecordModel:
    with service.session_factory() as session:
        record = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
        )
        assert record is not None
        session.expunge(record)
        return record


def _page(service: AutomationService, run_id: str) -> list[dict[str, Any]]:
    return MusicBrainzRecheckRuns(service).status(run_id, limit=50)["items"]


def test_without_musicbrainz_data_of_the_match_nothing_is_proposed_and_a_baseline_is_kept(
    matched,
) -> None:
    seeded, service, _decided = matched
    # A reviewer's own title on a match whose recording no research stored.
    path, decided = _match_copy(
        service,
        seeded,
        "Reviewer.mp3",
        recording_id=_OTHER_RECORDING,
        title="My Own Title",
        provider="manual-values",
    )
    service.update_settings({"musicbrainz_recheck_age": "every_match"})
    fake = FakeMusicBrainz(_recording())
    first, _ = _run(service, fake, decided + timedelta(days=1))
    by_path = {item["path"]: item for item in _page(service, "a" * 32)}
    # MusicBrainz's title differs from the reviewer's, but MusicBrainz's own data of the match
    # is unknown: nothing is proposed over the typed value.
    assert by_path[str(path)]["outcome"] == "no_match_data"
    assert by_path[str(path)].get("changes") is None
    assert _record(service, path).review_state == "not_ready"
    assert first["outcomes"]["no_match_data"] == 1

    # The next check compares with what this one recorded.
    fake.answer = _recording(title="Synthetic Corrected Title")
    _run(service, fake, decided + timedelta(days=2), run_id="b" * 32)
    later = {item["path"]: item for item in _page(service, "b" * 32)}
    assert later[str(path)]["compared_with"] == "last_check"
    # The file still carries the reviewer's title, not MusicBrainz's: never proposed over.
    assert later[str(path)]["outcome"] == "unchanged"


def test_a_check_after_the_first_baseline_proposes_musicbrainz_s_next_change(matched) -> None:
    seeded, service, _decided = matched
    path, decided = _match_copy(service, seeded, "Other.mp3", recording_id=_OTHER_RECORDING)
    service.update_settings({"musicbrainz_recheck_age": "every_match"})
    fake = FakeMusicBrainz(_recording())
    _run(service, fake, decided + timedelta(days=1))
    fake.answer = _recording(title="Synthetic Corrected Title")
    _run(service, fake, decided + timedelta(days=2), run_id="b" * 32)
    later = {item["path"]: item for item in _page(service, "b" * 32)}
    assert later[str(path)]["outcome"] == "proposed"
    assert [change["field"] for change in later[str(path)]["changes"]] == ["title"]


def test_an_applied_recheck_proposal_is_compared_with_the_recording_it_stored(matched) -> None:
    seeded, service, decided = matched
    fake = FakeMusicBrainz(_recording(title="Synthetic Corrected Title"))
    _run(service, fake, decided + timedelta(days=100))
    (proposal,) = [row for row in _candidates(service) if row.status == "proposed"]
    applied_at = _apply_match(service, seeded.source_path, proposal.id)
    assert _record(service, seeded.source_path).title == "Synthetic Corrected Title"
    service.update_settings({"musicbrainz_recheck_age": "every_match"})
    result, _ = _run(service, fake, applied_at + timedelta(days=1), run_id="b" * 32)
    (item,) = _page(service, "b" * 32)
    assert item["compared_with"] == "match_run"
    assert item["outcome"] == "unchanged" and result["proposed_count"] == 0


def test_a_rejected_change_is_not_offered_again_until_musicbrainz_changes_it_again(
    matched,
) -> None:
    _seeded, service, decided = matched
    fake = FakeMusicBrainz(_recording(title="Synthetic Corrected Title"))
    _run(service, fake, decided + timedelta(days=100))
    (proposal,) = [row for row in _candidates(service) if row.status == "proposed"]
    # The reviewer rejects it: the file keeps its title and leaves Review.
    with service.session_factory.begin() as session:
        candidate = session.get(IdentificationCandidateModel, proposal.id)
        record = session.get(InventoryRecordModel, proposal.inventory_record_id)
        assert candidate is not None and record is not None
        candidate.status = "rejected"
        record.review_state = "rejected"
    service.update_settings({"musicbrainz_recheck_age": "every_match"})
    again, _ = _run(service, fake, decided + timedelta(days=200), run_id="b" * 32)
    (item,) = _page(service, "b" * 32)
    assert item["outcome"] == "offered_before" and again["proposed_count"] == 0
    assert item["offered_before"][0]["proposed"] == "Synthetic Corrected Title"
    # MusicBrainz corrects the title once more: that new value is proposed.
    fake.answer = _recording(title="Synthetic Final Title")
    newer, _ = _run(service, fake, decided + timedelta(days=300), run_id="c" * 32)
    (item,) = _page(service, "c" * 32)
    assert newer["proposed_count"] == 1
    assert item["changes"] == [
        {
            "field": "title",
            "current": _TITLE,
            "then": _TITLE,
            "proposed": "Synthetic Final Title",
        }
    ]


def test_research_s_value_rules_decide_what_counts_as_a_change(matched) -> None:
    _seeded, service, decided = matched
    # An edition qualifier on the release and a featured credit: research would propose the
    # same album and artist (album_title_source, featured_artist_policy = primary_only).
    fake = FakeMusicBrainz(
        _recording(
            album=f"{_ALBUM} (2025 Remaster)",
            artist=f"{_ARTIST} feat. Guest Singer",
        )
    )
    result, _ = _run(service, fake, decided + timedelta(days=100))
    assert result["unchanged_count"] == 1 and result["proposed_count"] == 0


def test_a_correction_of_capitals_is_proposed(matched) -> None:
    _seeded, service, decided = matched
    fake = FakeMusicBrainz(_recording(title="Synthetic verified title"))
    result, _ = _run(service, fake, decided + timedelta(days=100))
    assert result["proposed_count"] == 1
    (item,) = _page(service, "a" * 32)
    assert item["changes"][0]["proposed"] == "Synthetic verified title"


def test_a_merged_recording_is_listed_not_proposed(matched) -> None:
    from beatneat.providers.musicbrainz import RecordingIdentityChangedError

    seeded, service, decided = matched
    fake = FakeMusicBrainz(RecordingIdentityChangedError("merged"))
    result, _ = _run(service, fake, decided + timedelta(days=100))
    assert result["outcomes"] == {"recording_merged": 1}
    assert result["proposed_count"] == 0
    status = MusicBrainzRecheckRuns(service).status("a" * 32)
    assert status["replaced_recordings"] == {"count": 1, "paths": [str(seeded.source_path)]}
    assert status["changed_fields"] == []


def _research(service: AutomationService, track_id: int, at: datetime) -> None:
    """Research of the track at ``at`` that found nothing sure: a run, and no proposal."""

    with service.session_factory.begin() as session:
        record = session.get(InventoryRecordModel, track_id)
        assert record is not None
        session.add(
            IdentificationRunModel(
                id=str(uuid.uuid4()),
                inventory_record_id=track_id,
                fingerprint_id=session.scalar(select(FingerprintModel.id).limit(1)),
                source_size_bytes=record.size_bytes,
                source_modified_time_ns=record.modified_time_ns,
                resolver_version="test",
                scoring_policy_version="test",
                status="completed",
                created_at=at,
            )
        )


@pytest.mark.parametrize("older_version", [False, True])
def test_a_replaced_recording_leaves_the_list_once_its_track_is_researched(
    matched, older_version: bool
) -> None:
    """0.9.9: the button offered the same first 256 tracks after every research of them."""

    seeded, service, decided = matched
    decided = max(decided, *(_match_copy(service, seeded, f"Copy {n}.mp3")[1] for n in range(2)))
    gone = FakeMusicBrainz(ProviderHttpError("Not found", status=404, retryable=False))
    now = decided + timedelta(days=100)
    result, _ = _run(service, gone, now)
    assert result["outcomes"] == {"not_found": 3}
    if older_version:
        # A check stored by 0.9.8 has no time per track; research after it was asked for counts.
        with service.session_factory.begin() as session:
            session.execute(
                text(
                    "UPDATE tempo_key_batch_tracks SET measurement_document = "
                    "json_remove(measurement_document, '$.checked_at')"
                )
            )
    runs = MusicBrainzRecheckRuns(service)
    tracks = [item["track_id"] for item in runs.status("a" * 32)["items"]]
    assert runs.status("a" * 32)["replaced_recordings"]["count"] == 3

    # Research before the check says nothing about it; research since then does.
    _research(service, tracks[0], decided - timedelta(days=1))
    assert runs.status("a" * 32)["replaced_recordings"]["count"] == 3
    _research(service, tracks[0], now + timedelta(hours=1))
    left = runs.status("a" * 32)["replaced_recordings"]
    assert left["count"] == len(left["paths"]) == 2
    with service.session_factory() as session:
        researched = session.get(InventoryRecordModel, tracks[0])
        assert researched is not None and researched.path not in left["paths"]

    # One whose file is gone can't be researched, and a renamed one keeps its place.
    with service.session_factory.begin() as session:
        gone_file = session.get(InventoryRecordModel, tracks[1])
        renamed = session.get(InventoryRecordModel, tracks[2])
        assert gone_file is not None and renamed is not None
        gone_file.status = "unavailable"
        renamed.path = str(Path(renamed.path).with_name("Renamed.mp3"))
        renamed.normalized_path = normalize_path(Path(renamed.path))
        path = renamed.path
    assert runs.status("a" * 32)["replaced_recordings"] == {"count": 1, "paths": [path]}


def test_the_waiting_proposals_are_the_ones_review_shows(matched) -> None:
    """0.9.9: "Open N in Review" and what the card sums up name the same tracks as Review:
    a decided proposal, one whose file is away and one research replaced do not wait."""

    seeded, service, _decided = matched
    times = [_match_copy(service, seeded, f"Copy {n}.mp3")[1] for n in range(5)]
    fake = FakeMusicBrainz(_recording(title="Synthetic Corrected Title"))
    result, _ = _run(service, fake, max(times) + timedelta(days=100))
    assert result["proposed_count"] == 6
    runs = MusicBrainzRecheckRuns(service)

    def in_review() -> set[str]:
        with service.session_factory() as session:
            found = IdentificationReviewRepository(session).list_queue(limit=50, offset=0)
            return {item.path for item in found if item.review_state == "required"}

    def check(count: int) -> None:
        status = runs.status("a" * 32, proposed_only=True)
        waiting = {item["path"] for item in status["items"] if item["waiting"]}
        assert waiting == in_review() and len(waiting) == status["waiting_count"] == count
        assert {field["tracks"] for field in status["changed_fields"]} == {count}
        assert status["changed_fields"][0]["example"]["path"] in waiting
        assert status["total"] == len(status["items"]) == 6

    check(6)
    with service.session_factory() as session:
        queue = IdentificationReviewRepository(session).list_queue(limit=50, offset=0)
    service.approve(Path(queue[0].path), queue[0].top_candidate_id)
    service.reject(Path(queue[1].path), queue[1].top_candidate_id, reason="synthetic")
    check(4)
    with service.session_factory.begin() as session:
        renamed, away = session.scalars(
            select(InventoryRecordModel).where(InventoryRecordModel.review_state == "required")
        ).all()[:2]
        renamed.path = str(Path(renamed.path).with_name("Renamed.mp3"))
        renamed.normalized_path = normalize_path(Path(renamed.path))
        away.status = "unavailable"
    check(3)
    assert any(path.endswith("Renamed.mp3") for path in in_review())


def _stamps(service: AutomationService) -> list[str]:
    with service.session_factory() as session:
        return list(
            session.scalars(
                select(ProviderCacheEntryModel.cache_key).where(
                    ProviderCacheEntryModel.provider == RECHECK_PROVIDER
                )
            ).all()
        )


def _reject_proposal(service: AutomationService) -> None:
    (proposal,) = [row for row in _candidates(service) if row.status == "proposed"]
    with service.session_factory.begin() as session:
        candidate = session.get(IdentificationCandidateModel, proposal.id)
        record = session.get(InventoryRecordModel, proposal.inventory_record_id)
        assert candidate is not None and record is not None
        candidate.status = "rejected"
        record.review_state = "rejected"


def test_no_cache_prune_removes_the_check_stamps(matched, tmp_path: Path) -> None:
    from functools import partial
    from types import SimpleNamespace

    from beatneat.application.cache_maintenance import CacheMaintenanceService
    from beatneat.db.repositories import ProviderCacheRepository
    from beatneat.ui.maintenance_controller import MaintenanceController

    seeded, service, _decided = matched
    service.update_settings({"musicbrainz_recheck_age": "every_match"})
    # A check stamped long ago (older than any retention), and its change rejected.
    long_ago = datetime(2020, 1, 1, tzinfo=UTC)
    fake = FakeMusicBrainz(_recording(title="Synthetic Corrected Title"))
    _run(service, fake, long_ago)
    _reject_proposal(service)
    assert len(_stamps(service)) == 1

    def old_answer(key: str) -> None:
        with service.session_factory.begin() as session:
            ProviderCacheRepository(session).upsert(
                provider="musicbrainz", key=key, payload={"x": 1}, retrieved_at=long_ago
            )

    def cached(key: str) -> bool:
        with service.session_factory() as session:
            return ProviderCacheRepository(session).get(provider="musicbrainz", key=key) is not None

    # The prune operation (maintenance.cache.prune) removes old answers, never the stamps.
    old_answer("recording-search:old")
    preview = service.invoke("maintenance.cache.preview_prune", {"retention_days": 1})
    service.invoke(
        "maintenance.cache.prune",
        {"retention_days": 1, "confirmation_id": preview["preview_id"]},
    )
    assert not cached("recording-search:old")
    assert len(_stamps(service)) == 1

    # The desktop queues the same prune after saving the shorter Cache retention.
    old_answer("recording-search:older")
    window = SimpleNamespace(
        _cache_maintenance=CacheMaintenanceService(
            service.session_factory, seeded.app_paths.cache_dir
        ),
        _user_settings=UserSettings(cache_ttl_days=1),
        _safe_mode=False,
    )
    jobs: list[Callable[[], object]] = []

    def start(action: str, work: Callable[[], object], _detail: str) -> bool:
        assert action == "cache_prune"
        jobs.append(work)
        return True

    controller = SimpleNamespace(_window=window, busy_reason=lambda: "", start_maintenance=start)
    controller._start_pending_cache_prune = partial(
        MaintenanceController._start_pending_cache_prune, controller
    )
    MaintenanceController._prune_cache_after_retention_reduction(controller, 30, 1)  # type: ignore[arg-type]
    assert cached("recording-search:older")
    [prune] = jobs
    prune()
    assert not cached("recording-search:older")
    assert len(_stamps(service)) == 1

    # So the rejected change stays rejected: the next check does not offer it again.
    again, _ = _run(service, fake, long_ago + timedelta(days=1), run_id="b" * 32)
    assert again["proposed_count"] == 0
    assert again["outcomes"] == {"offered_before": 1}


def test_a_closing_window_stores_nothing_after_and_continue_works_after_a_restart(
    matched, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    seeded, service, _decided = matched
    monkeypatch.setattr(musicbrainz_recheck_runs, "CHUNK_TRACKS", 1)
    _match_copy(service, seeded, "Copy A.mp3")
    _match_copy(service, seeded, "Copy B.mp3")
    service.update_settings({"musicbrainz_recheck_age": "every_match"})
    writes_allowed = [True]
    service.derived_writes_gate = lambda: writes_allowed[0]
    fake = FakeMusicBrainz(_recording(title="Synthetic Corrected Title"))
    second_request, release = threading.Event(), threading.Event()

    def hold_the_second() -> None:
        if len(fake.requests) == 1:
            second_request.set()
            assert release.wait(15)

    fake.before_request = hold_the_second
    monkeypatch.setattr(
        musicbrainz_recheck_runs,
        "create_musicbrainz_recheck_gateway",
        lambda _sessions, _settings: fake,
    )
    service.operation_runs.background = True
    run_id = service.invoke(RECHECK_START, {"scope": {"library": True}})["run_id"]
    assert second_request.wait(15)
    # The window closes: its gate refuses derived writes first, then the run is asked to pause
    # (in memory) and waited for, as ToolsWiring.shutdown does before the lease goes.
    writes_allowed[0] = False
    assert service.operation_runs.pause_live(run_id)
    release.set()
    assert service.operation_runs.wait_live(run_id, 15)
    paused = service.get_operation_run(run_id, wait_seconds=5)
    assert paused["status"] == "paused", paused
    # Only the first chunk, committed before the close, is stored.
    assert len([row for row in _candidates(service) if row.status == "proposed"]) == 1
    assert len(_stamps(service)) == 1
    service.operation_runs.stop()
    service.close()

    # A new session on the same database continues with the tracks left.
    with closing(AutomationService.open(seeded.app_paths)) as restarted:
        restarted.operation_runs.background = True
        restarted.resume_operation_run(run_id)
        done = restarted.get_operation_run(run_id, wait_seconds=20)
        for _ in range(20):
            if done["status"] not in {"queued", "running"}:
                break
            done = restarted.get_operation_run(run_id, wait_seconds=5)
        assert done["status"] == "completed", done
        assert done["result"]["checked_count"] == 3
        assert done["result"]["proposed_count"] == 3
        restarted.operation_runs.stop()


def test_a_reviewer_s_own_values_are_never_proposed_over_not_even_a_capital(matched) -> None:
    from types import SimpleNamespace

    from beatneat.application.musicbrainz_recheck import own_fields

    _seeded, service, decided = matched
    # The reviewer typed the title themselves in Review (the approval differs from the
    # proposal by capitals only), and kept the proposal's album and a shorter date.
    decision = SimpleNamespace(
        provider="musicbrainz-deep-research",
        proposed_title="Synthetic verified title",
        proposed_artist=_ARTIST,
        proposed_album=_ALBUM,
        proposed_date="2026",
    )
    candidate = SimpleNamespace(
        provider="musicbrainz-deep-research",
        title=_TITLE,
        artist=_ARTIST,
        album=_ALBUM,
        original_release_date=_DATE,
        release_date=_DATE,
    )
    assert own_fields(decision, candidate) == {"title"}  # type: ignore[arg-type]
    assert own_fields(  # type: ignore[arg-type]
        SimpleNamespace(**{**vars(decision), "provider": "manual-values"}), candidate
    ) == {"title", "artist", "album", "date"}

    # A reviewer's own values on the seed's match: MusicBrainz corrects the title's capitals,
    # which the folded "the file still carries it" compare cannot tell apart; never proposed.
    with service.session_factory.begin() as session:
        applied = session.scalar(
            select(IdentificationCandidateModel).where(
                IdentificationCandidateModel.status == "applied"
            )
        )
        assert applied is not None
        applied.provider = "manual-values"
    fake = FakeMusicBrainz(_recording(title="Synthetic verified title"))
    result, _ = _run(service, fake, decided + timedelta(days=100))
    assert result["proposed_count"] == 0 and result["unchanged_count"] == 1


def _settled(service: AutomationService, run_id: str) -> dict[str, Any]:
    """The run once it has left ``queued`` and ``running``."""

    run = service.get_operation_run(run_id, wait_seconds=20)
    for _ in range(20):
        if run["status"] not in {"queued", "running"}:
            break
        run = service.get_operation_run(run_id, wait_seconds=5)
    return run


def test_a_musicbrainz_outage_ends_the_run_paused_not_completed(
    matched, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seeded, service, _decided = matched
    service.update_settings({"musicbrainz_recheck_age": "every_match"})
    fake = FakeMusicBrainz(
        ProviderHttpError("MusicBrainz is not answering.", status=503, retryable=True)
    )
    monkeypatch.setattr(
        musicbrainz_recheck_runs,
        "create_musicbrainz_recheck_gateway",
        lambda _sessions, _settings: fake,
    )
    service.operation_runs.background = True
    run_id = service.invoke(RECHECK_START, {"scope": {"library": True}})["run_id"]
    paused = _settled(service, run_id)
    # Through the operation runs, not only the job: the run manager accepts the job's own pause.
    assert paused["status"] == "paused", paused
    assert paused["stop_reason"] == musicbrainz_recheck_runs.MUSICBRAINZ_UNAVAILABLE
    assert paused["controls"]["resume"] is True

    fake.answer = _recording(title="Synthetic Corrected Title")
    service.resume_operation_run(run_id)
    done = _settled(service, run_id)
    assert done["status"] == "completed", done
    assert done["result"]["checked_count"] == 1 and done["result"]["proposed_count"] == 1
    service.operation_runs.stop()


def test_a_run_whose_writer_goes_without_a_pause_ends_paused_and_continues(
    matched, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    _seeded, service, _decided = matched
    service.update_settings({"musicbrainz_recheck_age": "every_match"})
    writes_allowed = [True]
    service.derived_writes_gate = lambda: writes_allowed[0]
    fake = FakeMusicBrainz(_recording(title="Synthetic Corrected Title"))
    reading, release = threading.Event(), threading.Event()

    def hold() -> None:
        if not fake.requests:
            reading.set()
            assert release.wait(15)

    fake.before_request = hold
    monkeypatch.setattr(
        musicbrainz_recheck_runs,
        "create_musicbrainz_recheck_gateway",
        lambda _sessions, _settings: fake,
    )
    service.operation_runs.background = True
    run_id = service.invoke(RECHECK_START, {"scope": {"library": True}})["run_id"]
    assert reading.wait(15)
    # The window starts closing (or the writer moves) before any Pause reaches the run.
    writes_allowed[0] = False
    release.set()
    paused = _settled(service, run_id)
    assert paused["status"] == "paused", paused
    assert paused["stop_reason"] == musicbrainz_recheck_runs.WRITER_UNAVAILABLE
    assert paused["controls"]["resume"] is True
    # The chunk read while the writer went is not stored.
    assert [row for row in _candidates(service) if row.status == "proposed"] == []
    assert _stamps(service) == []

    writes_allowed[0] = True
    service.resume_operation_run(run_id)
    done = _settled(service, run_id)
    assert done["status"] == "completed", done
    assert done["result"]["checked_count"] == 1 and done["result"]["proposed_count"] == 1
    service.operation_runs.stop()


def test_warning_waits_for_one_personal_approval(matched) -> None:
    from beatneat.automation.service import _FullAutoExpectedOutcome
    from beatneat.domain.musicbrainz_recheck import RECHECK_REASON

    seeded, service, decided = matched
    _run(service, FakeMusicBrainz(_recording(title="Another Title")), decided + timedelta(days=100))
    (row,) = service.list_review()["items"]
    assert RECHECK_REASON in row["approval_warnings"]
    assert service.invoke("review.approve_all.preview", {})["proposal_count"] == 0
    assert service.approve_all()["approved"] == 0
    with pytest.raises(_FullAutoExpectedOutcome) as held:
        service.approve(seeded.source_path, row["top_candidate_id"], decision_origin="full_auto")
    assert RECHECK_REASON in held.value.message
    assert _record(service, seeded.source_path).review_state == "required"
    service.approve(seeded.source_path, row["top_candidate_id"])
    assert _record(service, seeded.source_path).review_state == "approved"
