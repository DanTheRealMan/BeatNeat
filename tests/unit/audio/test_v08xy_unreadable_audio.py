"""Why a file's audio cannot be read (0.8.x, unreleased; part Y3), on synthetic files.

Example: 61 files stayed unreadable after a retry: 24 WMA files with Windows Media
DRM, 7 MP3s whose audio is all zeros, about 22 MP3s with text, a program, a database or unknown
bytes behind their tags, the rest mostly undecodable. Each kind gets plain words, and the
integrity audit no longer rates such a file Pass.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TIT2, TPE1

from beatneat.application.audio_integrity import (
    AUDIT_VERSION,
    audit_version_current,
    inspect_audio_integrity,
)
from beatneat.audio import unreadable_audio as ua
from beatneat.audio.synthetic_media import asf_bytes, mp4_aac_bytes, mpeg_frames
from beatneat.db.repositories import InventoryRecord
from beatneat.domain import unreadable_audio as words
from beatneat.domain.pipeline import (
    FingerprintState,
    IdentificationState,
    MetadataState,
    ProviderLookupState,
    ReviewState,
)
from beatneat.domain.source_damage import classify_source_integrity


def _tagged(path: Path, body: bytes) -> Path:
    path.write_bytes(b"")
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Song A"]))
    tags.add(TPE1(encoding=3, text=["Your Artist"]))
    tags.save(path, v2_version=3)
    with path.open("ab") as stream:
        stream.write(body)
    return path


def _audio_frames(frames: int = 200) -> bytes:
    """Frames with something in their bodies (real audio is never all zero)."""

    data = bytearray(mpeg_frames(layer=3, frames=frames, kbps=128))
    for offset in range(0, len(data), 417):
        data[offset + 40 : offset + 48] = b"\x5a\xa5\x5a\xa5\x11\x22\x33\x44"
    return bytes(data)


def test_drm_protected_wma_and_mp4(tmp_path: Path) -> None:
    wma = tmp_path / "Your Artist - Song A.wma"
    wma.write_bytes(asf_bytes(drm=True))
    plain = tmp_path / "Your Artist - Song B.wma"
    plain.write_bytes(asf_bytes())
    m4a = tmp_path / "Your Artist - Song C.m4a"
    m4a.write_bytes(mp4_aac_bytes().replace(b"mp4a", b"drms"))

    assert ua.sniff_unreadable(wma).kind == "drm_protected"
    assert ua.sniff_unreadable(plain).kind is None
    assert ua.sniff_unreadable(m4a).kind == "drm_protected"
    m4p = tmp_path / "Your Artist - Song D.m4p"
    m4p.write_bytes(mp4_aac_bytes())
    assert ua.sniff_unreadable(m4p).kind == "drm_protected"


def test_all_zero_frames_and_not_audio_behind_the_tags(tmp_path: Path) -> None:
    zeros = _tagged(tmp_path / "zeros.mp3", mpeg_frames(layer=3, frames=200, kbps=128))
    text = _tagged(tmp_path / "text.mp3", b"[Device Settings]\r\nName=Recorder\r\n" * 40)
    program = _tagged(tmp_path / "program.mp3", b"MZ\x90\x00\x03\x00" + bytes(range(256)) * 8)
    database = _tagged(
        tmp_path / "database.mp3", b"\x00\x01\x00\x00Standard Jet DB\x00" + b"\x10" * 2000
    )
    unknown = _tagged(tmp_path / "unknown.mp3", bytes((index * 7) % 250 for index in range(4000)))
    audio = _tagged(tmp_path / "audio.mp3", _audio_frames())

    assert ua.sniff_unreadable(zeros).kind == "audio_all_zero"
    assert ua.sniff_unreadable(text) == ua.SniffResult("not_audio", "text")
    assert ua.sniff_unreadable(program) == ua.SniffResult("not_audio", "program")
    assert ua.sniff_unreadable(database) == ua.SniffResult("not_audio", "database")
    assert ua.sniff_unreadable(unknown) == ua.SniffResult("not_audio", "unknown")
    assert ua.sniff_unreadable(audio).kind is None and ua.sniff_unreadable(audio).frames


def test_classify_failure_uses_the_decode(tmp_path: Path) -> None:
    audio = _tagged(tmp_path / "audio.mp3", _audio_frames())

    def decoder(seconds: float, *, silent: bool = False, error: str = "") -> object:
        return lambda _path: ua.DecodeFacts(seconds=seconds, silent=silent, error=error)

    silent = ua.classify_failure(audio, duration_seconds=200, decoder=decoder(200, silent=True))
    assert silent.kind == "audio_all_zero"
    mostly = ua.classify_failure(audio, duration_seconds=200, decoder=decoder(40))
    assert (mostly.kind, mostly.decoded_share) == ("mostly_undecodable", 0.2)
    damaged = ua.classify_failure(audio, duration_seconds=200, decoder=decoder(190))
    assert (damaged.kind, damaged.decoded_share) == ("damaged_frames", 0.95)
    # Without ffmpeg the bytes and fpcalc's words decide alone.
    assert ua.classify_failure(audio, duration_seconds=200).kind == "damaged_frames"
    missing = ua.classify_failure(tmp_path / "gone.mp3", duration_seconds=10)
    assert missing.kind == "damaged_frames"


def test_plain_words_never_show_a_code() -> None:
    for kind in words.UNREADABLE_KINDS:
        text = words.kind_text(kind)
        assert text and "_" not in text and kind not in text
        assert words.kind_label(kind)
    assert words.KIND_TEXT["drm_protected"].startswith(
        "Copy-protected (DRM) \N{EM DASH} BeatNeat cannot read it."
    )
    assert words.kind_text("audio_all_zero").startswith("The audio is all zeros: nothing to play.")
    assert "only 30 %" in words.kind_text("mostly_undecodable", 0.3)
    assert words.kind_text(None) == ""


def _record(path: Path, **facts: object) -> InventoryRecord:
    stat = path.stat()
    values: dict[str, object] = {
        "id": 1,
        "path": path,
        "filename": path.name,
        "size_bytes": stat.st_size,
        "modified_time_ns": stat.st_mtime_ns,
        "status": "ok",
        "error_message": None,
        "metadata_inspection_version": 4,
        "title": "Song A",
        "artist": "Your Artist",
        "album": None,
        "album_artist": None,
        "track_number": None,
        "track_total": None,
        "disc_number": None,
        "disc_total": None,
        "year": None,
        "date": None,
        "genre": None,
        "composer": None,
        "producer": None,
        "publisher": None,
        "artwork_count": 0,
        "duration_seconds": 5.2,
        "bitrate": 128_000,
        "sample_rate": 44_100,
        "channels": 2,
        "audio_integrity_state": "not_checked",
        "audio_integrity_summary": None,
        "audio_integrity_findings": None,
        "audio_integrity_version": None,
        "audio_integrity_checked_at": None,
        "metadata_state": MetadataState.READ,
        "fingerprint_state": FingerprintState.FAILED,
        "fingerprint": None,
        "current_fingerprint_id": None,
        "fingerprint_duration_seconds": None,
        "fingerprinted_at": None,
        "provider_lookup_state": ProviderLookupState.NOT_STARTED,
        "identification_state": IdentificationState.BLOCKED,
        "confidence_score": None,
        "review_state": ReviewState.NOT_READY,
        "unresolved_reason": "ERROR: Not enough audio data",
        "candidate_count": 0,
        "identified_at": None,
    }
    values.update(facts)
    return InventoryRecord(**values)  # type: ignore[arg-type]


def test_the_audit_never_rates_unreadable_files_pass(tmp_path: Path) -> None:
    wma = tmp_path / "Your Artist - Song A.wma"
    wma.write_bytes(asf_bytes(drm=True))
    drm = inspect_audio_integrity(_record(wma))
    codes = {finding.code for finding in drm.findings}
    assert "drm_protected" in codes and drm.state == "fail"

    text = _tagged(tmp_path / "text.mp3", b"[Device Settings]\r\nName=Recorder\r\n" * 40)
    not_audio = inspect_audio_integrity(_record(text))
    assert "not_audio" in {finding.code for finding in not_audio.findings}

    # Frames whose bodies are zero: judged by the fingerprint attempt's recorded kind.
    zeros = _tagged(tmp_path / "zeros.mp3", mpeg_frames(layer=3, frames=200, kbps=128))
    unrecorded = inspect_audio_integrity(_record(zeros, fingerprint_state=FingerprintState.READY))
    assert "audio_all_zero" not in {finding.code for finding in unrecorded.findings}
    recorded = inspect_audio_integrity(_record(zeros, fingerprint_failure_kind="audio_all_zero"))
    assert recorded.state == "fail"
    assert "audio_all_zero" in {finding.code for finding in recorded.findings}

    audio = _tagged(tmp_path / "audio.mp3", _audio_frames())
    mostly = inspect_audio_integrity(
        _record(audio, fingerprint_failure_kind="mostly_undecodable", fingerprint_decoded_share=0.3)
    )
    finding = next(item for item in mostly.findings if item.code == "mostly_undecodable")
    assert finding.severity == "fail" and "only 30 %" in finding.summary
    # Each is a damaged source (review.damaged_sources lists it) with plain words.
    for result in (drm, not_audio, recorded, mostly):
        damage = classify_source_integrity(
            result.state,
            [
                {"code": item.code, "severity": item.severity, "summary": item.summary}
                for item in result.findings
            ],
        )
        assert damage.damaged
        assert not any("_" in line and " " not in line for line in damage.findings)


def test_an_older_audit_is_not_current_once_a_failure_kind_is_recorded() -> None:
    findings = '[{"code":"low_bitrate","severity":"attention","summary":"x"}]'
    assert audit_version_current(AUDIT_VERSION, None, findings=findings)
    assert not audit_version_current(
        AUDIT_VERSION, None, findings=findings, fingerprint_failure_kind="drm_protected"
    )
    with_kind = '[{"code":"drm_protected","severity":"fail","summary":"x"}]'
    assert audit_version_current(
        AUDIT_VERSION, None, findings=with_kind, fingerprint_failure_kind="drm_protected"
    )
    # damaged_frames has no finding of its own; a v8 audit that reported no MPEG header is
    # judged again (not audio).
    assert audit_version_current(
        "media-structural-v8", None, findings=findings, fingerprint_failure_kind="damaged_frames"
    )
    missing = '[{"code":"mpeg_header_missing","severity":"fail","summary":"x"}]'
    assert not audit_version_current("media-structural-v8", None, findings=missing)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")
def test_decode_facts_counts_silence_with_ffmpeg(tmp_path: Path) -> None:
    zeros = _tagged(tmp_path / "zeros.mp3", mpeg_frames(layer=3, frames=200, kbps=128))
    facts = ua.decode_facts(zeros, str(shutil.which("ffmpeg")))
    assert facts.seconds > 4 and facts.silent
