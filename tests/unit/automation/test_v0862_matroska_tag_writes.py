"""0.8.62: the Library scans Matroska and WebM files, and the tag editor previews, writes and
undoes them exactly; the field write policies and the Matroska setting hold."""

from __future__ import annotations

from pathlib import Path

import pytest

from beatneat.audio import matroska_media
from beatneat.audio.media import inspect_media, media_audio_payload_digest
from beatneat.audio.synthetic_media import matroska_tag, write_matroska
from beatneat.automation.service import AutomationService
from beatneat.automation.tag_editor import TagEditorOperations, TagEditTrack
from beatneat.config import AppPaths
from beatneat.db.repositories import InventoryRepository


def _sources(music: Path) -> list[Path]:
    return [
        write_matroska(
            music / "one.mka",
            tags=[
                matroska_tag([("TITLE", "Mka album")], level=50),
                matroska_tag([("TITLE", "Mka title"), ("ARTIST", "Mka artist")], level=30),
            ],
            chapters=True,
        ),
        write_matroska(
            music / "two.webm",
            doc_type="webm",
            title="Webm title",
            muxing_app="Lavf63.16.100",
            tags=[matroska_tag([("ARTIST", "Webm artist"), ("ALBUM", "Webm album")])],
        ),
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


def test_the_library_reads_both_layouts(library) -> None:
    service, _tracks, records = library
    assert [(record.title, record.artist, record.album) for record in records] == [
        ("Mka title", "Mka artist", "Mka album"),
        ("Webm title", "Webm artist", "Webm album"),
    ]
    listed = service.invoke("library.unsupported_audio.list", {})
    assert not [item for item in listed["items"] if item["path"].endswith((".mka", ".webm"))]


def test_exact_preview_then_one_write_and_one_undo(library) -> None:
    service, tracks, _records = library
    editor = TagEditorOperations(service)
    paths = [Path(track.path) for track in tracks]
    before = [path.read_bytes() for path in paths]
    audio = [media_audio_payload_digest(path) for path in paths]

    preview = editor.preview_tracks(tracks, source="editor")
    assert preview["write_count"] == 2
    assert [item["changes"] for item in preview["items"]] == [
        [{"field": "title", "before": ["Mka title"], "after": ["MKA TITLE"]}],
        [{"field": "title", "before": ["Webm title"], "after": ["WEBM TITLE"]}],
    ]
    assert [path.read_bytes() for path in paths] == before

    result = editor.execute(preview["confirmation_id"], source="editor")
    assert result["written"] == 2
    assert [inspect_media(path).metadata.title for path in paths] == ["MKA TITLE", "WEBM TITLE"]
    assert [media_audio_payload_digest(path) for path in paths] == audio
    webm = matroska_media.read_file(paths[1])
    assert matroska_media.tag_layout(webm) == "ffmpeg"  # the file's own layout is kept
    assert webm.info.title == "WEBM TITLE"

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


def test_the_preview_binds_the_ffmpeg_names_choice(library) -> None:
    service, tracks, _records = library
    service.update_settings({"matroska_ffmpeg_names": False})
    album = TagEditTrack.model_validate(
        {
            "inventory_id": tracks[0].inventory_id,
            "path": tracks[0].path,
            "actions": [{"action": "set", "field": "album", "value": "Mka album two"}],
        }
    )
    editor = TagEditorOperations(service)
    preview = editor.preview_tracks((album,), source="editor")
    # The preview's plan holds the choice: turning the setting on afterwards changes nothing.
    service.update_settings({"matroska_ffmpeg_names": True})
    result = editor.execute(preview["confirmation_id"], source="editor")
    assert result["written"] == 1
    path = Path(tracks[0].path)
    assert inspect_media(path).metadata.album == "Mka album two"
    assert "ALBUM" not in matroska_media.matroska_tag_names(path)


def test_a_video_file_is_read_and_refused_at_its_preview(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        music = tmp_path / "music"
        clip = write_matroska(
            music / "clip.mkv", video=True, tags=[matroska_tag([("TITLE", "Clip")], level=30)]
        )
        service.add_root(music)
        service.scan(roots=[music])
        service.update_settings(
            {"backup_directory": str(tmp_path / "recovery"), "tag_editor_enabled": True}
        )
        with service.session_factory() as session:
            record = InventoryRepository(session).get_by_path(clip)
        assert record is not None and record.title == "Clip"
        track = TagEditTrack.model_validate(
            {
                "inventory_id": record.id,
                "path": str(record.path),
                "actions": [{"action": "case", "field": "title", "mode": "upper"}],
            }
        )
        before = clip.read_bytes()
        preview = TagEditorOperations(service).preview_tracks((track,), source="editor")
        assert preview["status"] == "refused"
        assert "video track" in preview["refusals"][0]["reason"]
        assert clip.read_bytes() == before
    finally:
        service.close()


def test_write_a_cover_refuses_webm_at_its_preview(library) -> None:
    service, tracks, _records = library
    webm = Path(tracks[1].path)
    before = webm.read_bytes()
    with pytest.raises(ValueError, match="WebM has no attachments"):
        service.preview_cover_only(webm, image_path=str(webm.with_name("missing.png")))
    assert webm.read_bytes() == before
