from __future__ import annotations

import io
import os
import struct
import wave
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from threading import Event

import pytest

from beatneat.application.recognition_preflight import (
    RecognitionCharge,
    RecognitionMatch,
    RecognitionPreflight,
    RecognitionRefused,
)

_CAP = RecognitionCharge("EUR", Decimal("0.025"))
_QUOTE = RecognitionCharge("EUR", Decimal("0.012"))
_MATCH = RecognitionMatch(title="Synthetic track", artist="Synthetic artist")


@pytest.fixture
def track(tmp_path: Path) -> tuple[Path, bytes]:
    source = tmp_path / "synthetic.wav"
    pcm = struct.pack("<16000h", *range(16000))
    with wave.open(str(source), "wb") as writer:
        writer.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        writer.writeframes(pcm)
    return source, pcm


def preflight(track: tuple[Path, bytes]) -> RecognitionPreflight:
    return RecognitionPreflight(track[0], cost_cap=_CAP, max_excerpt_ms=1500)


def test_exact_audition_bytes_become_only_fake_evidence(track: tuple[Path, bytes]) -> None:
    source, pcm = track
    before = source.read_bytes()
    session = preflight(track)
    preview = session.prepare(start_ms=250, length_ms=500, quote=_QUOTE)
    with wave.open(io.BytesIO(preview.excerpt.wav_bytes), "rb") as excerpt:
        assert excerpt.getnframes() == 4000
        assert excerpt.readframes(4000) == pcm[4000:12000]
    approval = session.approve(preview, confirmed=True)
    seen = []

    def recognize(data: bytes) -> RecognitionMatch:
        seen.append(data)
        return _MATCH

    evidence = session.recognize_with_fake(approval, recognize)
    assert seen == [preview.excerpt.wav_bytes]
    assert evidence.clip_sha256 == sha256(seen[0]).hexdigest()
    assert evidence.source == preview.source
    assert evidence.match == _MATCH
    assert evidence.quoted_charge == _QUOTE
    assert source.read_bytes() == before


@pytest.mark.parametrize(
    ("start", "length", "limit"),
    [(0, 2000, 2200), (1250, 800, 1500), (0, 1501, 1500), (-1, 200, 1500)],
)
def test_only_a_bounded_strict_subset_is_eligible(
    track: tuple[Path, bytes], start: int, length: int, limit: int
) -> None:
    session = RecognitionPreflight(track[0], cost_cap=_CAP, max_excerpt_ms=limit)
    with pytest.raises(RecognitionRefused):
        session.prepare(start_ms=start, length_ms=length, quote=_QUOTE)


def test_truncated_audio_claim_cannot_certify_excerpt_is_partial(track: tuple[Path, bytes]) -> None:
    source, _ = track
    source.write_bytes(source.read_bytes()[:8044])
    with pytest.raises(RecognitionRefused):
        preflight(track).prepare(start_ms=0, length_ms=500, quote=_QUOTE)


@pytest.mark.parametrize(
    "quote",
    [RecognitionCharge("EUR", Decimal("0.026")), RecognitionCharge("USD", Decimal("0.001"))],
)
def test_cap_and_currency_match_the_exact_offer(
    track: tuple[Path, bytes], quote: RecognitionCharge
) -> None:
    session = preflight(track)
    with pytest.raises(RecognitionRefused):
        session.prepare(start_ms=0, length_ms=500, quote=quote)


def test_approval_requires_the_displayed_offer_and_cannot_be_replayed(
    track: tuple[Path, bytes],
) -> None:
    session = preflight(track)
    preview = session.prepare(start_ms=100, length_ms=500, quote=_QUOTE)
    with pytest.raises(RecognitionRefused):
        session.approve(replace(preview), confirmed=True)
    with pytest.raises(RecognitionRefused):
        session.approve(preview, confirmed=False)
    preview = session.prepare(start_ms=100, length_ms=500, quote=_QUOTE)
    approval = session.approve(preview, confirmed=True)
    with pytest.raises(RecognitionRefused):
        session.recognize_with_fake(replace(approval), lambda _: pytest.fail("forged approval"))
    session.recognize_with_fake(approval, lambda _: _MATCH)
    with pytest.raises(RecognitionRefused):
        session.recognize_with_fake(approval, lambda _: pytest.fail("replayed approval"))


def test_source_change_with_same_size_and_mtime_refuses_dispatch(track: tuple[Path, bytes]) -> None:
    source, _ = track
    session = preflight(track)
    preview = session.prepare(start_ms=100, length_ms=500, quote=_QUOTE)
    approval = session.approve(preview, confirmed=True)
    original = source.stat()
    changed = source.read_bytes()
    source.write_bytes(changed[:-1] + bytes([changed[-1] ^ 1]))
    os.utime(source, ns=(original.st_atime_ns, original.st_mtime_ns))

    with pytest.raises(RecognitionRefused, match="source changed"):
        session.recognize_with_fake(approval, lambda _: pytest.fail("stale source"))


def test_one_attempt_is_reserved_even_if_the_fake_has_an_uncertain_outcome(
    track: tuple[Path, bytes],
) -> None:
    session = preflight(track)
    preview = session.prepare(start_ms=100, length_ms=500, quote=_QUOTE)
    approval = session.approve(preview, confirmed=True)

    def recognize(_data: bytes) -> RecognitionMatch:
        raise TimeoutError("simulated timeout")

    with pytest.raises(TimeoutError):
        session.recognize_with_fake(approval, recognize)
    with pytest.raises(RecognitionRefused):
        session.recognize_with_fake(approval, lambda _: pytest.fail("retry"))
    with pytest.raises(RecognitionRefused):
        session.prepare(start_ms=300, length_ms=500, quote=_QUOTE)


def test_preparing_another_range_invalidates_the_first_approval(track: tuple[Path, bytes]) -> None:
    session = preflight(track)
    first = session.prepare(start_ms=100, length_ms=500, quote=_QUOTE)
    first_approval = session.approve(first, confirmed=True)
    second = session.prepare(start_ms=500, length_ms=500, quote=_QUOTE)
    with pytest.raises(RecognitionRefused):
        session.recognize_with_fake(first_approval, lambda _: pytest.fail("stale preview"))
    second_approval = session.approve(second, confirmed=True)
    evidence = session.recognize_with_fake(second_approval, lambda _: None)
    assert evidence.match is None
    assert evidence.clip_sha256 == second.excerpt.sha256_hex
    assert evidence.clip_sha256 != first.excerpt.sha256_hex


def test_in_flight_attempt_blocks_a_concurrent_replay(track: tuple[Path, bytes]) -> None:
    session = preflight(track)
    preview = session.prepare(start_ms=100, length_ms=500, quote=_QUOTE)
    approval = session.approve(preview, confirmed=True)
    entered = Event()
    release = Event()

    def recognize(_data: bytes) -> RecognitionMatch:
        entered.set()
        assert release.wait(5)
        return _MATCH

    with ThreadPoolExecutor(max_workers=1) as pool:
        attempt = pool.submit(session.recognize_with_fake, approval, recognize)
        try:
            assert entered.wait(5)
            with pytest.raises(RecognitionRefused):
                session.recognize_with_fake(approval, lambda _: pytest.fail("concurrent replay"))
        finally:
            release.set()
        assert attempt.result(timeout=5).match == _MATCH


def test_audition_omits_unrelated_wav_chunks(track: tuple[Path, bytes]) -> None:
    source, _ = track
    data = bytearray(source.read_bytes() + b"JUNK" + struct.pack("<I", 12) + b"private note")
    struct.pack_into("<I", data, 4, len(data) - 8)
    source.write_bytes(data)

    preview = preflight(track).prepare(start_ms=100, length_ms=500, quote=_QUOTE)
    assert b"private note" not in preview.excerpt.wav_bytes
    assert b"JUNK" not in preview.excerpt.wav_bytes
    assert source.read_bytes() == data


@pytest.mark.parametrize("amount", [Decimal("NaN"), Decimal("Infinity"), Decimal("-0.01")])
def test_nonfinite_or_negative_costs_are_refused(amount: Decimal) -> None:
    with pytest.raises(RecognitionRefused, match="finite, nonnegative"):
        RecognitionCharge("EUR", amount)
