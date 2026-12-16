"""The tag editor's exact preview, one write and one Undo on generated WAV and DSDIFF files."""

from __future__ import annotations

from pathlib import Path

import pytest

from beatneat.audio.media import inspect_media, media_audio_payload_digest
from beatneat.audio.synthetic_media import write_dff, write_wav
from beatneat.audio.wav_media import info_fields
from beatneat.automation.service import AutomationService
from beatneat.automation.tag_editor import TagEditorOperations, TagEditTrack
from beatneat.config import AppPaths
from beatneat.db.repositories import InventoryRepository


def _sources(music: Path) -> list[Path]:
    return [
        write_wav(
            music / "one.wav",
            info={"INAM": "Info title", "IART": "Info artist", "ISFT": "Synthetic recorder"},
        ),
        write_dff(music / "two.dff", tags={"title": "Dff title", "artist": "Dff artist"}),
    ]


@pytest.fixture
def library(tmp_path: Path):
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "music"
    paths = _sources(music)
    service.add_root(music)
    service.scan(roots=[music])
    service.update_settings(
        {"backup_directory": str(tmp_path / "recovery"), "tag_editor_enabled": True}
    )
    with service.session_factory() as session:
        records = [InventoryRepository(session).get_by_path(path) for path in paths]
    tracks = tuple(
        TagEditTrack.model_validate(
            {
                "inventory_id": record.id,
                "path": str(record.path),
                "actions": [{"action": "case", "field": "title", "mode": "upper"}],
            }
        )
        for record in records
        if record is not None
    )
    assert len(tracks) == 2
    try:
        yield service, tracks, records
    finally:
        service.close()


def test_the_library_reads_both_formats_and_the_riff_info_list(library) -> None:
    _service, _tracks, records = library
    assert [(record.title, record.artist) for record in records] == [
        ("Info title", "Info artist"),
        ("Dff title", "Dff artist"),
    ]


def test_exact_preview_then_one_write_and_one_undo(library) -> None:
    service, tracks, _records = library
    editor = TagEditorOperations(service)
    paths = [Path(track.path) for track in tracks]
    before = [path.read_bytes() for path in paths]
    audio = [media_audio_payload_digest(path) for path in paths]

    preview = editor.preview_tracks(tracks, source="editor")
    assert preview["write_count"] == 2
    assert [item["changes"] for item in preview["items"]] == [
        [{"field": "title", "before": ["Info title"], "after": ["INFO TITLE"]}],
        [{"field": "title", "before": ["Dff title"], "after": ["DFF TITLE"]}],
    ]
    assert [path.read_bytes() for path in paths] == before

    result = editor.execute(preview["confirmation_id"], source="editor")
    assert result["written"] == 2
    assert [inspect_media(path).metadata.title for path in paths] == ["INFO TITLE", "DFF TITLE"]
    assert info_fields(paths[0]) == {"title": "INFO TITLE", "artist": "Info artist"}
    assert [media_audio_payload_digest(path) for path in paths] == audio

    service.invoke(result["undo_operation"], {"operation_id": result["operation_id"]})
    assert [path.read_bytes() for path in paths] == before


def test_the_field_write_policy_holds_both_formats(library) -> None:
    service, tracks, _records = library
    service.update_settings({"field_policy_title": "never_change"})
    paths = [Path(track.path) for track in tracks]
    before = [path.read_bytes() for path in paths]
    preview = TagEditorOperations(service).preview_tracks(tracks, source="editor")
    assert preview["status"] == "refused"
    assert "confirmation_id" not in preview
    assert len(preview["refusals"]) == 2
    assert all("field policy" in row["reason"] for row in preview["refusals"])
    assert [path.read_bytes() for path in paths] == before


def _info_chunk(path: Path) -> bytes:
    data = path.read_bytes()
    start = data.index(b"LIST")
    return data[start : start + 8 + int.from_bytes(data[start + 4 : start + 8], "little")]


def test_riff_info_off_is_bound_by_the_preview_and_keeps_the_list(library) -> None:
    service, tracks, _records = library
    service.update_settings({"wav_riff_info_tags": False})
    editor = TagEditorOperations(service)
    wav = Path(tracks[0].path)
    before, info = wav.read_bytes(), _info_chunk(wav)
    preview = editor.preview_tracks(tracks[:1], source="editor")
    # The preview's plan holds the choice: turning the setting on afterwards changes nothing.
    service.update_settings({"wav_riff_info_tags": True})
    result = editor.execute(preview["confirmation_id"], source="editor")
    assert result["written"] == 1
    assert _info_chunk(wav) == info
    assert inspect_media(wav).metadata.title == "INFO TITLE"
    assert info_fields(wav)["title"] == "Info title"
    service.invoke(result["undo_operation"], {"operation_id": result["operation_id"]})
    assert wav.read_bytes() == before


def test_wav_processing_decides_whether_process_converts_or_researches(library) -> None:
    from beatneat.automation.service import _split_lossless_conversion_sources
    from beatneat.config import UserSettings

    service, tracks, _records = library
    from beatneat.domain.lossless_conversion import conversion_source_format

    paths = [Path("a.wav"), Path("b.shn"), Path("c.flac"), Path("d.WAVE")]
    converted, ordinary = paths[:2] + paths[3:], [paths[2]]
    assert _split_lossless_conversion_sources(paths, UserSettings()) == (converted, ordinary)
    assert _split_lossless_conversion_sources(
        paths, UserSettings(wav_processing="tag_in_place")
    ) == ([paths[1]], [paths[0], paths[2], paths[3]])
    assert conversion_source_format(paths[3]) == "wav"

    wav = tracks[0].path
    pending = service.invoke("library.process", {"paths": [wav]})
    assert pending["conversion_pending_count"] == 1
    service.update_settings({"wav_processing": "tag_in_place"})
    # The WAV now goes to research like any track, which needs the online lookups this
    # network-free sandbox leaves off; no conversion is pending.
    with pytest.raises(ValueError, match="Online provider lookups are disabled"):
        service.invoke("library.process", {"paths": [wav]})


def test_full_auto_preview_follows_wav_processing(library) -> None:
    service, tracks, _records = library
    service.update_settings(
        {"full_auto_processing_enabled": True, "online_lookup_enabled": True, "embed_artwork": True}
    )
    wav = tracks[0].path
    converting = service.invoke("library.full_auto.preview", {"paths": [wav]})
    assert "conversion_pending" in converting["preview"]
    assert converting["preview"]["full_auto"] is None
    service.update_settings({"wav_processing": "tag_in_place"})
    tagging = service.invoke("library.full_auto.preview", {"paths": [wav]})
    assert "conversion_pending" not in tagging["preview"]
    assert tagging["confirmation_id"] != converting["confirmation_id"]
