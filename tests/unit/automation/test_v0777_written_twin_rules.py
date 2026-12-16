"""0.7.77: a byte-identical twin's written values are carried only when today's rules accept them.

Example: Full Auto copied reviewer approvals of twins that today's rules refuse (a
Various Artists set for a 1969 single, a hits collection, identity-only approvals without an
album). Research no longer carries such a twin (``written_twin_checks=todays_rules``) and Full Auto
declines one carried before (``written_twin_rule_conflict``). Real ``file_apply`` events on the UAT
sandbox, as in test_v0736_written_twin_full_auto.py.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from tests.unit.automation import test_v0736_written_twin_full_auto as twins

from beatneat.application import uat_seed
from beatneat.application.identification_service import IdentificationService
from beatneat.automation.service import AutomationService
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.identification import WRITTEN_TWIN_PROVIDER


def _identification(service: AutomationService, checks: str) -> IdentificationService:
    return IdentificationService(
        session_factory=service.session_factory,
        acoustid=uat_seed._SyntheticAcoustId(),
        musicbrainz=uat_seed._SyntheticMusicBrainz(),
        now=lambda: datetime.now(UTC),
        written_twin_checks=checks,  # type: ignore[arg-type]
    )


def _write_va_twin(service: AutomationService, seeded: uat_seed.UatSeedResult) -> None:
    """A reviewer's approval of a Various Artists set that research did not propose."""

    approved = service.approve_values(
        seeded.source_path,
        album="Sounds of the Big Screen",
        album_artist="Various Artists",
        date="1997",
        evidence_note="The reviewer chose the compilation.",
    )
    twins._apply(service, seeded.source_path, str(approved["candidate_id"]))


def test_research_does_not_carry_a_twin_todays_rules_refuse(tmp_path: Path) -> None:
    seeded, service = twins._seed(tmp_path, "twin-va-refused")
    try:
        copy = twins._copy(service, seeded, "copy")
        _write_va_twin(service, seeded)

        _identification(service, "todays_rules").identify(copy)
        researched = twins._top_candidate(service, copy)
        assert researched is None or researched.provider != WRITTEN_TWIN_PROVIDER

        _identification(service, "as_written").identify(copy)
        carried = twins._top_candidate(service, copy)
        assert carried is not None and carried.provider == WRITTEN_TWIN_PROVIDER
        assert carried.album == "Sounds of the Big Screen"
    finally:
        service.close()


def test_full_auto_declines_a_carried_twin_todays_rules_refuse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = twins._seed(tmp_path, "twin-va-declined")
    try:
        copy = twins._copy(service, seeded, "copy")
        _write_va_twin(service, seeded)
        # Carried before 0.7.77's checks (or under as_written).
        _identification(service, "as_written").identify(copy)
        twins._enable_full_auto(service, seeded, monkeypatch)
        original = copy.read_bytes()

        item = twins._full_auto(service, copy)["item"]

        assert item["outcome"] == "manual_release_review", item
        classification = item["recovery_classification"]
        assert classification["reason"] == "written_twin_rule_conflict"
        assert [conflict["rule"] for conflict in classification["rule_conflicts"]] == [
            "unproven_various_artists_album"
        ]
        assert copy.read_bytes() == original

        service.update_settings({"written_twin_checks": "as_written"})
        followed = twins._full_auto(service, copy)["item"]
        assert followed["outcome"] == "applied", followed
        assert followed["provider"] == WRITTEN_TWIN_PROVIDER
    finally:
        service.close()


def test_a_twins_featured_album_artist_waits_and_is_written_as_the_primary_artist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """'Zat You, Santa Claus? (#481, a priority row): the twin's album artist "Louis Armstrong
    Feat. The Commanders". Full Auto leaves it for Review; approved there, the copy's write
    carries the primary artist (album_artist_featured_credit = primary_artist)."""

    seeded, service = twins._seed(tmp_path, "twin-featured")
    try:
        copy = twins._copy(service, seeded, "copy")
        approved = service.approve_values(
            seeded.source_path,
            artist="MP3 Cleaner UAT Feat. The Commanders",
            album="Synthetic Single / B-Side",
            album_artist="MP3 Cleaner UAT Feat. The Commanders",
            date="1953",
            evidence_note="As the reviewer wrote it.",
        )
        twins._apply(service, seeded.source_path, str(approved["candidate_id"]))
        _identification(service, "todays_rules").identify(copy)
        twins._enable_full_auto(service, seeded, monkeypatch)
        original = copy.read_bytes()

        item = twins._full_auto(service, copy)["item"]

        assert item["outcome"] == "manual_release_review", item
        classification = item["recovery_classification"]
        assert classification["reason"] == "written_twin_rule_conflict"
        assert [conflict["rule"] for conflict in classification["rule_conflicts"]] == [
            "featured_album_artist"
        ]
        assert copy.read_bytes() == original

        carried = twins._top_candidate(service, copy)
        assert carried is not None and carried.provider == WRITTEN_TWIN_PROVIDER
        record_id = twins._record(service, copy).id
        service.approve(copy, str(carried.id))
        assert twins._apply(service, copy, str(carried.id))
        with service.session_factory() as session:
            record = session.get(InventoryRecordModel, record_id)
            assert record is not None
            target = Path(record.path)
        written = twins.inspect_mp3(target).metadata
        assert written.album == "Synthetic Single / B-Side"
        assert written.album_artist == "MP3 Cleaner UAT"
    finally:
        service.close()
