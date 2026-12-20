"""v0.7.17: manual approvals stand; Full Auto settles holds that Review cannot improve."""

from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import beatneat.application.library_processing as processing
import beatneat.automation.service as automation_module
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.release_policy import (
    LIVE_SOURCE_MARKER,
    REMIX_SOURCE_MARKER,
    SOURCE_VERSION_KEPT_REASON,
    VERIFIED_AS_IS_REASON,
)
from beatneat.automation.service import AutomationService
from beatneat.domain.pipeline import IdentificationState, ReviewState


class _Sessions:
    def __call__(self) -> Any:
        return nullcontext(object())

    def begin(self) -> Any:
        return nullcontext(object())


def _library_service(monkeypatch: pytest.MonkeyPatch, decision: object) -> LibraryProcessingService:
    candidate = SimpleNamespace(
        status="selected",
        provider="musicbrainz-deep-research",
        title="Down",
        artist="311",
        album="Greatest Hits 93-03",
        confidence_score=0.9,
        query_summary="obsolete proof",
    )
    monkeypatch.setattr(
        processing,
        "IdentificationReviewRepository",
        lambda _session: SimpleNamespace(
            get_latest_decision=lambda _path: decision,
            list_current_candidates=lambda _path, limit: (candidate,),
        ),
    )
    service = LibraryProcessingService(
        session_factory=lambda: nullcontext(object()),  # type: ignore[arg-type]
        fingerprint=object(),  # type: ignore[arg-type]
        identification_factory=lambda: None,  # type: ignore[arg-type,return-value]
        deep_research_factory=lambda: None,  # type: ignore[arg-type,return-value]
    )
    monkeypatch.setattr(service, "_provider_retry_is_due", lambda _record: True)
    return service


def _approved_record(state: IdentificationState = IdentificationState.AMBIGUOUS) -> Any:
    return SimpleNamespace(
        id=1,
        path=Path("311 - Down.mp3"),
        candidate_count=1,
        identification_state=state,
        review_state=ReviewState.APPROVED,
        album="Greatest Hits 93-03",
        album_artist="311",
        artist="311",
        title="Down",
    )


def test_an_explicit_manual_approval_is_never_researched_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """User decision: manual approvals are exempt from the album recheck (compilation album)."""

    service = _library_service(
        monkeypatch, SimpleNamespace(decision="approved", origin="manual", reason=None)
    )
    assert service._needs_deep_research(_approved_record()) is False
    assert service._needs_deep_research(_approved_record(IdentificationState.IDENTIFIED)) is False


def test_an_automatic_approval_of_a_compilation_is_still_rechecked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _library_service(
        monkeypatch, SimpleNamespace(decision="approved", origin="full_auto", reason=None)
    )
    assert service._needs_deep_research(_approved_record()) is True


# ---- Full Auto settles holds (R6 / R7) ---------------------------------------------------


def _automation(monkeypatch: pytest.MonkeyPatch, candidate: object | None) -> list[tuple[Any, ...]]:
    kept: list[tuple[Any, ...]] = []

    def keep(targets: tuple[Any, ...], *, reason: str, origin: str) -> int:
        kept.append((targets[0].candidate_id, reason, origin))
        return 1

    monkeypatch.setattr(
        automation_module,
        "IdentificationReviewRepository",
        lambda _session: SimpleNamespace(
            list_current_candidates=lambda _source, limit: [] if candidate is None else [candidate],
            keep_unresolved_candidates=keep,
        ),
    )
    return kept


def _record(**values: Any) -> Any:
    return SimpleNamespace(
        **{"title": "Soup", "artist": "Blind Melon", "album": "Woodstock 94", "date": "1994"}
        | values
    )


def _candidate(**values: Any) -> Any:
    return SimpleNamespace(
        **{
            "id": "candidate",
            "title": "Soup",
            "artist": "Blind Melon",
            "album": "Woodstock 94",
            "original_release_date": "1994-11-08",
            "release_date": None,
            "query_summary": "",
        }
        | values
    )


def _settle(record: Any) -> str | None:
    service: Any = SimpleNamespace(session_factory=_Sessions())
    return AutomationService._full_auto_settle_hold(service, Path("Soup.mp3"), record)


def test_research_that_proposes_the_current_tags_is_verified_as_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kept = _automation(monkeypatch, _candidate())

    assert _settle(_record()) == "verified_as_is"
    ((candidate, reason, origin),) = kept
    assert (candidate, origin) == ("candidate", "full_auto")
    assert reason.startswith(f"{VERIFIED_AS_IS_REASON}: research proposes the current")


@pytest.mark.parametrize("marker", [LIVE_SOURCE_MARKER, REMIX_SOURCE_MARKER])
def test_a_live_or_remix_source_keeps_its_current_tags(
    monkeypatch: pytest.MonkeyPatch, marker: str
) -> None:
    kept = _automation(
        monkeypatch, _candidate(album="Sweet Dreams (Are Made of This)", query_summary=marker)
    )

    assert _settle(_record(album="Greatest Mixes")) == "kept_source_version"
    ((_candidate_id, reason, _origin),) = kept
    assert reason.startswith(f'{SOURCE_VERSION_KEPT_REASON}: "Greatest Mixes"')


@pytest.mark.parametrize(
    "candidate",
    [
        _candidate(album="Parallel Lines"),  # a different album: a real proposal stays in Review
        _candidate(title="Soup (live)"),
        _candidate(original_release_date="1993"),  # another year
    ],
)
def test_a_real_proposal_stays_in_review(monkeypatch: pytest.MonkeyPatch, candidate: Any) -> None:
    kept = _automation(monkeypatch, candidate)

    assert _settle(_record()) is None
    assert kept == []


def test_nothing_is_settled_without_an_album_or_a_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _automation(monkeypatch, None) == []
    assert _settle(_record()) is None
    _automation(monkeypatch, _candidate(album=""))
    assert _settle(_record(album="")) is None


def _applied_service(monkeypatch: pytest.MonkeyPatch, *, origin: str, candidate_id: str) -> Any:
    candidate = SimpleNamespace(
        id="approved",
        status="applied",
        provider="musicbrainz-deep-research",
        title="Down",
        artist="311",
        album="Greatest Hits 93-03",
        confidence_score=0.9,
        query_summary="obsolete proof",
    )
    decision = SimpleNamespace(
        decision="approved", origin=origin, candidate_id=candidate_id, reason=None
    )
    monkeypatch.setattr(
        processing,
        "IdentificationReviewRepository",
        lambda _session: SimpleNamespace(
            get_latest_decision=lambda _path: decision,
            list_current_candidates=lambda _path, limit: (candidate,),
        ),
    )
    monkeypatch.setattr(processing, "_candidate_has_unreviewed_metadata_changes", lambda *_: False)
    service = LibraryProcessingService(
        session_factory=lambda: nullcontext(object()),  # type: ignore[arg-type]
        fingerprint=object(),  # type: ignore[arg-type]
        identification_factory=lambda: None,  # type: ignore[arg-type,return-value]
        deep_research_factory=lambda: None,  # type: ignore[arg-type,return-value]
    )
    monkeypatch.setattr(service, "_provider_retry_is_due", lambda _record: True)
    return service


def _applied_record() -> Any:
    return SimpleNamespace(
        id=1,
        path=Path("311 - Down.mp3"),
        candidate_count=1,
        identification_state=IdentificationState.IDENTIFIED,
        review_state=ReviewState.NOT_READY,
        album="Greatest Hits 93-03",
        album_artist="311",
        artist="311",
        title="Down",
    )


def test_an_applied_manual_approval_is_not_album_rechecked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _applied_service(monkeypatch, origin="manual", candidate_id="approved")
    assert service._needs_deep_research(_applied_record()) is False


@pytest.mark.parametrize(("origin", "candidate_id"), [("full_auto", "approved"), ("manual", "old")])
def test_other_applied_compilations_are_still_rechecked(
    monkeypatch: pytest.MonkeyPatch, origin: str, candidate_id: str
) -> None:
    service = _applied_service(monkeypatch, origin=origin, candidate_id=candidate_id)
    assert service._needs_deep_research(_applied_record()) is True
