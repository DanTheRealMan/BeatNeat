"""Read-only ID3 metadata behavior tests."""

import base64
from pathlib import Path

from mutagen.id3 import APIC, ID3, TALB, TCOM, TCON, TDRC, TIPL, TIT2, TPE1, TPE2, TPOS, TPUB, TRCK

from beatneat.audio.id3_reader import (
    inspect_mp3,
    read_embedded_front_cover,
    read_id3_metadata,
)

_ONE_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def test_reads_core_id3_fields_and_track_totals(tmp_path: Path) -> None:
    """Common ID3 frames are normalized into the application's domain model."""
    path = tmp_path / "tagged.mp3"
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Signal Path"]))
    tags.add(TPE1(encoding=3, text=["The Oscillators"]))
    tags.add(TPE2(encoding=3, text=["Various Engineers"]))
    tags.add(TALB(encoding=3, text=["Bench Tests"]))
    tags.add(TRCK(encoding=3, text=["3/12"]))
    tags.add(TPOS(encoding=3, text=["2/3"]))
    tags.save(path)

    metadata = read_id3_metadata(path)

    assert metadata.title == "Signal Path"
    assert metadata.artists == ("The Oscillators",)
    assert metadata.album_artist == "Various Engineers"
    assert metadata.album == "Bench Tests"
    assert (metadata.track_number, metadata.track_total) == (3, 12)
    assert (metadata.disc_number, metadata.disc_total) == (2, 3)


def test_reads_dates_genre_and_artwork_count(tmp_path: Path) -> None:
    """Inspection normalizes common review fields beyond the basic title tuple."""
    path = tmp_path / "tagged.mp3"
    tags = ID3()
    tags.add(TDRC(encoding=3, text=["1997-04-22"]))
    tags.add(TCON(encoding=3, text=["Trip-Hop"]))
    tags.add(APIC(encoding=3, mime="image/png", type=3, desc="front", data=b"one"))
    tags.add(APIC(encoding=3, mime="image/jpeg", type=4, desc="back", data=b"two"))
    tags.save(path)

    result = inspect_mp3(path)

    assert result.status == "ok"
    assert result.to_record()["artwork_count"] == 2
    assert result.metadata.date == "1997-04-22"
    assert result.metadata.year == 1997
    assert result.metadata.genre == "Trip-Hop"
    assert result.metadata.artwork_count == 2


def test_inspection_record_persists_researched_credit_tags(tmp_path: Path) -> None:
    path = tmp_path / "credits.mp3"
    tags = ID3()
    tags.add(TCOM(encoding=3, text=["Existing Composer"]))
    tags.add(TIPL(encoding=3, people=[["producer", "Existing Producer"]]))
    tags.add(TPUB(encoding=3, text=["Existing Publisher"]))
    tags.save(path)

    record = inspect_mp3(path).to_record()

    assert record["composer"] == "Existing Composer"
    assert record["producer"] == "Existing Producer"
    assert record["publisher"] == "Existing Publisher"


def test_current_artwork_preview_prefers_a_bounded_front_cover(tmp_path: Path) -> None:
    path = tmp_path / "artwork.mp3"
    tags = ID3()
    tags.add(APIC(encoding=3, mime="image/jpeg", type=4, desc="Back", data=b"\xff\xd8\xffback"))
    tags.add(
        APIC(
            encoding=3,
            mime="image/png",
            type=3,
            desc="Front",
            data=_ONE_PIXEL_PNG,
        )
    )
    tags.save(path)

    preview = read_embedded_front_cover(path)

    assert preview is not None
    assert preview.data == _ONE_PIXEL_PNG
    assert preview.mime_type == "image/png"
    assert preview.description == "Front"


def test_malformed_track_and_disc_values_do_not_raise(tmp_path: Path) -> None:
    """Malformed numeric fields are treated as missing data, not scan-stopping errors."""
    path = tmp_path / "malformed.mp3"
    tags = ID3()
    tags.add(TRCK(encoding=3, text=["side-a/eleven"]))
    tags.add(TPOS(encoding=3, text=["2/not-many"]))
    tags.save(path)

    metadata = read_id3_metadata(path)

    assert (metadata.track_number, metadata.track_total) == (None, None)
    assert (metadata.disc_number, metadata.disc_total) == (2, None)


def test_out_of_range_track_and_disc_values_are_normalized_as_unknown(tmp_path: Path) -> None:
    """Legacy zero and oversized positions cannot escape into strict write manifests."""
    path = tmp_path / "legacy-positions.mp3"
    tags = ID3()
    tags.add(TRCK(encoding=3, text=["0/12"]))
    tags.add(TPOS(encoding=3, text=["10000/10001"]))
    tags.save(path)

    metadata = read_id3_metadata(path)

    assert (metadata.track_number, metadata.track_total) == (None, None)
    assert (metadata.disc_number, metadata.disc_total) == (None, None)


def test_position_total_earlier_than_number_is_omitted(tmp_path: Path) -> None:
    """A valid position survives even when its impossible total must be discarded."""
    path = tmp_path / "legacy-total.mp3"
    tags = ID3()
    tags.add(TRCK(encoding=3, text=["3/2"]))
    tags.save(path)

    metadata = read_id3_metadata(path)

    assert (metadata.track_number, metadata.track_total) == (3, None)


def test_missing_id3_header_is_a_non_error_inspection_state(tmp_path: Path) -> None:
    """MP3 files without tags can still be inventoried for later review."""
    path = tmp_path / "untagged.mp3"
    path.write_bytes(b"not an id3 tag")

    result = inspect_mp3(path)

    assert result.status == "no_id3"
    assert result.error_message is None
    assert result.metadata.title is None


def test_corrupt_id3_is_returned_as_error_without_raising(tmp_path: Path) -> None:
    """Malformed tag payloads are recorded as file errors instead of aborting a scan."""
    path = tmp_path / "corrupt.mp3"
    path.write_bytes(b"ID3\x04\x00\x00\x00\x00\x00\x7ftruncated")

    result = inspect_mp3(path)

    assert result.status == "error"
    assert result.error_message
