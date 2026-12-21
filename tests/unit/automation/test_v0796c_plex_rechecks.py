"""0.7.96 part C: where a tranche's delayed Plex re-checks run, the settle delay,
one poster per album, and reviewed covers from the store (P3-1, P3-2).

The synthetic UAT seed; no Plex server (fakes record what would be sent).
"""

from __future__ import annotations

import io
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image
from tests.unit.automation.test_v0782_tranche_jobs import RELEASE, Library

import beatneat.automation.service as automation_module
import beatneat.automation.tranche_operations as tranche_module
from beatneat.application.reviewed_cover_store import larger_rendition_pin
from beatneat.automation.plex_batch_memory import DeferredBatch, DeferredRechecks
from beatneat.automation.service import AutomationService
from beatneat.automation.tranche_operations import TrancheOperations, _Context, _write_choice
from beatneat.db.repositories import normalize_path
from beatneat.providers.artwork import validate_artwork_bytes


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Library]:
    opened = Library(tmp_path, monkeypatch, "v0796c-rechecks")
    try:
        yield opened
    finally:
        opened.close()


def _context(*, stop_after_pilot: bool = False) -> _Context:
    return _Context(
        tranche_id="t" * 32,
        settings={},
        continue_after_gate=False,
        stop_after_pilot=stop_after_pilot,
        progress=None,
        is_cancelled=None,
    )


def test_each_mode_hands_the_re_checks_to_its_place(library: Library) -> None:
    service = library.service
    tranches = TrancheOperations(service)

    deferral = tranches._deferral(_context(), "rest")
    assert deferral is not None and deferral.mode == "plex_step"
    # A pilot a reviewer looks at before the rest, the finish step and the retry round.
    pilot = tranches._deferral(_context(stop_after_pilot=True), "pilot")
    assert pilot is not None and pilot.mode == "planned_run_end"
    assert tranches._deferral(_context(), "finish") is None
    assert tranches._deferral(_context(), "retry") is None
    service.update_settings({"plex_check_artwork": False})
    blind = tranches._deferral(_context(), "rest")
    assert blind is not None and blind.mode == "planned_run_end"
    service.update_settings({"plex_check_artwork": True, "tranche_plex_rechecks": "per_run"})
    per_run = tranches._deferral(_context(), "rest")
    assert per_run is not None and per_run.mode == "planned_run_end"
    service.update_settings({"tranche_plex_rechecks": "per_batch"})
    assert tranches._deferral(_context(), "rest") is None


@dataclass
class _Item:
    index: int
    path: str
    current_path: str
    detail: dict[str, Any] = field(default_factory=dict)
    inventory_record_id: int | None = None
    state: str = "written"


class _Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def utc_now(self) -> datetime:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def test_the_plex_step_waits_one_settle_delay_after_the_verdict_and_reverifies_renames(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = library.service
    tranches = TrancheOperations(service)
    verdict = datetime(2026, 11, 1, 17, 10, tzinfo=UTC)
    clock = _Clock(verdict + timedelta(seconds=5))
    monkeypatch.setattr(tranche_module, "_utc_now", clock.utc_now)
    monkeypatch.setattr(tranche_module, "_sleep", clock.sleep)
    monkeypatch.setattr(AutomationService, "plex_artwork_recheck_delay_seconds", 45.0)
    forgotten: list[list[str]] = []
    monkeypatch.setattr(
        service, "_configured_plex", lambda: (service._settings(), object(), object())
    )
    monkeypatch.setattr(
        service,
        "_forget_plex_path_identities",
        lambda _mapper, paths: forgotten.append([str(path) for path in paths]) or len(paths),
    )
    deferred = {"to": "plex_step", "verdict_at": verdict.isoformat()}
    items = [
        _Item(
            0,
            "C:/Music/A/Harry Nilsson - Coconut.mp3",
            "C:/Music/A/Nilsson - Coconut.mp3",
            {"full_auto": {"plex_delayed_recheck_deferred": deferred}},
        ),
        _Item(
            1,
            "C:/Music/B/Song.mp3",
            "C:/Music/B/Song.mp3",
            {"full_auto": {"plex_delayed_recheck_deferred": deferred}},
        ),
        _Item(
            2,
            "C:/Music/C/Other.mp3",
            "C:/Music/C/Other.mp3",
            {
                "full_auto": {
                    "plex_delayed_recheck_deferred": {
                        "to": "planned_run_end",
                        "verdict_at": verdict.isoformat(),
                    }
                }
            },
        ),
    ]
    monkeypatch.setattr(TrancheOperations, "_current", lambda _self, item: Path(item.current_path))

    document = tranches._settle_deferred(_context(), items)  # type: ignore[arg-type]

    assert document is not None
    assert document["deferred_count"] == 2 and document["renamed_count"] == 1
    assert document["waited_seconds"] == pytest.approx(40.0)
    assert clock.now == verdict + timedelta(seconds=45)
    assert forgotten == [[str(Path("C:/Music/A/Nilsson - Coconut.mp3"))]]
    # Nothing deferred to the plex step: no wait at all.
    assert tranches._settle_deferred(_context(), items[2:]) is None  # type: ignore[arg-type]


def test_a_run_re_checks_every_batch_once_from_the_latest_verdict(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = library.service
    calls: list[dict[str, Any]] = []

    def delayed(**kwargs: Any) -> tuple[Any, Any, dict[str, Any]]:
        calls.append(kwargs)
        return {"status": "converged"}, {"status": "converged"}, {}

    monkeypatch.setattr(service, "_delayed_plex_rechecks", delayed)
    collector = DeferredRechecks(mode="planned_run_end")
    collector.add(
        DeferredBatch(["C:/a/1.mp3"], ["C:/a/1.mp3"], ["C:/a/1.mp3"], {}, "2026-11-01", 100.0)
    )
    collector.add(
        DeferredBatch(
            [],
            ["C:/b/2.mp3"],
            [],
            {normalize_path("C:/b/2.mp3"): ["artist", "title"]},
            "2026-11-01",
            160.0,
        )
    )

    summary = service._planned_run_delayed_rechecks(collector, [], is_cancelled=None)

    assert summary is not None and summary["batch_count"] == 2
    (call,) = calls
    assert [str(path) for path in call["artwork_paths"]] == [str(Path("C:/a/1.mp3"))]
    assert len(call["metadata_paths"]) == 2 and len(call["renamed_paths"]) == 1
    assert call["verdict_at"] == 160.0
    assert call["metadata_fields_by_path"][normalize_path("C:/b/2.mp3")] == {"artist", "title"}
    assert "artwork" in call["metadata_fields_by_path"][normalize_path("C:/a/1.mp3")]
    assert call["scan_watch"].kept_differences is collector.kept
    assert service._planned_run_delayed_rechecks(collector, [], is_cancelled=None) is None


def test_the_settle_delay_is_a_setting_the_environment_still_overrides(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = library.service
    monkeypatch.setattr(AutomationService, "plex_artwork_recheck_delay_seconds", None)
    assert service._plex_recheck_delay_seconds() == 45.0
    service.update_settings({"plex_recheck_delay_seconds": 30})
    assert service._plex_recheck_delay_seconds() == 30.0
    monkeypatch.setattr(AutomationService, "plex_artwork_recheck_delay_seconds", 0.0)
    assert service._plex_recheck_delay_seconds() == 0.0


def test_one_upload_per_album_in_the_first_pass(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(automation_module, "read_media_embedded_front_cover", lambda _path: None)

    def item(path: str, parent: str, differences: dict[str, Any]) -> dict[str, Any]:
        return {
            "source_path": path,
            "rating_key": path[-5:],
            "artwork_rating_key": parent,
            "differences": differences,
        }

    artwork = {"artwork": ["present", "missing"]}
    items = [
        item("C:/Music/C/3.mp3", "501", artwork),
        item("C:/Music/C/1.mp3", "501", artwork),
        item("C:/Music/C/2.mp3", "501", artwork),
        item("C:/Music/D/1.mp3", "502", artwork),
        # A reparenting edit uploads its cover later, to its new album.
        item("C:/Music/E/1.mp3", "503", {**artwork, "album": ["New", "Old"]}),
    ]

    shared = library.service._mark_shared_poster_uploads(
        items, lambda _item: {"artwork", "album", "album_artist", "title"}
    )

    assert shared == 2
    assert [entry.get("artwork_upload_shared", False) for entry in items] == [
        True,
        False,  # the canonical cover of album 501 (the tie breaks on the path)
        True,
        False,
        False,
    ]


# ---- P3-1: reviewed covers from the store ------------------------------------------------------


def _jpeg(size: int) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (size, size), (200, 40, 40)).save(buffer, format="JPEG")
    return buffer.getvalue()


def test_a_tranche_passes_a_stored_pin_without_its_discovery_position(library: Library) -> None:
    service = library.service
    pin = {
        "provider_key": "deezer",
        "image_id": 3,
        "image_url": "https://cdn-images.dzcdn.net/images/cover/abc/1000x1000-000000-80-0-0.jpg",
        "sha256": "a" * 64,
    }
    assert "image_id" not in _write_choice(service, pin)
    thumbnail = {
        **pin,
        "provider_key": "discogs",
        "image_url": "https://i.discogs.com/abc/rs:fit/g:sm/q:40/h:150/w:150/czM6Ly9.jpeg",
    }
    assert _write_choice(service, thumbnail)["image_id"] == 3
    service.update_settings({"full_auto_reviewed_cover_resolution": "discover_first"})
    assert _write_choice(service, pin)["image_id"] == 3


def test_a_stored_pin_is_resolved_without_a_discovery(library: Library) -> None:
    service = library.service
    store = service._reviewed_cover_store()
    assert store is not None
    data = _jpeg(64)
    url = "https://cdn-images.dzcdn.net/images/cover/abc/1000x1000-000000-80-0-0.jpg"
    stored = store.put(
        validate_artwork_bytes(url=url, content_type="image/jpeg", data=data, final_url=url),
        pins=(),
        provider_key="deezer",
        source_url=url,
    )
    choice = {"provider_key": "deezer", "image_id": 4, "image_url": url, "sha256": stored.sha256}
    candidate = library.seeded.candidate_id

    resolution = service._stored_pin_resolution(library.paths[0], candidate, choice, "deezer")
    assert resolution is not None and resolution.source == "reviewed_cover_store"
    assert resolution.reviewed_sha256 == stored.sha256
    assert (
        service._stored_pin_resolution(
            library.paths[0], candidate, {**choice, "sha256": "b" * 64}, "deezer"
        )
        is None
    )
    service.update_settings({"full_auto_reviewed_cover_resolution": "discover_first"})
    assert service._stored_pin_resolution(library.paths[0], candidate, choice, "deezer") is None


def test_the_stored_larger_rendition_answers_a_store_write(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = library.service
    store = service._reviewed_cover_store()
    assert store is not None
    small, large = _jpeg(64), _jpeg(256)
    url = "https://cdn-images.dzcdn.net/images/cover/abc/250x250-000000-80-0-0.jpg"
    pinned = store.put(
        validate_artwork_bytes(url=url, content_type="image/jpeg", data=small, final_url=url),
        pins=(),
    )
    asked: list[str] = []

    class _Covers:
        def larger_rendition(self, *_args: Any) -> None:
            asked.append("fetched")

    monkeypatch.setattr(service, "_representative_covers", lambda: _Covers())
    candidate: Any = SimpleNamespace(image=SimpleNamespace(provider_key="deezer", image_url=url))
    payload = validate_artwork_bytes(url=url, content_type="image/jpeg", data=small, final_url=url)

    # No rendition stored: fetched once (none larger) and the pinned bytes remembered for it.
    assert (
        service._stored_larger_rendition(store, pinned.sha256, object, candidate, payload) is None
    )
    assert asked == ["fetched"]
    assert (
        service._stored_larger_rendition(store, pinned.sha256, object, candidate, payload) is None
    )
    assert asked == ["fetched"]
    # A stored larger rendition is used as it is.
    other = store.put(
        validate_artwork_bytes(url=url, content_type="image/jpeg", data=large, final_url=url),
        pins=(larger_rendition_pin("c" * 64),),
    )
    found = service._stored_larger_rendition(store, "c" * 64, object, candidate, payload)
    assert found is not None and found.data == large and other.sha256 != pinned.sha256


# ---- the Full Auto tail's deferral ---------------------------------------------------------


def _plex_batch(library: Library, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """Plex in automatic mode with every Plex request replaced: the batch's final lanes
    report the album poster changed, so the batch has a delayed poster re-check to run."""

    service = library.service
    service.update_settings(
        {
            "plex_enabled": True,
            "plex_sync_mode": "automatic",
            "plex_library_key": "1",
            "plex_playlist_carry": False,
        }
    )
    monkeypatch.setattr(service, "_plex_track_watermark", lambda: None)
    # The synthetic seed's bytes are no MPEG audio: the trusted-local integrity audit before Plex
    # would hold them, so it is taken as current.
    monkeypatch.setattr(automation_module, "_full_auto_integrity_audit_is_current", lambda _r: True)

    def lanes(**kwargs: Any) -> dict[str, Any]:
        paths = [str(path) for path in kwargs["stable_paths"]]
        if kwargs.get("scan_watch") is not None:
            kwargs["scan_watch"].lanes_finished_at = automation_module.time.monotonic()
        return {
            "status": "accepted",
            "field_repaired_paths": {"artwork": paths},
            "verification": {
                "items": [
                    {"source_path": path, "status": "synchronized", "differences": {}}
                    for path in paths
                ]
            },
        }

    monkeypatch.setattr(service, "_automatic_plex_after_full_auto", lanes)
    calls: list[dict[str, Any]] = []

    def delayed(**kwargs: Any) -> tuple[Any, Any, dict[str, Any]]:
        calls.append(kwargs)
        return {"status": "converged", "checked_count": 1}, None, {}

    monkeypatch.setattr(service, "_delayed_plex_rechecks", delayed)
    # A reviewed release (the synthetic seed has no fingerprint, so Full Auto writes only a
    # reviewer-approved track).
    service.record_reviewer_decision(
        library.paths[1], kind="candidate", note="The first release.", release_id=RELEASE
    )
    photo = tmp_path / "reviewed.jpg"
    photo.write_bytes(_jpeg(400))
    plan = service.preview_full_auto_batches(
        [library.paths[1]], artwork_choices={str(library.paths[1]): {"image_path": str(photo)}}
    )
    return plan, calls, {str(library.paths[1]): {"image_path": str(photo)}}


def test_a_tranche_batch_leaves_its_delayed_rechecks_to_the_plex_step(
    library: Library, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from beatneat.automation.plex_batch_memory import DEFERRED_PLEX_RECHECKS

    plan, calls, choices = _plex_batch(library, monkeypatch, tmp_path)
    collector = DeferredRechecks(mode="plex_step")
    token = DEFERRED_PLEX_RECHECKS.set(collector)
    try:
        result = library.service.execute_full_auto_batches(
            plan["batches"],
            confirmation_id=plan["confirmation_id"],
            artwork_choices=choices,
            keep_item_details=True,
        )
    finally:
        DEFERRED_PLEX_RECHECKS.reset(token)

    assert calls == []  # nothing slept or re-checked inside the batch
    (item,) = result["items"]
    assert item["artwork_embedded"] is True
    assert item["plex_delayed_recheck_deferred"]["to"] == "plex_step"
    (batch,) = collector.batches
    assert batch.artwork_paths == [str(item.get("target_path") or item["path"])]
    assert batch.verdict_at is not None


def test_outside_a_tranche_the_batch_re_checks_itself(
    library: Library, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plan, calls, choices = _plex_batch(library, monkeypatch, tmp_path)

    result = library.service.execute_full_auto_batches(
        plan["batches"],
        confirmation_id=plan["confirmation_id"],
        artwork_choices=choices,
        keep_item_details=True,
    )

    (call,) = calls
    assert [str(path) for path in call["artwork_paths"]] == [
        str(result["items"][0].get("target_path") or result["items"][0]["path"])
    ]
    assert call["verdict_at"] is not None
    assert "plex_delayed_recheck_deferred" not in result["items"][0]
