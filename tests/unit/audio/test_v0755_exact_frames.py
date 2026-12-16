"""v0.7.55: an exact frame is planned only when the ID3 writer can write and read it back.

Example: a ``library.credits.repair`` of 100 MP3s stopped (status failed, nothing
written) because four files failed "The staged ID3 copy failed exact COMM:iTunNORM:eng
verification". The cause: iTunes had stored its sound-check comment in an ID3v2.4 tag as one
Latin-1 string followed by two NUL bytes, which Mutagen reads as the value plus an empty second
value; written back as two values into the ID3v2.3 tag the writer saves, the bytes are the same,
but Mutagen's ID3v2.3 reader takes NUL bytes at the end of a text frame for padding (Mutagen issue
276) and reads one value. In a UTF-16 frame each value carries a byte-order mark, so an empty last
value survives. Synthetic fixtures only.
"""

from __future__ import annotations

import io
import shutil
from pathlib import Path
from typing import Any, cast

import pytest
from mutagen.id3 import COMM, ID3, TIT2, TPE1, TSRC, TXXX

import beatneat.audio.id3_writer as id3_writer_module
from beatneat.application.write_readiness import staging_refusal, write_refusal
from beatneat.audio.id3_reader import read_id3_metadata
from beatneat.audio.id3_writer import (
    EmbeddedArtwork,
    ExactCredits,
    ExactValueError,
    ID3WriteError,
    ManagedID3Values,
    exact_frame_encoding,
    exact_frame_refusal,
    exact_frame_round_trips,
    rehearse_id3_write,
    stage_id3_copy,
)
from beatneat.audio.synthetic_media import write_mp2
from beatneat.audio.tag_preservation import TagPreservationError, capture, item_texts

ITUNNORM = " 00000317 00000403 0000151D 00001B0F 000138C5 00013897 0000505C 0000631E 00011187"
KEY = "COMM:iTunNORM:eng"
_JPEG = bytes.fromhex(
    "ffd8ffe000104a46494600010100000100010000ffdb004300080606070605080707070909080a0c140d0c0b0b0c1912130f141d1a1f1e1d1a1c1c20242e2720222c231c1c2837292c30313434341f27393d38323c2e333432ffc0000b080001000101011100ffc4001f0000010501010101010100000000000000000102030405060708090a0bffc400b5100002010303020403050504040000017d01020300041105122131410613516107227114328191a1082342b1c11552d1f02433627282090a161718191a25262728292a3435363738393a434445464748494a535455565758595a636465666768696a737475767778797a838485868788898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8f9faffda0008010100003f00fbd3ffd9"
)


def _joined_itunnorm_mp3(path: Path) -> Path:
    """An MP3 as the 0.7.53 write left it: ID3v2.3, the sound-check value joined with "/"."""

    write_mp2(path, layer=3, tags={"title": "Song"})
    tags = ID3(path)
    tags.add(cast(Any, TIT2)(encoding=3, text=["Honeymoon With B Troop"]))
    tags.add(cast(Any, TPE1)(encoding=3, text=["10cc"]))
    tags.add(cast(Any, COMM)(encoding=0, lang="eng", desc="iTunNORM", text=[ITUNNORM + "/"]))
    tags.add(cast(Any, TXXX)(encoding=0, desc="KEEP", text=["unmanaged", "values"]))
    tags.save(path, v2_version=3, v23_sep=None)
    return path


def _values(path: Path, exact: ExactCredits) -> ManagedID3Values:
    metadata = read_id3_metadata(path)
    return ManagedID3Values(
        title=metadata.title,
        artist="; ".join(metadata.artists) or None,
        album_artist=metadata.album_artist,
        album=metadata.album,
        track_number=metadata.track_number,
        track_total=metadata.track_total,
        disc_number=metadata.disc_number,
        disc_total=metadata.disc_total,
        date=metadata.date,
        genre=metadata.genre,
        exact_credits=exact,
    )


def _frame_texts(path: Path, key: str) -> list[str]:
    items = [item for item in capture(path).items if item.key == f"ID3:{key}"]
    assert len(items) == 1
    return item_texts(items[0].value)


# -- the rule -------------------------------------------------------------------------------------


def test_the_cause_a_latin1_trailing_empty_value_does_not_survive_an_id3v23_tag() -> None:
    values = (ITUNNORM, "")
    assert exact_frame_round_trips(KEY, values, encoding=0, version=3) is False
    assert exact_frame_round_trips(KEY, values, encoding=1, version=3) is True
    assert exact_frame_round_trips(KEY, values, encoding=0, version=4) is True
    # The writer keeps a frame's own encoding when it works and otherwise writes UTF-16.
    assert exact_frame_encoding(KEY, values, current_encoding=0, version=3) == 1
    assert exact_frame_encoding(KEY, values, current_encoding=0, version=4) == 0
    assert exact_frame_encoding(KEY, ("A", "B"), current_encoding=0, version=3) == 0
    assert exact_frame_refusal(KEY, values) is None


@pytest.mark.parametrize(
    ("key", "values"),
    [
        ("COMM::eng", ("", "", ":Media Jukebox: Date", "22647")),
        ("COMM:iTunes_CDDB_IDs:eng", ("10+A1C8F653B4F2732A91CAB4CDAD359EE5+442738", "")),
        ("COMM:iTunPGAP:eng", ("0", "")),
        ("COMM:x:eng", ("", "")),
        ("TXXX:ARTISTS", ("Carl Anderson", "Gloria Loring")),
        ("TSRC", ("USSM16301113", "USSM19500341")),
        ("TPE4", ("Harry Maslin", "Bill Schnee")),
        # A malformed comment as a broken tagger stored it (UTF-16 bytes declared Latin-1).
        ("COMM:\x01\xff\xfeE:\x00\x00\x00", ("n", "c", "o", "d", "e", "d")),
    ],
)
def test_every_production_shape_is_representable(key: str, values: tuple[str, ...]) -> None:
    assert exact_frame_refusal(key, values) is None


def test_what_cannot_be_written_or_read_back_is_named() -> None:
    assert exact_frame_refusal("TSRC", tuple(str(n) for n in range(65))) == (
        "joined_frame_not_writable"
    )
    # 0.7.56: up to 32,768 characters a value and 65,536 a frame (4,096 a value before).
    assert exact_frame_refusal("TSRC", ("x" * 5000, "B")) is None
    assert exact_frame_refusal("TSRC", ("x" * 40_000, "B")) == "joined_frame_not_writable"
    assert exact_frame_refusal("TSRC", ("x" * 30_000,) * 3) == "joined_frame_not_writable"
    assert exact_frame_refusal("TIT2", ("A", "B")) == "joined_frame_not_writable"
    # A lone surrogate no ID3 encoding can store.
    assert exact_frame_refusal("TSRC", ("A", "\ud800")) == "joined_frame_not_representable"
    assert exact_frame_refusal("COMM:bad", ("A", "B")) == "joined_frame_not_writable"


# -- the writer -------------------------------------------------------------------------------


def test_the_writer_restores_the_sound_check_value_exactly(tmp_path: Path) -> None:
    source = _joined_itunnorm_mp3(tmp_path / "song.mp3")
    original = source.read_bytes()
    exact = ExactCredits(id3_frames=((KEY, (ITUNNORM, "")),))
    staged = tmp_path / ".song.stage.mp3"

    stage_id3_copy(source, staged, _values(source, exact))

    assert source.read_bytes() == original
    assert _frame_texts(staged, KEY) == [ITUNNORM, ""]
    frame = ID3(staged, translate=False).getall("COMM")[0]
    assert int(frame.encoding) == 1  # UTF-16: the empty last value keeps its byte-order mark
    assert ID3(staged).version == (2, 3, 0)
    assert _frame_texts(staged, "TXXX:KEEP") == ["unmanaged", "values"]


def test_the_writer_refuses_an_unrepresentable_frame_before_writing(tmp_path: Path) -> None:
    source = _joined_itunnorm_mp3(tmp_path / "song.mp3")
    tags = ID3(source)
    tags.add(cast(Any, TSRC)(encoding=1, text=["A/B"]))
    tags.save(source, v2_version=3, v23_sep=None)
    exact = ExactCredits(id3_frames=(("TSRC", ("A", "\ud800")),))
    staged = tmp_path / ".song.stage.mp3"

    with pytest.raises(ExactValueError) as raised:
        stage_id3_copy(source, staged, _values(source, exact))

    assert raised.value.field == "TSRC"
    assert raised.value.reason == "joined_frame_not_representable"
    assert not staged.exists()


def test_a_missing_frame_is_named(tmp_path: Path) -> None:
    source = _joined_itunnorm_mp3(tmp_path / "song.mp3")
    exact = ExactCredits(id3_frames=(("TSRC", ("A", "B")),))

    with pytest.raises(ExactValueError) as raised:
        stage_id3_copy(source, tmp_path / ".song.stage.mp3", _values(source, exact))
    assert (raised.value.field, raised.value.reason) == ("TSRC", "frame_missing")


# -- the rehearsal (write readiness) ----------------------------------------------------------


def _old_encoding(monkeypatch: pytest.MonkeyPatch) -> None:
    """The 0.7.54 writer: an exact frame (and every frame) kept its Latin-1 encoding."""

    monkeypatch.setattr(
        id3_writer_module,
        "exact_frame_encoding",
        lambda _key, _values, *, current_encoding, version: int(current_encoding),
    )
    monkeypatch.setattr(id3_writer_module, "store_values_exactly", lambda *_args: ())


def test_the_rehearsal_predicts_what_the_staged_copy_would_refuse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _joined_itunnorm_mp3(tmp_path / "song.mp3")
    original = source.read_bytes()
    values = _values(source, ExactCredits(id3_frames=((KEY, (ITUNNORM, "")),)))
    assert rehearse_id3_write(source, values) is True
    assert staging_refusal(source, values) is None

    _old_encoding(monkeypatch)
    with pytest.raises(ExactValueError) as raised:
        rehearse_id3_write(source, values)
    assert (raised.value.field, raised.value.reason) == (KEY, "exact_verification_failed")
    # The real staged copy fails the same way: the rehearsal is the writer's own check.
    with pytest.raises(ExactValueError):
        stage_id3_copy(source, tmp_path / ".song.stage.mp3", values)

    refusal = staging_refusal(source, values)
    assert refusal is not None
    document = refusal.document(source)
    assert document["reason"] == "not_writable_staging"
    assert document["predicted"] is True
    assert document["field"] == KEY
    assert document["cause"] == "exact_verification_failed"
    assert "nothing was written" in document["message"]
    # Write readiness rehearses only when asked to.
    assert write_refusal(source, values=values, rehearse=False) is None
    assert write_refusal(source, values=values, rehearse=True) is not None
    # Read-only: nothing written beside the source.
    assert source.read_bytes() == original
    assert sorted(item.name for item in tmp_path.iterdir()) == ["song.mp3"]


def test_the_rehearsal_predicts_a_preservation_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _joined_itunnorm_mp3(tmp_path / "song.mp3")
    values = _values(source, ExactCredits(id3_frames=((KEY, (ITUNNORM, "")),)))
    replace = id3_writer_module._replace_managed_frames

    def lossy(tags: Any, managed: Any) -> None:
        replace(tags, managed)
        tags.delall("TXXX")

    monkeypatch.setattr(id3_writer_module, "_replace_managed_frames", lossy)
    with pytest.raises(TagPreservationError):
        rehearse_id3_write(source, values)
    document = cast(Any, staging_refusal(source, values)).document(source)
    assert document["cause"] == "unmanaged_tag_changed"
    assert document["preservation"]["differences"][0]["key"] == "ID3:TXXX:KEEP"


def test_formats_the_rehearsal_does_not_cover_get_no_verdict(tmp_path: Path) -> None:
    flac = tmp_path / "song.flac"
    flac.write_bytes(b"fLaC")
    values = ManagedID3Values(
        title="T",
        artist="A",
        album_artist=None,
        album=None,
        track_number=None,
        track_total=None,
        disc_number=None,
        disc_total=None,
        date=None,
        genre=None,
    )
    assert rehearse_id3_write(flac, values) is False
    assert staging_refusal(flac, values) is None


def test_an_untagged_mp3_and_a_damaged_tag_header_are_handled(tmp_path: Path) -> None:
    source = tmp_path / "untagged.mp3"
    write_mp2(source, layer=3)
    data = source.read_bytes()
    if data.startswith(b"ID3"):
        size = (data[6] << 21) | (data[7] << 14) | (data[8] << 7) | data[9]
        source.write_bytes(data[10 + size :])
    values = ManagedID3Values(
        title="T",
        artist="A",
        album_artist=None,
        album=None,
        track_number=None,
        track_total=None,
        disc_number=None,
        disc_total=None,
        date=None,
        genre=None,
    )
    assert rehearse_id3_write(source, values) is True

    damaged = tmp_path / "damaged.mp3"
    shutil.copyfile(source, damaged)
    damaged.write_bytes(b"ID3\x03\x00\x00\x80\x80\x80\x80" + damaged.read_bytes())
    with pytest.raises(ID3WriteError):
        rehearse_id3_write(damaged, values)


def test_the_in_memory_snapshot_matches_the_file_snapshot(tmp_path: Path) -> None:
    from beatneat.audio.id3_writer import read_id3v2_tag_bytes
    from beatneat.audio.tag_preservation import capture_id3_tag_bytes

    source = _joined_itunnorm_mp3(tmp_path / "song.mp3")
    data = read_id3v2_tag_bytes(source)
    assert data is not None
    from_file = capture(source)
    in_memory = capture_id3_tag_bytes(data)
    file_items = tuple(item for item in from_file.items if not item.key.startswith("ID3v1:"))
    assert in_memory.items == file_items
    assert in_memory.unreadable == from_file.unreadable
    assert capture_id3_tag_bytes(b"").items == ()
    assert ID3(io.BytesIO(data)).version[:2] == (2, 3)


# -- every write: an ID3v2.4 source's empty last value survives the ID3v2.3 save ---------------


def _itunes_v24_mp3(path: Path) -> Path:
    """An MP3 as iTunes tagged it: ID3v2.4, the sound-check value then two NUL bytes."""

    write_mp2(path, layer=3, tags={"title": "Song"})
    tags = ID3(path)
    tags.add(cast(Any, TIT2)(encoding=3, text=["Because You Loved Me"]))
    tags.add(cast(Any, TPE1)(encoding=3, text=["Celine Dion"]))
    tags.add(cast(Any, COMM)(encoding=0, lang="eng", desc="iTunNORM", text=[ITUNNORM, ""]))
    tags.add(cast(Any, COMM)(encoding=0, lang="eng", desc="iTunPGAP", text=["0", ""]))
    tags.save(path, v2_version=4)
    return path


def test_a_write_of_an_itunes_tagged_v24_file_keeps_the_empty_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A library sample (300 random MP3s): 65 such files; 0.7.54 refused every
    metadata and cover write of them (the invariant), earlier builds dropped the value."""

    from beatneat.audio.id3_writer import stage_artwork_copy, store_values_exactly

    source = _itunes_v24_mp3(tmp_path / "song.mp3")
    values = _values(source, ExactCredits(composer=("Diane Warren",)))
    values = ManagedID3Values(**{**_fields(values), "exact_credits": None})
    staged = tmp_path / ".song.stage.mp3"

    stage_id3_copy(source, staged, values)

    assert ID3(staged).version == (2, 3, 0)
    assert _frame_texts(staged, KEY) == [ITUNNORM, ""]
    assert _frame_texts(staged, "COMM:iTunPGAP:eng") == ["0", ""]
    assert all(int(frame.encoding) == 1 for frame in ID3(staged, translate=False).getall("COMM"))
    covered = tmp_path / ".song.cover.mp3"
    stage_artwork_copy(source, covered, EmbeddedArtwork(_JPEG, "image/jpeg"))
    assert _frame_texts(covered, KEY) == [ITUNNORM, ""]
    assert rehearse_id3_write(source, values) is True

    # The cause: without the encoding change the invariant refuses the write.
    monkeypatch.setattr(id3_writer_module, "store_values_exactly", lambda *_args: ())
    with pytest.raises(TagPreservationError):
        stage_id3_copy(source, tmp_path / ".song.again.mp3", values)
    with pytest.raises(TagPreservationError):
        rehearse_id3_write(source, values)
    tags = ID3(source, translate=False)
    assert store_values_exactly(tags, 4) == ()
    assert set(store_values_exactly(tags, 3)) == {KEY, "COMM:iTunPGAP:eng"}


def _fields(values: ManagedID3Values) -> dict[str, Any]:
    return {name: getattr(values, name) for name in ManagedID3Values.__dataclass_fields__}
