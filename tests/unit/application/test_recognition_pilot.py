from __future__ import annotations

import io
import os
import wave
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import select, text

from beatneat.application import recognition_preflight
from beatneat.application.recognition_preflight import RecognitionRefused
from beatneat.application.recognition_runtime import desktop_recognition_pilot
from beatneat.audio.recognition_excerpt import pcm_wav_excerpt
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.recognition_repository import RecognitionRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.db.writer_lease import WriterLeaseUnavailableError
from beatneat.domain.pipeline import IdentificationState
from beatneat.providers.audd_prepaid import AudDMatch, AudDPrepaidReply

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from beatneat.db.engine import SessionFactory


@pytest.fixture
def indexed(tmp_path: Path) -> Iterator[tuple[Path, SessionFactory]]:
    source = tmp_path / "synthetic.wav"
    with wave.open(str(source), "wb") as writer:
        writer.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        writer.writeframes(b"\x01\x00" * 16_000)
    engine = create_database(tmp_path / "inventory.sqlite3")
    sessions = create_session_factory(engine)
    with sessions.begin() as session:
        metadata = source.stat()
        InventoryRepository(session).upsert_discovered_file(
            path=source,
            size_bytes=metadata.st_size,
            modified_time_ns=metadata.st_mtime_ns,
            status="ok",
        )
        record = session.scalar(select(InventoryRecordModel))
        assert record is not None
        record.identification_state = IdentificationState.UNRESOLVED.value
    yield source, sessions
    engine.dispose()


def _pilot(
    sessions: SessionFactory,
    make_submission: Callable[[bytes], Callable[[], AudDPrepaidReply]],
    *,
    allowed: Callable[[], bool] = lambda: True,
    opt_in: Callable[[], bool] = lambda: True,
    network_enabled: Callable[[], bool] = lambda: True,
    pricing: Callable[[], recognition_preflight.RecognitionPricing] = lambda: (
        recognition_preflight.RecognitionPricing.from_settings(
            invoice_microunits=None, limit_microunits=20_000
        )
    ),
) -> recognition_preflight.RecognitionPilot:
    return recognition_preflight.RecognitionPilot(
        sessions,
        consent_enabled=opt_in,
        network_enabled=network_enabled,
        writer_allowed=allowed,
        pricing=pricing,
        decoder=lambda data, suffix, start, length: pcm_wav_excerpt(
            data, start_ms=start, length_ms=length
        ),
        make_submission=make_submission,
    )


def _offer(
    pilot: recognition_preflight.RecognitionPilot, source: Path
) -> recognition_preflight.PilotOffer:
    return pilot.prepare(source, start_ms=0, length_ms=1000)


def test_reservation_commits_before_only_the_exact_clip_is_sent_and_evidence_is_read_only(
    indexed: tuple[Path, SessionFactory],
) -> None:
    source, sessions = indexed
    sent = []

    def submission(clip: bytes) -> Callable[[], AudDPrepaidReply]:
        def dispatch() -> AudDPrepaidReply:
            with sessions() as other_session:
                committed = other_session.execute(
                    text("SELECT clip_sha256, cost_microunits FROM track_recognition_attempts")
                ).one()
            assert committed.clip_sha256 == offer.preview.excerpt.sha256_hex
            assert committed.cost_microunits == 5000
            sent.append(clip)
            return AudDPrepaidReply("matched", True, AudDMatch("Song", "Artist"))

        return dispatch

    pilot = _pilot(sessions, submission)
    offer = _offer(pilot, source)
    assert not sent
    result = pilot.submit(offer, auditioned_and_approved=True)
    assert sent == [offer.preview.excerpt.wav_bytes]
    assert result["provider"] == "AudD"
    assert result["title"] == "Song" and result["artist"] == "Artist"
    assert result["charged"] is True
    assert result["state"] == "matched"
    assert result == _pilot(sessions, submission).read_evidence(source)
    with sessions() as session:
        row = session.scalar(select(InventoryRecordModel))
        assert row is not None
        assert row.identification_state == IdentificationState.UNRESOLVED.value
        assert row.candidate_count == 0
        assert row.title is None and row.artist is None
    assert len(source.read_bytes()) > len(sent[0])
    with wave.open(io.BytesIO(sent[0]), "rb") as evidence:
        assert evidence.getnframes() == 8000


def test_uncertain_outcome_and_competing_process_offers_cannot_retry(
    indexed: tuple[Path, SessionFactory],
) -> None:
    source, sessions = indexed
    sent = []

    def submit(clip: bytes) -> AudDPrepaidReply:
        sent.append(clip)
        return AudDPrepaidReply("unavailable", None)

    first = _pilot(sessions, lambda clip: lambda: submit(clip))
    second = _pilot(sessions, lambda clip: lambda: submit(clip))
    offers = [(first, _offer(first, source)), (second, _offer(second, source))]

    def run(
        value: tuple[recognition_preflight.RecognitionPilot, recognition_preflight.PilotOffer],
    ) -> str:
        pilot, offer = value
        try:
            return str(pilot.submit(offer, auditioned_and_approved=True)["state"])
        except RecognitionRefused:
            return "denied"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(run, offers)) == ["denied", "unavailable"]
    assert len(sent) == 1
    with pytest.raises(RecognitionRefused, match="used its recognition attempt"):
        _offer(_pilot(sessions, lambda _: pytest.fail("unexpected credential lookup")), source)


def test_opt_in_rights_writer_and_current_identity_gate_dispatch(
    indexed: tuple[Path, SessionFactory],
) -> None:
    source, sessions = indexed
    enabled = False
    may_write = True
    pilot = _pilot(
        sessions,
        lambda _: pytest.fail("unsafe request reached the provider boundary"),
        allowed=lambda: may_write,
        opt_in=lambda: enabled,
    )
    with pytest.raises(RecognitionRefused, match="off"):
        _offer(pilot, source)
    enabled = True
    offer = _offer(pilot, source)
    with pytest.raises(RecognitionRefused, match="approval"):
        pilot.submit(offer, auditioned_and_approved=False)
    offer = _offer(pilot, source)
    may_write = False
    with pytest.raises(RecognitionRefused, match="writer"):
        pilot.submit(offer, auditioned_and_approved=True)
    may_write = True
    offer = _offer(pilot, source)
    stat = source.stat()
    original = source.read_bytes()
    source.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
    os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    with pytest.raises(RecognitionRefused, match="source changed"):
        pilot.submit(offer, auditioned_and_approved=True)
    assert pilot.read_evidence(source) is None


def test_current_candidates_prevent_pilot_dispatch(
    indexed: tuple[Path, SessionFactory],
) -> None:
    source, sessions = indexed
    pilot = _pilot(sessions, lambda _: pytest.fail("an identified track reached the provider"))
    offer = _offer(pilot, source)
    with sessions.begin() as session:
        row = session.scalar(select(InventoryRecordModel))
        assert row is not None
        row.identification_state = IdentificationState.IDENTIFIED.value
        row.candidate_count = 1
    with pytest.raises(RecognitionRefused, match="unidentified"):
        pilot.submit(offer, auditioned_and_approved=True)


def test_overall_cap_refuses_at_zero_and_cannot_be_overspent_by_two_previews(
    indexed: tuple[Path, SessionFactory],
) -> None:
    first_path, sessions = indexed
    second_path = first_path.with_name("another-synthetic.wav")
    data = first_path.read_bytes()
    second_path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    with sessions.begin() as session:
        metadata = second_path.stat()
        second = InventoryRepository(session).upsert_discovered_file(
            path=second_path,
            size_bytes=metadata.st_size,
            modified_time_ns=metadata.st_mtime_ns,
            status="ok",
        )
        model = session.get(InventoryRecordModel, second.id)
        assert model is not None
        model.identification_state = IdentificationState.UNRESOLVED.value

    sent = []
    budget = 0

    def pricing() -> recognition_preflight.RecognitionPricing:
        return recognition_preflight.RecognitionPricing.from_settings(
            invoice_microunits=None, limit_microunits=budget
        )

    def dispatch(clip: bytes) -> AudDPrepaidReply:
        sent.append(clip)
        return AudDPrepaidReply("unavailable", None)

    pilot = _pilot(sessions, lambda clip: lambda: dispatch(clip), pricing=pricing)
    with pytest.raises(RecognitionRefused, match="Spending limit"):
        _offer(pilot, first_path)
    budget = 5000
    first = _offer(pilot, first_path)
    second = _offer(pilot, second_path)
    assert first.pricing.quote_microunits == 5000
    assert first.pricing.quote_date == "2026-11-27"
    assert first.pricing.quote_source.startswith("https://")
    assert first.pricing.limit_microunits == 5000
    assert first.remaining_microunits == 5000

    def submit(offer: recognition_preflight.PilotOffer) -> str:
        try:
            return str(pilot.submit(offer, auditioned_and_approved=True)["state"])
        except RecognitionRefused as error:
            assert "Spending limit" in str(error)
            return "budget"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(submit, [first, second])) == ["budget", "unavailable"]
    assert len(sent) == 1


def test_invoice_override_and_pricing_edits_invalidate_a_saved_offer(
    indexed: tuple[Path, SessionFactory],
) -> None:
    source, sessions = indexed
    invoice = 4000

    def pricing() -> recognition_preflight.RecognitionPricing:
        return recognition_preflight.RecognitionPricing.from_settings(
            invoice_microunits=invoice, limit_microunits=10_000
        )

    pilot = _pilot(sessions, lambda _: pytest.fail("stale price reached AudD"), pricing=pricing)
    offer = _offer(pilot, source)
    assert offer.pricing.quote_microunits == 4000
    assert offer.pricing.quote_date is None
    assert offer.preview.quote.amount == Decimal("0.004")
    invoice = 6000
    with pytest.raises(RecognitionRefused, match="quote or spending limit changed"):
        pilot.submit(offer, auditioned_and_approved=True)


def test_disabled_network_privacy_blocks_audd_before_preparing_audio(
    indexed: tuple[Path, SessionFactory],
) -> None:
    source, sessions = indexed
    with sessions.begin() as session:
        UserSettingsRepository(session).save(
            UserSettings(
                commercial_recognition="on",
                commercial_recognition_spending_limit_microunits=5000,
                online_lookup_enabled=False,
            )
        )
    pilot = desktop_recognition_pilot(
        sessions, cache_dir=source.parent, writer_allowed=lambda: True
    )
    with pytest.raises(RecognitionRefused, match="Network privacy"):
        _offer(pilot, source)


@pytest.mark.parametrize("change", ["price", "privacy", "writer"])
def test_refusal_after_reservation_records_no_charge_and_uses_the_attempt(
    indexed: tuple[Path, SessionFactory], monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    source, sessions = indexed
    invoice = 4000
    network_available = True
    writer_available = True
    reserve = RecognitionRepository.reserve

    def change_after_reservation(repository, *args, **kwargs):
        nonlocal invoice, network_available, writer_available
        reserved = reserve(repository, *args, **kwargs)
        if change == "price":
            invoice = 5000
        elif change == "privacy":
            network_available = False
        else:
            writer_available = False
        return reserved

    def dispatch() -> AudDPrepaidReply:
        pytest.fail("policy changed before dispatch")

    monkeypatch.setattr(RecognitionRepository, "reserve", change_after_reservation)
    if change == "writer":

        def reject_outcome(*_args, **_kwargs):
            raise WriterLeaseUnavailableError("Synthetic writer changed")

        monkeypatch.setattr(RecognitionRepository, "record_result", reject_outcome)
    pilot = _pilot(
        sessions,
        lambda _clip: dispatch,
        network_enabled=lambda: network_available,
        allowed=lambda: writer_available,
        pricing=lambda: recognition_preflight.RecognitionPricing.from_settings(
            invoice_microunits=invoice, limit_microunits=5000
        ),
    )
    offer = _offer(pilot, source)
    with pytest.raises(
        RecognitionRefused, match=r"No audio was sent.*one attempt is used"
    ) as error:
        pilot.submit(offer, auditioned_and_approved=True)
    reason = {"price": "price or limit changed", "privacy": "Network privacy", "writer": "writer"}
    assert reason[change] in str(error.value)

    evidence = pilot.read_evidence(source)
    assert evidence is not None
    assert evidence["state"] == "unavailable"
    assert evidence["charged"] is (None if change == "writer" else False)
    with sessions() as session:
        expected = 4000 if change == "writer" else 0
        assert RecognitionRepository(session).held_spending_microunits() == expected
    if change == "writer":
        assert "reserved charge could not be released" in str(error.value)
    network_available = True
    writer_available = True
    with pytest.raises(RecognitionRefused, match="used its recognition attempt"):
        _offer(pilot, source)


def test_copied_source_on_a_new_row_cannot_use_a_second_attempt(
    indexed: tuple[Path, SessionFactory],
) -> None:
    source, sessions = indexed
    pilot = _pilot(sessions, lambda _clip: lambda: AudDPrepaidReply("no_match", True))
    pilot.submit(_offer(pilot, source), auditioned_and_approved=True)
    copy = source.with_name("reindexed.wav")
    copy.write_bytes(source.read_bytes())
    with sessions.begin() as session:
        metadata = copy.stat()
        InventoryRepository(session).upsert_discovered_file(
            path=copy,
            size_bytes=metadata.st_size,
            modified_time_ns=metadata.st_mtime_ns,
            status="ok",
        )
        appended = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(copy))
        )
        assert appended is not None
        appended.identification_state = IdentificationState.UNRESOLVED.value

    with pytest.raises(RecognitionRefused, match="used its recognition attempt"):
        _offer(pilot, copy)


def test_source_over_snapshot_bound_explains_audition_limit(
    indexed: tuple[Path, SessionFactory], monkeypatch: pytest.MonkeyPatch
) -> None:
    source, sessions = indexed
    monkeypatch.setattr(recognition_preflight, "_MAX_SOURCE_BYTES", source.stat().st_size - 1)
    pilot = _pilot(sessions, lambda _clip: pytest.fail("the file is too large to audition"))
    with pytest.raises(RecognitionRefused, match="Tracks over 64 MiB"):
        _offer(pilot, source)


def test_monthly_ceiling_is_rechecked_before_reserving_an_approved_clip(indexed):
    from beatneat.config import UserSettings
    from beatneat.db.settings_repository import UserSettingsRepository

    source, sessions = indexed
    pilot = _pilot(sessions, lambda _: lambda: pytest.fail("unexpected charge"))
    offer = _offer(pilot, source)
    with sessions.begin() as session:
        UserSettingsRepository(session).save(UserSettings(ai_evidence_monthly_ceiling_usd=0.0))
    with pytest.raises(recognition_preflight.RecognitionRefused, match="combined"):
        pilot.submit(offer, auditioned_and_approved=True)
    with pytest.raises(recognition_preflight.RecognitionRefused, match="combined"):
        _offer(pilot, source)
    with sessions() as session:
        assert (
            session.execute(text("SELECT count(*) FROM track_recognition_attempts")).scalar() == 0
        )


def test_uncertain_charge_counts_this_month_and_stays_held_next_year(indexed):
    from datetime import UTC, datetime

    from beatneat.application.ai_evidence_runs import spend_summary
    from beatneat.config import UserSettings

    source, sessions = indexed
    pilot = _pilot(sessions, lambda _: lambda: AudDPrepaidReply("unavailable", None))
    pilot.submit(_offer(pilot, source), auditioned_and_approved=True)
    settings = UserSettings(ai_evidence_monthly_ceiling_usd=1.0)
    summary = spend_summary(sessions, settings)
    assert summary["combined"]["month_left_usd"] == 0.995
    later = spend_summary(sessions, settings, now=lambda: datetime(2099, 1, 1, tzinfo=UTC))
    assert later["combined"]["month_left_usd"] == 1.0
    assert later["audd"]["held_usd"] == 0.005
