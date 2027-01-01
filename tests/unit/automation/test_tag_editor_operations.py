"""Exact tag edit preview, one atomic write and one Undo on synthetic media."""

from pathlib import Path

import pytest
from mutagen.id3 import ID3, TIT2, TPE1

from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.service import AutomationService
from beatneat.automation.tag_editor import TagEditorOperations, TagEditTrack
from beatneat.config import AppPaths
from beatneat.db.repositories import InventoryRepository


@pytest.fixture
def library(tmp_path: Path):
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "music"
    music.mkdir()
    for index in range(2):
        source = music / f"clip{index}.mp3"
        source.write_bytes(mpeg_frames(layer=3))
        tag = ID3()
        tag.add(TIT2(encoding=3, text=[f"Title {index}"]))
        tag.add(TPE1(encoding=3, text=["One", "Two"]))
        tag.save(source)
    service.add_root(music)
    service.scan(roots=[music])
    service.update_settings({"backup_directory": str(tmp_path / "recovery")})
    with service.session_factory() as session:
        records = [
            InventoryRepository(session).get_by_path(path) for path in sorted(music.glob("*"))
        ]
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
        yield service, tracks
    finally:
        service.close()


def test_opt_in_limit_and_exact_field_policy(library) -> None:
    service, tracks = library
    editor = TagEditorOperations(service)
    with pytest.raises(ValueError, match="off"):
        editor.preview_tracks(tracks, source="editor")
    service.update_settings({"tag_editor_enabled": True, "tag_editor_batch_size": 1})
    with pytest.raises(ValueError, match="Narrow"):
        editor.preview_tracks(tracks, source="editor")
    service.update_settings({"tag_editor_batch_size": 2, "field_policy_title": "never_change"})
    preview = editor.preview_tracks(tracks, source="editor")
    assert preview["status"] == "refused"
    assert "confirmation_id" not in preview
    assert all("field policy" in row["reason"] for row in preview["refusals"])


@pytest.mark.parametrize("count", [1, 2])
def test_history_editor_restores_files_and_releases_the_saved_tags(library, count):
    from beatneat.application.review_tag_history import history_bytes

    service, tracks = library
    service.update_settings({"tag_editor_enabled": True, "backup_strategy": "database_history"})
    editor = TagEditorOperations(service)
    before = {Path(track.path): Path(track.path).read_bytes() for track in tracks[:count]}
    plan = editor.preview_tracks(tracks[:count], source="editor")
    result = editor.execute(plan["confirmation_id"], source="editor")
    assert history_bytes(service.session_factory) > 0
    assert not any(Path(path).exists() for path in result["backup_paths"])
    service.invoke(result["undo_operation"], {"operation_id": result["operation_id"]})
    assert all(path.read_bytes() == data for path, data in before.items())
    assert history_bytes(service.session_factory) == 0


def test_exact_preview_is_one_use_and_applies_and_undoes_together(library) -> None:
    service, tracks = library
    service.update_settings({"tag_editor_enabled": True})
    editor = TagEditorOperations(service)
    paths = [Path(track.path) for track in tracks]
    before = [path.read_bytes() for path in paths]
    preview = editor.preview_tracks(tracks, source="editor")
    assert preview["write_count"] == 2
    assert preview["items"][0]["changes"] == [
        {"field": "title", "before": ["Title 0"], "after": ["TITLE 0"]}
    ]
    assert [path.read_bytes() for path in paths] == before
    with pytest.raises(ValueError, match="new tag"):
        editor.execute(preview["confirmation_id"], source="import")

    result = editor.execute(preview["confirmation_id"], source="editor")
    assert result["written"] == 2
    assert [ID3(path)["TIT2"].text for path in paths] == [["TITLE 0"], ["TITLE 1"]]
    assert [ID3(path)["TPE1"].text for path in paths] == [["One", "Two"], ["One", "Two"]]
    with pytest.raises(ValueError, match="new tag"):
        editor.execute(preview["confirmation_id"], source="editor")
    service.invoke(result["undo_operation"], {"operation_id": result["operation_id"]})
    assert [path.read_bytes() for path in paths] == before


def test_apply_refuses_a_same_size_and_mtime_change_to_one_batch_member(library) -> None:
    import os

    service, tracks = library
    service.update_settings({"tag_editor_enabled": True})
    editor = TagEditorOperations(service)
    source, other = (Path(track.path) for track in tracks)
    preview = editor.preview_tracks(tracks, source="editor")
    unchanged = other.read_bytes()
    stat = source.stat()
    data = source.read_bytes()
    source.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    with pytest.raises(ValueError, match="changed"):
        editor.execute(preview["confirmation_id"], source="editor")
    assert other.read_bytes() == unchanged


def test_inspect_protected_tags_is_read_only_and_keeps_them_out_of_actions(library) -> None:
    from mutagen.id3 import POPM, TXXX
    from pydantic import ValidationError

    service, tracks = library
    track = tracks[0]
    path = Path(track.path)
    tags = ID3(path)
    tags.add(TXXX(encoding=3, desc="REPLAYGAIN_TRACK_GAIN", text=["-3.00 dB"]))
    tags.add(
        TXXX(encoding=3, desc="MusicBrainz Album Id", text=["20000000-0000-4000-8000-000000000001"])
    )
    tags.add(POPM(email="synthetic", rating=128, count=7))
    tags.save(path)
    service.scan(roots=[path.parent])
    before = path.read_bytes()
    inspected = service.invoke(
        "library.tags.inspect",
        {"tracks": [{"inventory_id": track.inventory_id, "path": track.path}]},
    )
    row = inspected["items"][0]
    assert row["loudness"]["REPLAYGAIN_TRACK_GAIN"] == ["-3.00 dB"]
    assert row["ratings_and_plays"] == [{"rating": "128", "play_count": 7}]
    assert row["musicbrainz"]["album_id"] == ["20000000-0000-4000-8000-000000000001"]
    assert row["artwork_count"] == 0
    assert path.read_bytes() == before

    with pytest.raises(ValidationError):
        TagEditTrack.model_validate(
            {
                "inventory_id": track.inventory_id,
                "path": track.path,
                "actions": [{"action": "set", "field": "replaygain_track_gain", "value": "2"}],
            }
        )


def test_import_preview_leaves_a_missing_source_out_with_its_reason(library) -> None:
    service, tracks = library
    removed = Path(tracks[1].path)
    removed.unlink()
    preview = TagEditorOperations(service).preview_tracks(tracks, source="import")
    assert preview["status"] == "ready"
    assert preview["write_count"] == 1
    assert preview["items"][0]["inventory_id"] == tracks[0].inventory_id
    assert preview["refusals"][0]["inventory_id"] == tracks[1].inventory_id
    assert "no longer available" in preview["refusals"][0]["reason"]
