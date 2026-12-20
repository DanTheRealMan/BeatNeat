"""A conversion must preserve both song identity and evidence of the changed path."""

from __future__ import annotations

import os
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path

import pytest
from mutagen.flac import FLAC
from mutagen.id3 import APIC, TALB, TIT2, TPE1, TPE2, TXXX
from mutagen.wave import WAVE
from PIL import Image
from tests.unit.application.lossless_conversion_support import write_wav
from tests.unit.application.test_format_conversion_transactions import _OPTIONS, FakeCodec, _setup
from tests.unit.application.test_navidrome_scan_worker import _connection, _save, database
from tests.unit.application.test_v0742_lossless_conversion_service import Harness, _convert
from tests.unit.db.test_navidrome_scan_state import SCOPE

from beatneat.application.format_conversion_transactions import FormatConversionTransactions
from beatneat.audio.format_conversion_tags import read_conversion_tags
from beatneat.db.lossless_conversion_repository import LosslessConversionEventStore
from beatneat.db.navidrome_moves import moved_paths_since
from beatneat.db.navidrome_scan_state import read_scan_snapshot
from beatneat.domain.format_conversion import ConversionTarget

__all__ = ["database"]


@pytest.fixture
def harness(tmp_path: Path) -> Iterator[Harness]:
    root = tmp_path / "Lossless"
    root.mkdir()
    made = Harness(root)
    yield made
    made.engine.dispose()


@pytest.mark.parametrize("program", ["format", "lossless"])
def test_a_converted_file_counts_as_moved_until_navidrome_has_read_it(
    program: str, database, tmp_path: Path, harness: Harness
) -> None:
    """Its name ends differently now. With a new title as well, Navidrome lost its plays."""

    _save(database, _connection(tmp_path))
    if program == "format":
        codec = FakeCodec()
        other, root, item, _ = _setup(tmp_path, "Song.wav", codec)
        other.kw["bind"].dispose()
        target = item.target
        FormatConversionTransactions(database).execute(
            item,
            options=_OPTIONS,
            recovery_root=root,
            run_id="e" * 32,
            codec=codec,
            apply_tags=lambda *_: None,
        )
    else:
        harness.store = LosslessConversionEventStore(database)
        source = harness.media / "Song.wav"
        write_wav(source)
        target = source.with_suffix(".flac")
        _convert(harness.service(), source)
    snapshot = read_scan_snapshot(database, SCOPE, include_events=False)
    assert str(target) in set(moved_paths_since(database, snapshot))


def test_the_flac_preset_keeps_the_tags_of_a_wav_that_has_only_an_id3_chunk(
    harness: Harness,
) -> None:
    source = harness.media / "Song.wav"
    write_wav(source)
    tagged = WAVE(source)
    tagged.add_tags()
    for frame in (TIT2, TPE1, TALB):
        tagged.tags.add(frame(encoding=3, text=[f"Invented {frame.__name__}"]))
    tagged.save()
    service = harness.service()
    preview = service.preview([source])["items"][0]
    assert preview["status"] == "ready"
    service.execute([source], confirmation_id=service.preview([source])["confirmation_id"])
    tags = FLAC(source.with_suffix(".flac")).tags or {}
    assert tags["title"] == ["Invented TIT2"]
    assert tags["artist"] == ["Invented TPE1"]
    assert tags["album"] == ["Invented TALB"]


@pytest.mark.parametrize("info_title", ["Café - 東京", "Earlier title"])
def test_the_preset_uses_id3_and_reports_only_real_disagreements(
    harness: Harness, info_title: str
) -> None:
    source = harness.media / "Both.wav"
    write_wav(source, info={"INAM": info_title, "IPRD": "Fallback", "ITRK": "3/12"})
    tagged = WAVE(source)
    tagged.add_tags()
    tagged.tags.add(TIT2(encoding=3, text=["Café - 東京"]))
    tagged.tags.add(TPE1(encoding=3, text=["One / Two", "Å & 三"]))
    tagged.tags.add(TPE2(encoding=3, text=["Ensemble"]))
    tagged.tags.add(TXXX(encoding=3, desc="Unknown field", text=["Not transferable"]))
    picture = BytesIO()
    Image.new("RGB", (12, 15), (145, 28, 43)).save(picture, format="PNG")
    tagged.tags.add(APIC(encoding=3, mime="image/png", type=3, data=picture.getvalue()))
    tagged.save()
    original = source.read_bytes()
    service = harness.service()
    plan = service.preview([source])
    item = plan["items"][0]
    assert item["status"] == "ready"
    assert {"title", "album", "artist", "album artist", "front cover"} <= set(item["tags_to_copy"])
    assert "Unknown field" in item["tags_not_copied"]
    assert any("ID3" in note and "Earlier title" in note for note in item["tags_not_copied"]) == (
        info_title == "Earlier title"
    )
    result = service.execute([source], confirmation_id=plan["confirmation_id"])
    assert result["converted_count"] == 1, result
    saved = FLAC(source.with_suffix(".flac"))
    assert saved["title"] == ["Café - 東京"]
    assert saved["artist"] == ["One / Two", "Å & 三"]
    assert saved["albumartist"] == ["Ensemble"]
    assert saved["album"] == ["Fallback"]
    assert saved["tracknumber"] == ["3"] and saved["tracktotal"] == ["12"]
    assert [cover.data for cover in saved.pictures] == [picture.getvalue()]
    assert Path(result["items"][0]["original_recovery_path"]).read_bytes() == original


def test_invalid_info_date_and_unreadable_track_are_named_in_both_previews(
    harness: Harness,
) -> None:
    source = harness.media / "Info.wav"
    write_wav(source, info={"ICRD": "70s", "ITRK": "side A", "ICMT": "Live at noon"})
    tags = read_conversion_tags(source, ConversionTarget.FLAC)
    assert "date" not in tags.fields and "track" not in tags.fields
    service = harness.service()
    item = service.preview([source])["items"][0]
    for notes in (tags.unmapped, item["tags_not_copied"]):
        assert "70s" in " ".join(notes)
        assert "side A" in " ".join(notes)
    assert "comment" in item["tags_to_copy"]
    _convert(service, source)
    saved = FLAC(source.with_suffix(".flac"))
    assert saved["comment"] == ["Live at noon"]
    assert "date" not in saved and "tracknumber" not in saved


def test_same_size_same_time_tag_replacement_requires_new_confirmation(harness: Harness) -> None:
    source = harness.media / "Change.wav"
    write_wav(source, info={"INAM": "Before"})
    service = harness.service()
    confirmation = service.preview([source])["confirmation_id"]
    original = source.stat()
    source.write_bytes(source.read_bytes().replace(b"Before", b"Second"))
    os.utime(source, ns=(original.st_atime_ns, original.st_mtime_ns))
    with pytest.raises(ValueError, match="preview"):
        service.execute([source], confirmation_id=confirmation)
    assert source.is_file() and not source.with_suffix(".flac").exists()


def test_missing_tags_are_explicit_and_sidecars_are_not_imported(harness: Harness) -> None:
    source = harness.media / "Bare.wav"
    write_wav(source)
    companion = source.with_suffix(".tag")
    companion.write_text("Title=Ignore", encoding="utf-8")
    service = harness.service()
    item = service.preview([source])["items"][0]
    assert "no tags" in item["tag_note"]
    assert item["tags_to_copy"] == []
    assert item["sidecars"] == [companion.name]
    _convert(service, source)
    assert "title" not in FLAC(source.with_suffix(".flac"))
    assert companion.read_text(encoding="utf-8") == "Title=Ignore"
