"""0.7.94 part B (A1): the research completion pass and the deferred-rows audit.

A series of tranches left 1,058 rows (12.4%) without a candidate for transient reasons (a provider
temporarily unavailable, the safety budget, IncompleteRead, a stale fingerprint) and nothing came
back to them. ``library.deep_research`` now researches its deferred rows once more before it
returns: stale fingerprints first, after the shared circuit breakers close (bounded by
``deep_research_completion_wait_seconds``), and reports ``completion``. The read-only
``library.deep_research.deferred`` lists the rows a saved run left deferred, on every interface.

Synthetic inventory rows and files in a temporary folder, a scripted Deep Research processor, a
fake fingerprint adapter and a fake clock: no provider request, no real sleep.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from http.client import IncompleteRead
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from sqlalchemy import select, update

import beatneat.automation.research_completion as research_completion
import beatneat.automation.service as automation_module
from beatneat.application.deep_research_service import DEEP_RESEARCH_RESOLVER_VERSION
from beatneat.application.identification_service import (
    IDENTIFICATION_RESOLVER_VERSION,
    CurrentFingerprintRequired,
    IdentificationOutcome,
)
from beatneat.application.release_policy import FINGERPRINT_REFRESH_NOTE
from beatneat.audio.fingerprint import FingerprintAvailability, FingerprintResult
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.research_completion import deferral_reason
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository

pytestmark = pytest.mark.allow_loopback

_NOW = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)
_PRINT = "AQAAsyntheticfingerprintA"
_UNAVAILABLE = (
    "Deep Research is incomplete because a provider is temporarily unavailable; retained 0 "
    "catalog result(s). Deferred provider jobs remain queued for recovery; this is not an "
    "exhausted negative match."
)
_TIMEOUT = (
    "Deep Research exceeded its per-track safety budget: 180 s of active research (time queued "
    "for shared provider rate limits is not charged). Completed evidence remains saved; retry "
    "the track later."
)
_INCOMPLETE_READ = (
    "Deep Research stopped on an unexpected error (IncompleteRead: IncompleteRead(512 bytes "
    "read, 1024 more expected)); the track was released and the next pass researches it again."
)
_TOKEN = "research-completion-0794b"
_HEADERS = {"Authorization": f"Bearer {_TOKEN}"}


# ---- harness ---------------------------------------------------------------------------------


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    opened = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        yield opened
    finally:
        opened.close()


class _Clock:
    """A monotonic clock whose sleeps advance it, and a breaker cooldown ending at ``until``."""

    def __init__(self, until: float = 0.0) -> None:
        self.now = 0.0
        self.until = until
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def cooldown(self) -> float:
        return max(0.0, self.until - self.now)


class _Adapter:
    def __init__(self, fingerprint: str = _PRINT, duration: float = 200.0) -> None:
        self.fingerprint_text = fingerprint
        self.duration = duration
        self.calls: list[str] = []

    def availability(self) -> FingerprintAvailability:
        return FingerprintAvailability(True, "fpcalc", "available")

    def fingerprint(self, path: Path) -> FingerprintResult:
        self.calls.append(path.name)
        return FingerprintResult(self.fingerprint_text, self.duration)


class _Research:
    """The scripted Deep Research processor: each path's outcomes in call order."""

    def __init__(self, script: dict[str, list[Any]]) -> None:
        self.script = script
        self.calls: list[str] = []

    def identify(self, path: Path) -> IdentificationOutcome:
        self.calls.append(path.name)
        outcome = self.script[path.name].pop(0)
        if callable(outcome):
            outcome = outcome(path)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome  # type: ignore[no-any-return]


def _install(
    monkeypatch: pytest.MonkeyPatch,
    script: dict[str, list[Any]],
    *,
    clock: _Clock | None = None,
    adapter: _Adapter | None = None,
) -> tuple[_Research, _Clock, _Adapter]:
    research = _Research(script)
    clock = clock or _Clock()
    adapter = adapter or _Adapter()
    monkeypatch.setattr(
        automation_module, "create_deep_research_service", lambda *_a, **_k: research
    )
    monkeypatch.setattr(research_completion, "_monotonic", clock.monotonic)
    monkeypatch.setattr(research_completion, "_sleep", clock.sleep)
    monkeypatch.setattr(research_completion, "_cooldown_remaining", clock.cooldown)
    monkeypatch.setattr(
        research_completion,
        "_open_breakers",
        lambda: ["MusicBrainz"] if clock.cooldown() > 0 else [],
    )
    monkeypatch.setattr(research_completion, "_fingerprint_adapter", lambda _settings: adapter)
    return research, clock, adapter


def _add(service: AutomationService, folder: Path, name: str, *, fingerprint: bool = True) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.mp3"
    path.write_bytes(b"ID3" + name.encode("ascii") * 64)
    stat = path.stat()
    with service.session_factory() as session:
        repository = InventoryRepository(session)
        record = repository.upsert_discovered_file(
            path=path, size_bytes=stat.st_size, modified_time_ns=stat.st_mtime_ns, status="ok"
        )
        repository.mark_inspected(
            path=path, status="ok", error_message=None, title=f"Song {name}", artist="Act",
            album="Album", album_artist=None, track_number=1, track_total=10, disc_number=None,
            disc_total=None, year=None, date=None, genre=None, artwork_count=0,
            duration_seconds=200.0, bitrate=192000, sample_rate=44100, channels=2,
        )  # fmt: skip
        if fingerprint:
            IdentificationWorkRepository(session).attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload=_PRINT,
                duration_seconds=200.0,
                generated_at=_NOW - timedelta(days=1),
            )
        session.commit()
    return path


def _run(
    service: AutomationService,
    path: Path,
    *,
    status: str = "completed",
    disposition: str = "unresolved",
    summary: str = _UNAVAILABLE,
    resolver: str = DEEP_RESEARCH_RESOLVER_VERSION,
) -> str:
    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
        assert record is not None
        work = IdentificationWorkRepository(session)
        run = work.begin_identification_run(
            inventory_record_id=record.id,
            resolver_version=resolver,
            scoring_policy_version="synthetic-v0794b",
            now=_NOW,
        )
        work.finish_identification_run(
            run.id,
            status=status,  # type: ignore[arg-type]
            final_disposition=disposition,
            summary=summary,
            now=_NOW,
        )
        session.commit()
        return run.id


def _make_stale(service: AutomationService, path: Path) -> None:
    """The file changed after research: the scan cleared its fingerprint and current run."""

    with service.session_factory() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.path == str(path))
            .values(
                current_fingerprint_id=None,
                current_identification_run_id=None,
                fingerprint=None,
                fingerprint_duration_seconds=None,
                fingerprint_state="not_started",
            )
        )
        session.commit()


def _record(service: AutomationService, path: Path) -> Any:
    with service.session_factory() as session:
        return InventoryRepository(session).get_by_path(path)


def _outcome(disposition: str, count: int = 0, summary: str = "", **extra: Any) -> Any:
    return IdentificationOutcome(disposition, count, f"run-{disposition}", summary, **extra)


_UNRESOLVED = _outcome("unresolved", 0, _UNAVAILABLE, limiter_wait_seconds=4.0)
_FOUND = _outcome("review_required", 2, "Deep Research created 2 duration-checked candidate(s).")


# ---- the classification ------------------------------------------------------------------------


_STOPPED = "Deep Research stopped on an unexpected error"
_EXHAUSTED = (
    "Deep Research exhausted filename, tag, recording, and duration evidence without a "
    "sufficiently reliable match."
)
_FINGERPRINT_REQUIRED = "Deep Research requires a current fingerprint for duration proof."


@pytest.mark.parametrize(
    ("outcome", "reason"),
    [
        (
            {"disposition": "unresolved", "candidate_count": 0, "summary": _UNAVAILABLE},
            "provider_unavailable",
        ),
        (
            {"disposition": "failed_retryable", "timed_out": True, "summary": _TIMEOUT},
            "budget_timeout",
        ),
        ({"disposition": "failed", "summary": _INCOMPLETE_READ}, "network_failure"),
        (
            {
                "disposition": "failed",
                "summary": f"{_STOPPED} (ProviderHttpError: Provider transport failed.)",
            },
            "network_failure",
        ),
        (
            {
                "disposition": "failed",
                "summary": f"{_STOPPED} (ValueError: {_FINGERPRINT_REQUIRED})",
            },
            "stale_fingerprint",
        ),
        ({"disposition": "failed", "summary": f"{_STOPPED} (RuntimeError: boom)"}, None),
        ({"disposition": "review_required", "candidate_count": 2, "summary": _UNAVAILABLE}, None),
        ({"disposition": "cancelled", "summary": _UNAVAILABLE}, None),
        ({"disposition": "unresolved", "candidate_count": 0, "summary": _EXHAUSTED}, None),
        ({"path": "a.mp3"}, None),
    ],
)
def test_the_deferral_reasons(outcome: dict[str, Any], reason: str | None) -> None:
    assert deferral_reason(outcome) == reason


def test_current_outcome_kind_takes_priority_over_display_text() -> None:
    outcome = {"disposition": "unresolved", "candidate_count": 0, "summary": "Try later."}
    assert deferral_reason({**outcome, "summary_kind": "provider_unavailable"}) == (
        "provider_unavailable"
    )
    assert research_completion.needs_fingerprint_refresh(
        {**outcome, "summary_kind": "fingerprint_refresh"}
    )
    quoted = {
        **outcome,
        "summary_kind": "answer",
        "summary": _UNAVAILABLE + FINGERPRINT_REFRESH_NOTE,
    }
    assert deferral_reason(quoted) is None
    assert not research_completion.needs_fingerprint_refresh(quoted)
    failed = {"disposition": "failed", "summary": "Interrupted."}
    assert deferral_reason({**failed, "summary_kind": "network_failure"}) == "network_failure"
    assert deferral_reason({**failed, "summary_kind": "stale_fingerprint"}) == "stale_fingerprint"


# ---- the completion pass -----------------------------------------------------------------------


def test_a_deferred_row_completes_in_the_same_call_after_the_breaker_closes(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    deferred = _add(service, tmp_path / "media", "a")
    settled = _add(service, tmp_path / "media", "b")
    research, clock, _adapter = _install(
        monkeypatch,
        {"a.mp3": [_UNRESOLVED, _FOUND], "b.mp3": [_FOUND]},
        clock=_Clock(until=46.0),  # a 45 s cooldown is running
    )

    result = service.identify([deferred, settled], deep=True)

    first, second = result["items"]
    assert first["disposition"] == "review_required" and first["candidate_count"] == 2
    assert first["deferred_first"]["reason"] == "provider_unavailable"
    assert first["deferred_first"]["disposition"] == "unresolved"
    assert second["disposition"] == "review_required" and "deferred_first" not in second
    assert sorted(research.calls) == ["a.mp3", "a.mp3", "b.mp3"]
    completion = result["completion"]
    assert completion["completed_after_deferral"] == [str(deferred)]
    assert completion["still_deferred"] == []
    assert completion["deferred"] == [{"path": str(deferred), "reason": "provider_unavailable"}]
    assert completion["waited_seconds"] == pytest.approx(46.0)
    assert clock.cooldown() == 0.0
    assert completion["counts"]["retried"] == 1
    assert completion["counts"]["by_reason"]["provider_unavailable"] == 1
    # Both passes' limiter waits are in the batch total.
    assert result["deep_research_limiter_wait_seconds"] == pytest.approx(4.0)


def test_the_bounded_wait_ends_and_reports_still_deferred(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    deferred = _add(service, tmp_path / "media", "a")
    service.update_settings({"deep_research_completion_wait_seconds": 20})
    research, clock, _adapter = _install(
        monkeypatch, {"a.mp3": [_UNRESOLVED, _FOUND]}, clock=_Clock(until=300.0)
    )

    result = service.identify([deferred], deep=True)

    (item,) = result["items"]
    assert item["disposition"] == "unresolved" and "deferred_first" not in item
    assert research.calls == ["a.mp3"]  # never researched into an open breaker
    completion = result["completion"]
    assert completion["waited_seconds"] == pytest.approx(20.0)
    assert completion["open_breakers"] == ["MusicBrainz"]
    (still,) = completion["still_deferred"]
    assert still["path"] == str(deferred)
    assert still["reason"] == "provider_unavailable" and still["retried"] is False
    assert "still open after 20 s" in still["detail"]
    assert completion["completed_after_deferral"] == []
    assert sum(clock.sleeps) == pytest.approx(20.0)


def test_a_row_deferred_again_is_reported_with_both_outcomes(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    deferred = _add(service, tmp_path / "media", "a")
    timeout = _outcome("failed_retryable", 0, _TIMEOUT, timed_out=True)
    _install(monkeypatch, {"a.mp3": [timeout, _UNRESOLVED]})

    result = service.identify([deferred], deep=True)

    (item,) = result["items"]
    assert item["disposition"] == "unresolved"
    assert item["deferred_first"]["reason"] == "budget_timeout"
    (still,) = result["completion"]["still_deferred"]
    assert still["reason"] == "provider_unavailable"
    assert still["first_reason"] == "budget_timeout"
    assert still["retried"] is True
    assert result["deep_research_timeouts"] == 0  # the item is its new outcome


def test_a_network_failure_is_retried(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    deferred = _add(service, tmp_path / "media", "a")
    _install(monkeypatch, {"a.mp3": [IncompleteRead(b"x" * 512, 1024), _FOUND]})

    result = service.identify([deferred], deep=True)

    (item,) = result["items"]
    assert item["disposition"] == "review_required"
    assert item["deferred_first"]["reason"] == "network_failure"
    assert result["failed_tracks"] == 0
    assert result["completion"]["completed_after_deferral"] == [str(deferred)]


def test_a_stale_fingerprint_is_refreshed_then_researched(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stale = _add(service, tmp_path / "media", "a")
    _run(service, stale, disposition="review_required", summary="Deep Research created 1.")
    _make_stale(service, stale)
    missing = _add(service, tmp_path / "media", "b", fingerprint=False)

    def needs_fingerprint(path: Path) -> Any:
        record = _record(service, path)
        if record.current_fingerprint_id is None:
            return CurrentFingerprintRequired("Fingerprint needed.")
        return _FOUND

    _research, _clock, adapter = _install(
        monkeypatch,
        {
            "a.mp3": [needs_fingerprint, needs_fingerprint],
            "b.mp3": [needs_fingerprint, needs_fingerprint],
        },
        adapter=_Adapter("AQAAfreshfingerprint"),
    )

    result = service.identify([stale, missing], deep=True)

    first, second = result["items"]
    assert first["deferred_first"]["reason"] == "stale_fingerprint"
    assert second["deferred_first"]["reason"] == "missing_fingerprint"
    assert first["disposition"] == second["disposition"] == "review_required"
    completion = result["completion"]
    assert sorted(completion["fingerprinted"]) == sorted([str(stale), str(missing)])
    assert sorted(completion["completed_after_deferral"]) == sorted([str(stale), str(missing)])
    assert sorted(adapter.calls) == ["a.mp3", "b.mp3"]
    record = _record(service, stale)
    assert record.current_fingerprint_id is not None
    assert record.fingerprint == "AQAAfreshfingerprint"


def test_a_fingerprint_that_cannot_be_generated_stays_deferred(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = _add(service, tmp_path / "media", "b", fingerprint=False)

    class Unavailable(_Adapter):
        def availability(self) -> FingerprintAvailability:
            return FingerprintAvailability(False, None, "fpcalc was not found.")

    research, _clock, _adapter = _install(
        monkeypatch,
        {"b.mp3": [CurrentFingerprintRequired("Fingerprint needed.")]},
        adapter=Unavailable(),
    )

    result = service.identify([missing], deep=True)

    (still,) = result["completion"]["still_deferred"]
    assert still["reason"] == "missing_fingerprint" and still["retried"] is False
    assert "fpcalc was not found" in still["detail"]
    assert research.calls == ["b.mp3"]


def test_a_refresh_row_with_an_unchanged_fingerprint_is_not_researched_again(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _add(service, tmp_path / "media", "a")
    run_id = _run(
        service,
        path,
        disposition="review_required",
        summary=f"Deep Research created 1 candidate. {FINGERPRINT_REFRESH_NOTE}.",
    )
    flagged = _outcome(
        "review_required", 1, f"Deep Research created 1. {FINGERPRINT_REFRESH_NOTE}."
    )
    research, _clock, adapter = _install(monkeypatch, {"a.mp3": [flagged, _FOUND]})
    before = _record(service, path)

    result = service.identify([path], deep=True)

    assert research.calls == ["a.mp3"]
    assert adapter.calls == ["a.mp3"]
    (item,) = result["items"]
    assert "deferred_first" not in item
    completion = result["completion"]
    assert completion["fingerprint_unchanged"] == [str(path)]
    assert completion["fingerprinted"] == [] and completion["still_deferred"] == []
    after = _record(service, path)
    assert after.current_fingerprint_id == before.current_fingerprint_id
    with service.session_factory() as session:
        current_run = session.scalar(
            select(InventoryRecordModel.current_identification_run_id).where(
                InventoryRecordModel.path == str(path)
            )
        )
    assert current_run == run_id  # the projection is kept
    assert after.fingerprinted_at > before.fingerprinted_at
    # Confirmed after the run finished: the audit no longer lists it.
    assert service.invoke("library.deep_research.deferred", {})["count"] == 0


def test_a_refresh_row_with_a_changed_fingerprint_is_researched_again(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _add(service, tmp_path / "media", "a")
    flagged = _outcome(
        "review_required", 1, f"Deep Research created 1. {FINGERPRINT_REFRESH_NOTE}."
    )
    research, _clock, adapter = _install(
        monkeypatch, {"a.mp3": [flagged, _FOUND]}, adapter=_Adapter("AQAAanotherrecording")
    )

    result = service.identify([path], deep=True)

    assert research.calls == ["a.mp3", "a.mp3"]
    assert adapter.calls == ["a.mp3"]  # fpcalc ran once: its result was persisted
    (item,) = result["items"]
    assert item["deferred_first"]["reason"] == "fingerprint_refresh"
    assert result["completion"]["fingerprinted"] == [str(path)]
    assert result["completion"]["completed_after_deferral"] == [str(path)]
    assert _record(service, path).fingerprint == "AQAAanotherrecording"


def test_off_changes_nothing_and_the_argument_overrides_the_setting(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _add(service, tmp_path / "media", "a")
    research, _clock, _adapter = _install(
        monkeypatch, {"a.mp3": [_UNRESOLVED, _UNRESOLVED, _UNRESOLVED, _FOUND]}
    )

    service.update_settings({"deep_research_complete_deferred": "off"})
    off = service.identify([path], deep=True)
    assert "completion" not in off
    assert off["items"][0]["disposition"] == "unresolved"
    assert research.calls == ["a.mp3"]

    service.update_settings({"deep_research_complete_deferred": "retry_once"})
    refused = service.invoke(
        "library.deep_research", {"paths": [str(path)], "complete_deferred": False}
    )
    assert "completion" not in refused
    assert research.calls == ["a.mp3", "a.mp3"]

    service.update_settings({"deep_research_complete_deferred": "off"})
    forced = service.invoke(
        "library.deep_research", {"paths": [str(path)], "complete_deferred": True}
    )
    assert forced["completion"]["completed_after_deferral"] == [str(path)]
    assert research.calls == ["a.mp3"] * 4


def test_nothing_deferred_reports_an_empty_completion(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _add(service, tmp_path / "media", "a")
    _install(monkeypatch, {"a.mp3": [_FOUND]})
    completion = service.identify([path], deep=True)["completion"]
    assert completion["counts"]["deferred"] == 0
    assert completion["waited_seconds"] == 0.0


def test_the_run_hooks_see_the_retried_outcome_and_a_stop_ends_the_pass(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _add(service, tmp_path / "media", "a")
    research, _clock, _adapter = _install(monkeypatch, {"a.mp3": [_UNRESOLVED, _FOUND]})
    seen: list[tuple[int, str, str, bool]] = []

    def progress(index: int, path: Path, outcome: Any) -> None:
        seen.append((index, path.name, outcome["disposition"], "deferred_first" in outcome))

    result = service.identify([first], deep=True, progress=progress, is_cancelled=lambda: False)
    assert seen == [(0, "a.mp3", "unresolved", False), (0, "a.mp3", "review_required", True)]
    assert result["cancelled"] is False and result["not_processed"] == []

    # A stop after the first pass: the deferred row keeps its outcome, the pass says cancelled.
    research.script["a.mp3"] = [_UNRESOLVED, _FOUND]
    calls: list[int] = []

    def stop_after_first() -> bool:
        calls.append(1)
        return len(research.calls) >= 3

    stopped = service.identify([first], deep=True, is_cancelled=stop_after_first)
    assert stopped["items"][0]["disposition"] == "unresolved"
    assert stopped["cancelled"] is False  # every track of the call was researched once
    assert stopped["completion"]["cancelled"] is True
    assert stopped["completion"]["still_deferred"][0]["detail"].startswith("cancelled")


def test_an_operation_run_of_library_deep_research_keeps_working(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _add(service, tmp_path / "media", "a")
    _install(monkeypatch, {"a.mp3": [_UNRESOLVED, _FOUND]})

    document = service.invoke(
        "operations.runs.submit",
        {"operation": "library.deep_research", "arguments": {"paths": [str(path)]}},
    )
    finished = document
    if document["status"] not in {"completed", "failed"}:
        finished = service.invoke(
            "operations.runs.get", {"run_id": document["run_id"], "wait_seconds": 30}
        )
    assert finished["status"] == "completed", finished
    (item,) = finished["items"]
    assert item["state"] == "completed" and item["outcome"] == "review_required"
    assert finished["result"]["completion"]["completed_after_deferral"] == [str(path)]


# ---- library.deep_research.deferred ------------------------------------------------------------


def _audit_library(service: AutomationService, folder: Path) -> dict[str, Path]:
    rows = {name: _add(service, folder, name) for name in "abcdefgjk"}
    rows["h"] = _add(service, folder, "h", fingerprint=False)
    _run(service, rows["a"])  # provider unavailable
    _run(service, rows["b"], status="failed", disposition="failed_retryable", summary=_TIMEOUT)
    _run(
        service, rows["c"], status="failed", disposition="failed_terminal", summary=_INCOMPLETE_READ
    )
    refresh = f"Deep Research created 1 candidate. {FINGERPRINT_REFRESH_NOTE}."
    _run(service, rows["d"], disposition="review_required", summary=refresh)
    _run(service, rows["e"], disposition="review_required", summary="Deep Research created 2.")
    _run(service, rows["f"])
    _make_stale(service, rows["f"])  # researched, then the file changed
    _run(service, rows["g"], resolver=IDENTIFICATION_RESOLVER_VERSION)  # not Deep Research
    _run(service, rows["j"])
    _run(
        service, rows["k"], status="failed", disposition="failed_terminal",
        summary="Deep Research stopped on an unexpected error (RuntimeError: boom)",
    )  # fmt: skip
    with service.session_factory() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.path == str(rows["j"]))
            .values(review_state="approved")  # a reviewer decided it
        )
        session.commit()
    return rows


def test_the_audit_lists_the_deferred_rows(service: AutomationService, tmp_path: Path) -> None:
    rows = _audit_library(service, tmp_path / "media")

    result = service.invoke("library.deep_research.deferred", {})

    reasons = {Path(item["path"]).stem: item["reason"] for item in result["items"]}
    assert reasons == {
        "a": "provider_unavailable",
        "b": "budget_timeout",
        "c": "network_failure",
        "d": "fingerprint_refresh",
        "f": "stale_fingerprint",
    }
    assert result["count"] == 5 and result["truncated"] is False
    assert result["counts"]["provider_unavailable"] == 1
    assert result["counts"]["missing_fingerprint"] == 0
    first = result["items"][0]
    assert first["run_id"] and first["finished_at"] == "2026-10-01T12:00:00Z"
    assert first["status"] == "completed" and first["disposition"] == "unresolved"
    assert first["resolver_version"] == DEEP_RESEARCH_RESOLVER_VERSION
    assert result["next_step"]["operation"] == "library.deep_research"
    assert result["next_step"]["arguments"]["paths"] == [item["path"] for item in result["items"]]
    assert result["media_changed"] is False

    named = service.invoke(
        "library.deep_research.deferred", {"paths": [str(rows["h"]), str(rows["a"])]}
    )
    assert {Path(item["path"]).stem: item["reason"] for item in named["items"]} == {
        "a": "provider_unavailable",
        "h": "missing_fingerprint",
    }
    page = service.invoke("library.deep_research.deferred", {"limit": 2, "offset": 1})
    assert [Path(item["path"]).stem for item in page["items"]] == ["b", "c"]
    assert page["truncated"] is True and page["count"] == 5
    with pytest.raises(ValueError):
        service.invoke("library.deep_research.deferred", {"limit": 0})
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    audit = capabilities["library.deep_research.deferred"]
    assert not (audit["mutates_media"] or audit["mutates_database"] or audit["uses_network"])
    assert "complete_deferred" in capabilities["library.deep_research"]["summary"]


def _mcp(server: Any, name: str, arguments: dict[str, Any]) -> Any:
    async def call() -> Any:
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(call())


def _tool_document(result: Any) -> dict[str, Any]:
    assert not result.is_error, result
    return json.loads("".join(getattr(item, "text", "") for item in result.content))  # type: ignore[no-any-return]


def test_the_audit_and_the_argument_on_http_and_mcp(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = _audit_library(service, tmp_path / "media")
    expected = service.invoke("library.deep_research.deferred", {})

    with TestClient(create_api_app(service, api_token=_TOKEN)) as client:
        answered = client.post("/v1/library/deep-research/deferred", json={}, headers=_HEADERS)
        assert answered.status_code == 200, answered.text
        assert answered.json()["items"] == expected["items"]
        named = client.post(
            "/v1/library/deep-research/deferred",
            json={"paths": [str(rows["c"])], "limit": 10},
            headers=_HEADERS,
        )
        assert [item["reason"] for item in named.json()["items"]] == ["network_failure"]
        refused = client.post(
            "/v1/library/deep-research/deferred", json={"limit": 0}, headers=_HEADERS
        )
        assert refused.status_code == 422
        schema = client.get("/openapi.json", headers=_HEADERS).json()
        properties = schema["components"]["schemas"]["DeepResearchRequest"]["properties"]
        assert set(properties) == {"paths", "complete_deferred"}

        research, _clock, _adapter = _install(monkeypatch, {"e.mp3": [_UNRESOLVED, _FOUND]})
        researched = client.post(
            "/v1/library/deep-research",
            json={"paths": [str(rows["e"])], "complete_deferred": False},
            headers=_HEADERS,
        )
        assert researched.status_code == 200, researched.text
        assert "completion" not in researched.json()
        assert research.calls == ["e.mp3"]

    server = create_mcp_server(service)
    document = _tool_document(_mcp(server, "library_deep_research_deferred", {}))
    assert document["items"] == expected["items"]
    research.script["e.mp3"] = [_UNRESOLVED, _FOUND]
    researched_mcp = _tool_document(
        _mcp(
            server, "library_deep_research", {"paths": [str(rows["e"])], "complete_deferred": True}
        )
    )
    assert researched_mcp["completion"]["completed_after_deferral"] == [str(rows["e"])]


def test_the_audit_from_the_terminal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path / "app")
    opened = AutomationService.open(paths)
    try:
        rows = _audit_library(opened, tmp_path / "media")
    finally:
        opened.close()
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "deferred.json"
    request.write_text(json.dumps({"paths": [str(rows["b"]), str(rows["e"])]}), encoding="utf-8")

    assert (
        main(["automation", "call", "library.deep_research.deferred", "--input-file", str(request)])
        == 0
    )
    document = json.loads(capsys.readouterr().out)
    assert [(Path(item["path"]).stem, item["reason"]) for item in document["items"]] == [
        ("b", "budget_timeout")
    ]
