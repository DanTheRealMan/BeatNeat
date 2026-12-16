"""Copy-on-stage ID3 writing safety tests."""

from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import (
    APIC,
    COMM,
    ID3,
    LINK,
    POPM,
    TALB,
    TCOM,
    TCON,
    TDRC,
    TIPL,
    TIT2,
    TPE1,
    TPE2,
    TPOS,
    TPUB,
    TRCK,
    TXXX,
    USLT,
)

import beatneat.audio.id3_writer as id3_writer_module
from beatneat.audio.id3_reader import read_id3_metadata
from beatneat.audio.id3_writer import (
    EmbeddedArtwork,
    ID3WriteError,
    ManagedID3Values,
    stage_artwork_copy,
    stage_id3_copy,
)

_PNG = b"\x89PNG\r\n\x1a\n" + b"synthetic-png"


def test_stage_id3_copy_preserves_source_audio_and_unmanaged_frames(tmp_path: Path) -> None:
    source = tmp_path / "source.mp3"
    staged = tmp_path / "staged.mp3"
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Old title"]))
    tags.add(TPE1(encoding=3, text=["Old artist"]))
    tags.add(TPE2(encoding=3, text=["Old album artist"]))
    tags.add(TALB(encoding=3, text=["Old album"]))
    tags.add(TRCK(encoding=3, text=["1/9"]))
    tags.add(TPOS(encoding=3, text=["1/1"]))
    tags.add(TDRC(encoding=3, text=["1999"]))
    tags.add(TCON(encoding=3, text=["Old genre"]))
    tags.add(TCOM(encoding=3, text=["Old composer"]))
    tags.add(TIPL(encoding=3, people=[["producer", "Old producer"]]))
    tags.add(TPUB(encoding=3, text=["Old publisher"]))
    tags.add(TXXX(encoding=3, desc="REPLAYGAIN_TRACK_GAIN", text=["-7.00 dB"]))
    tags.add(COMM(encoding=3, lang="eng", desc="note", text=["Preserve this comment"]))
    tags.add(USLT(encoding=3, lang="eng", desc="lyrics", text="Preserve these lyrics"))
    tags.add(POPM(email="listener@example.invalid", rating=196, count=42))
    tags.add(
        APIC(
            encoding=3,
            mime="image/png",
            type=3,
            desc="front",
            data=b"synthetic-image-bytes",
        )
    )
    tags.save(source, v2_version=4)
    source.write_bytes(source.read_bytes() + b"\xff\xfb\x90\x64" + b"synthetic-audio" * 128)
    source_before = source.read_bytes()
    source_audio = _audio_payload(source)

    stage_id3_copy(
        source,
        staged,
        ManagedID3Values(
            title="New title",
            artist="New artist",
            album_artist="New album artist",
            album="New album",
            track_number=3,
            track_total=12,
            disc_number=2,
            disc_total=3,
            date="2001-04-17",
            genre="New genre",
            composer="New composer",
            producer="New producer",
            publisher="New publisher",
        ),
    )

    assert source.read_bytes() == source_before
    assert _audio_payload(staged) == source_audio
    written = ID3(staged)
    assert written.version == (2, 3, 0)
    assert written.getall("TXXX:REPLAYGAIN_TRACK_GAIN")[0].text == ["-7.00 dB"]
    assert written.getall("COMM:note:eng")[0].text == ["Preserve this comment"]
    assert written.getall("USLT:lyrics:eng")[0].text == "Preserve these lyrics"
    assert written.getall("POPM:listener@example.invalid")[0].rating == 196
    assert written.getall("POPM:listener@example.invalid")[0].count == 42
    assert written.getall("APIC:front")[0].data == b"synthetic-image-bytes"
    assert read_id3_metadata(staged).title == "New title"
    assert read_id3_metadata(staged).artists == ("New artist",)
    assert read_id3_metadata(staged).album_artist == "New album artist"
    assert read_id3_metadata(staged).album == "New album"
    assert read_id3_metadata(staged).track_number == 3
    assert read_id3_metadata(staged).track_total == 12
    assert read_id3_metadata(staged).disc_number == 2
    assert read_id3_metadata(staged).disc_total == 3
    assert read_id3_metadata(staged).date == "2001-04-17"
    assert read_id3_metadata(staged).genre == "New genre"
    assert read_id3_metadata(staged).composer == "New composer"
    assert read_id3_metadata(staged).producer == "New producer"
    assert read_id3_metadata(staged).publisher == "New publisher"


def test_stage_id3_copy_retains_v24_when_unknown_v24_frames_cannot_be_downgraded(
    tmp_path: Path,
) -> None:
    source = tmp_path / "unknown-v24.mp3"
    staged = tmp_path / "staged.mp3"
    tags = ID3()
    unknown_frame = b"XZZZ\x00\x00\x00\x03\x00\x00raw"
    tags.unknown_frames.append(unknown_frame)
    tags._unknown_v2_version = 4
    tags.add(TIT2(encoding=3, text=["Old title"]))
    tags.save(source, v2_version=4)
    source.write_bytes(source.read_bytes() + b"\xff\xfb\x90\x64" + b"synthetic-audio")

    stage_id3_copy(
        source,
        staged,
        ManagedID3Values(
            title="New title",
            artist=None,
            album_artist=None,
            album=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            date=None,
            genre=None,
        ),
    )

    written = ID3(staged)
    assert written.version == (2, 4, 0)
    assert written.unknown_frames == [unknown_frame]
    assert read_id3_metadata(staged).title == "New title"


@pytest.mark.parametrize(
    "overrides",
    (
        {"date": "2001-02-30"},
        {"track_number": 1.5},
        {"title": 123},
    ),
)
def test_managed_id3_values_reject_invalid_runtime_shapes_and_dates(
    overrides: dict[str, Any],
) -> None:
    values: dict[str, Any] = {
        "title": None,
        "artist": None,
        "album_artist": None,
        "album": None,
        "track_number": None,
        "track_total": None,
        "disc_number": None,
        "disc_total": None,
        "date": None,
        "genre": None,
    }

    with pytest.raises((TypeError, ValueError)):
        ManagedID3Values(**(values | overrides))


def test_stage_id3_copy_adds_verified_v23_tags_to_an_untagged_payload(tmp_path: Path) -> None:
    source = tmp_path / "untagged.mp3"
    staged = tmp_path / "staged.mp3"
    source.write_bytes(b"\xff\xfb\x90\x64" + b"synthetic-audio" * 64)
    source_before = source.read_bytes()

    stage_id3_copy(
        source,
        staged,
        ManagedID3Values(
            title="Added title",
            artist="Added artist",
            album_artist=None,
            album=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            date="2026",
            genre=None,
        ),
    )

    assert source.read_bytes() == source_before
    assert _audio_payload(staged) == source_before
    assert ID3(staged).version == (2, 3, 0)
    assert read_id3_metadata(staged).title == "Added title"


def test_stage_id3_copy_never_overwrites_an_existing_destination(tmp_path: Path) -> None:
    source = tmp_path / "source.mp3"
    destination = tmp_path / "existing.mp3"
    source.write_bytes(b"source")
    destination.write_bytes(b"existing")

    with pytest.raises(ID3WriteError, match="already exists"):
        stage_id3_copy(source, destination, _empty_values())

    assert source.read_bytes() == b"source"
    assert destination.read_bytes() == b"existing"


def test_stage_id3_copy_rejects_aac_mislabeled_as_mp3_without_creating_output(
    tmp_path: Path,
) -> None:
    source = tmp_path / "mislabeled.mp3"
    destination = tmp_path / "staged.mp3"
    source.write_bytes(b"\xff\xf1\x50\x80\x00\x1f\xfc" + b"synthetic-aac" * 64)
    before = source.read_bytes()

    with pytest.raises(ID3WriteError, match="MPEG Layer III"):
        stage_id3_copy(source, destination, _empty_values())

    assert source.read_bytes() == before
    assert not destination.exists()


def test_stage_artwork_copy_rejects_aac_mislabeled_as_mp3_without_creating_output(
    tmp_path: Path,
) -> None:
    source = tmp_path / "mislabeled.mp3"
    destination = tmp_path / "staged.mp3"
    source.write_bytes(b"\xff\xf1\x50\x80\x00\x1f\xfc" + b"synthetic-aac" * 64)
    before = source.read_bytes()

    with pytest.raises(ID3WriteError, match="MPEG Layer III"):
        stage_artwork_copy(
            source,
            destination,
            EmbeddedArtwork(data=_PNG, mime_type="image/png", description="Front cover"),
        )

    assert source.read_bytes() == before
    assert not destination.exists()


def test_stage_artwork_copy_replaces_only_embedded_artwork_and_preserves_audio(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.mp3"
    staged = tmp_path / "staged.mp3"
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Preserved title"]))
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="old", data=b"old-art"))
    tags.save(source, v2_version=3)
    source.write_bytes(source.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 64)
    source_before = source.read_bytes()
    audio_before = _audio_payload(source)

    stage_artwork_copy(
        source,
        staged,
        EmbeddedArtwork(data=_PNG, mime_type="image/png", description="Front cover"),
    )

    assert source.read_bytes() == source_before
    assert _audio_payload(staged) == audio_before
    written = ID3(staged)
    assert written.getall("TIT2")[0].text == ["Preserved title"]
    artwork = written.getall("APIC")
    assert len(artwork) == 1
    assert artwork[0].mime == "image/png"
    assert artwork[0].type == 3
    assert artwork[0].data == _PNG


def test_stage_id3_copy_removes_partial_destination_when_payload_verification_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "source.mp3"
    destination = tmp_path / "staged.mp3"
    source.write_bytes(b"\xff\xfb\x90\x64" + b"source-audio")
    digests = iter((b"before", b"after"))
    monkeypatch.setattr(
        "beatneat.audio.id3_writer._audio_payload_digest", lambda _path: next(digests)
    )

    with pytest.raises(ID3WriteError, match="preserve the source audio"):
        stage_id3_copy(source, destination, _empty_values())

    assert source.read_bytes() == b"\xff\xfb\x90\x64" + b"source-audio"
    assert not destination.exists()


def test_stage_id3_copy_converts_malformed_legacy_frame_failures_to_actionable_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source.mp3"
    destination = tmp_path / "staged.mp3"
    source.write_bytes(b"\xff\xfb\x90\x64" + b"synthetic-audio")

    def reject_malformed_frames(_path: Path) -> Any:
        raise TypeError("synthetic malformed legacy frame")

    monkeypatch.setattr(id3_writer_module, "_load_or_create_tags", reject_malformed_frames)

    with pytest.raises(ID3WriteError, match="malformed or unsupported legacy ID3 frames"):
        stage_id3_copy(source, destination, _empty_values())

    assert source.read_bytes() == b"\xff\xfb\x90\x64" + b"synthetic-audio"
    assert not destination.exists()


def test_staged_writes_discard_only_unserializable_legacy_link_frames() -> None:
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Preserved title"]))
    malformed = LINK(frameid="WCOM", url="http://example.invalid", data=b"legacy")
    object.__setattr__(malformed, "frameid", "WCOh")
    tags.add(malformed)

    discarded = id3_writer_module._discard_unserializable_legacy_frames(tags)

    assert discarded == ("LINK:WCOh:http://example.invalid:legacy",)
    assert tags.getall("TIT2")[0].text == ["Preserved title"]
    assert not tags.getall("LINK")


def _empty_values() -> ManagedID3Values:
    return ManagedID3Values(
        title=None,
        artist=None,
        album_artist=None,
        album=None,
        track_number=None,
        track_total=None,
        disc_number=None,
        disc_total=None,
        date=None,
        genre=None,
    )


def _audio_payload(path: Path) -> bytes:
    tags = ID3(path)
    return path.read_bytes()[tags.size :]
