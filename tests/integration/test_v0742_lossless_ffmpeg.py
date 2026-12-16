"""Real ffmpeg conversions of synthetic WAV and SHN files (0.7.42).

Skipped when ffmpeg or ffprobe is not installed. The SHN fixture is written by the test's own
minimal Shorten encoder (``lossless_conversion_support.shorten_bytes``), which ffmpeg's shorten
decoder reads bit-exactly; ffmpeg has no Shorten encoder. Every FLAC is checked independently of
the service: decoded again by ffmpeg and compared with the PCM the test generated.
"""

from __future__ import annotations

import hashlib
import struct
import subprocess  # nosec B404
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.lossless_conversion_support import (
    pcm_frames,
    shorten_bytes,
    wav_bytes,
    write_wav,
)

from beatneat.application.lossless_conversion import (
    ConversionSettings,
    LosslessConversionService,
    RegistrationResult,
)
from beatneat.audio.lossless_codec import (
    FfmpegCodec,
    read_flac_streaminfo,
    read_flac_vorbis_comments,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.lossless_conversion_repository import LosslessConversionEventStore

CODEC = FfmpegCodec()
pytestmark = pytest.mark.skipif(
    not CODEC.availability().available, reason="ffmpeg and ffprobe are required"
)


@pytest.fixture
def service(tmp_path: Path) -> Iterator[LosslessConversionService]:
    engine = create_database(tmp_path / "inventory.sqlite3")
    yield LosslessConversionService(
        store=LosslessConversionEventStore(create_session_factory(engine)),
        codec=CODEC,
        settings=ConversionSettings(
            enabled=True,
            replace_originals=True,
            compression_level=8,
            recovery_directory=tmp_path / "recovery",
        ),
        register=lambda path: RegistrationResult(status="not_inventoried", message="test"),
        retire=lambda _path, _reason: None,
    )
    engine.dispose()


def _decoded(path: Path, codec: str, raw: str) -> bytes:
    ffmpeg = CODEC.availability().ffmpeg
    assert ffmpeg is not None
    completed = subprocess.run(  # nosec B603
        [ffmpeg, "-nostdin", "-v", "error", "-i", str(path), "-c:a", codec, "-f", raw, "-"],
        capture_output=True,
        check=True,
    )
    return completed.stdout


def _convert(service: LosslessConversionService, *paths: Path) -> dict[str, Any]:
    preview = service.preview(list(paths))
    return service.execute(list(paths), confirmation_id=preview["confirmation_id"])


def test_16_and_24_bit_wav_convert_losslessly_with_their_tags(
    service: LosslessConversionService, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    media.mkdir()
    stereo = media / "Green Onions.wav"
    stereo_pcm = write_wav(
        stereo,
        sample_count=44_100,
        info={"INAM": "Green Onions", "IART": "Roy Buchanan", "ITRK": "4/12", "ICRD": "1993"},
    )
    mono = media / "hi-res.WAV"
    mono_pcm = write_wav(mono, sample_count=9_600, channels=1, bits=24)
    originals = {path.name: path.read_bytes() for path in (stereo, mono)}

    result = _convert(service, stereo, mono)

    assert [item["outcome"] for item in result["items"]] == ["converted", "converted"]
    flac = media / "Green Onions.flac"
    assert _decoded(flac, "pcm_s16le", "s16le") == stereo_pcm
    info = read_flac_streaminfo(flac)
    assert (info.bits_per_sample, info.channels, info.total_samples) == (16, 2, 44_100)
    assert info.md5 == hashlib.md5(stereo_pcm).hexdigest()
    comments = dict(read_flac_vorbis_comments(flac))
    assert comments["TITLE"] == "Green Onions" and comments["ARTIST"] == "Roy Buchanan"
    assert (comments["TRACKNUMBER"], comments["TRACKTOTAL"], comments["DATE"]) == (
        "4",
        "12",
        "1993",
    )
    hi_res = media / "hi-res.flac"
    assert _decoded(hi_res, "pcm_s24le", "s24le") == mono_pcm
    assert read_flac_streaminfo(hi_res).bits_per_sample == 24
    for item in result["items"]:
        recovered = Path(item["original_recovery_path"])
        assert recovered.read_bytes() == originals[recovered.name]
    assert sorted(path.name for path in media.iterdir()) == ["Green Onions.flac", "hi-res.flac"]


def test_eight_bit_wav_becomes_exact_16_bit_flac(
    service: LosslessConversionService, tmp_path: Path
) -> None:
    source = tmp_path / "clip.wav"
    pcm = write_wav(source, sample_count=5_000, channels=1, bits=8)

    item = _convert(service, source)["items"][0]

    assert item["outcome"] == "converted"
    flac = tmp_path / "clip.flac"
    assert read_flac_streaminfo(flac).bits_per_sample == 16
    assert _decoded(flac, "pcm_u8", "u8") == pcm


@pytest.mark.parametrize("system", ["ape", "id3"])
def test_shn_attached_tags_travel_but_companions_stay(
    service: LosslessConversionService, tmp_path: Path, system: str
) -> None:
    from mutagen.apev2 import APEv2
    from mutagen.flac import FLAC

    pcm = pcm_frames(sample_count=6000)
    source = tmp_path / "Song.shn"
    source.write_bytes(shorten_bytes(pcm))
    if system == "ape":
        attached = APEv2()
        attached["Title"] = "Evening"
        attached.save(source)
    else:
        with source.open("ab") as stream:
            stream.write(b"TAG" + b"Evening".ljust(30, b"\0") + bytes(94) + b"\xff")
    neighbor = source.with_suffix(".tag")
    neighbor.write_bytes(b"Title=Other")
    plan = service.preview([source])
    item = plan["items"][0]
    assert item["status"] == "ready", item
    assert "title" in item["tags_to_copy"]
    assert neighbor.name in item["sidecars"]
    result = service.execute([source], confirmation_id=plan["confirmation_id"])
    assert result["converted_count"] == 1, result
    target = source.with_suffix(".flac")
    assert FLAC(target)["title"] == ["Evening"]
    assert _decoded(target, "pcm_s16le", "s16le") == pcm
    assert neighbor.read_bytes() == b"Title=Other"


def test_shn_converts_losslessly(service: LosslessConversionService, tmp_path: Path) -> None:
    pcm = pcm_frames(sample_count=6_000, channels=2, bits=16, seed=7)
    source = tmp_path / "gd85-09-03d2t01.shn"
    source.write_bytes(shorten_bytes(pcm))
    (tmp_path / "gd85-09-03.md5").write_text("checksums", encoding="utf-8")
    assert _decoded(source, "pcm_s16le", "s16le") == pcm  # the fixture itself is valid Shorten

    preview = service.preview([source])
    item = service.execute([source], confirmation_id=preview["confirmation_id"])["items"][0]

    assert preview["items"][0]["codec"] == "shorten"
    assert preview["items"][0]["sidecars"] == ["gd85-09-03.md5"]
    assert item["outcome"] == "converted"
    flac = tmp_path / "gd85-09-03d2t01.flac"
    assert _decoded(flac, "pcm_s16le", "s16le") == pcm
    assert read_flac_streaminfo(flac).md5 == hashlib.md5(pcm).hexdigest()
    assert (tmp_path / "gd85-09-03.md5").read_text(encoding="utf-8") == "checksums"


def test_damaged_and_unsupported_sources_are_left_alone(
    service: LosslessConversionService, tmp_path: Path
) -> None:
    garbage = tmp_path / "garbage.wav"
    garbage.write_bytes(b"RIFF\x24\x00\x00\x00WAVEjunk" + bytes(range(256)) * 3)
    broken_shn = tmp_path / "broken.shn"
    broken_shn.write_bytes(shorten_bytes(pcm_frames(sample_count=4_000))[:120])
    floating = tmp_path / "float.wav"
    samples = struct.pack("<" + "f" * 200, *([0.25, -0.25] * 100))
    floating.write_bytes(wav_bytes(samples, channels=2, bits=32, format_tag=3))
    before = {path.name: path.read_bytes() for path in (garbage, broken_shn, floating)}

    preview = service.preview([garbage, broken_shn, floating])
    result = service.execute(
        [garbage, broken_shn, floating], confirmation_id=preview["confirmation_id"]
    )

    statuses = {Path(item["path"]).name: item for item in preview["items"]}
    assert statuses["garbage.wav"]["status"] == "damaged"
    assert statuses["float.wav"]["status"] == "unsupported"
    outcomes = {Path(item["path"]).name: item["outcome"] for item in result["items"]}
    assert outcomes["float.wav"] == "skipped" and outcomes["garbage.wav"] == "skipped"
    assert outcomes["broken.shn"] in {"skipped", "damaged_source"}
    assert {path.name: path.read_bytes() for path in (garbage, broken_shn, floating)} == before
    assert not list(tmp_path.glob("*.flac")) and not list(tmp_path.glob(".*"))


def test_a_corrupted_flac_is_never_promoted(
    service: LosslessConversionService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "Song.wav"
    write_wav(source, sample_count=20_000)
    original = source.read_bytes()
    encode = CODEC.encode_flac

    def encode_then_corrupt(source_path: Path, destination: Path, **kwargs: Any) -> Any:
        digest = encode(source_path, destination, **kwargs)
        data = bytearray(destination.read_bytes())
        data[-200] ^= 0xFF  # a bit flip inside the last audio frame
        destination.write_bytes(bytes(data))
        return digest

    monkeypatch.setattr(CODEC, "encode_flac", encode_then_corrupt)
    item = _convert(service, source)["items"][0]

    assert item["outcome"] == "verification_failed"
    assert source.read_bytes() == original
    assert not (tmp_path / "Song.flac").exists()
    assert not list(tmp_path.glob(".Song.*"))
