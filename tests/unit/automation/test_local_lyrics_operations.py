"""One offline preview for one selected song and one single-use confirmation."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from tests.unit.automation.test_local_lyrics_import import local_song as local_song

from beatneat.audio.local_lyrics import local_lyric_tags
from beatneat.automation.service import AutomationService

PREVIEW = "library.lyrics.local.preview"
EXECUTE = "library.lyrics.local.execute"
UNDO = "library.lyrics.local.undo"


def test_copy_in_both_directions_and_undo_each_copy(local_song):
    service, track, song = local_song
    service.update_settings({"tag_editor_enabled": False, "lyrics_lookup": "off"})
    original = song.read_bytes()
    path = song.with_suffix(".lrc")
    words = "[00:01]Snow\n[00:02]Été"
    path.write_bytes(b"\xef\xbb\xbf" + words.encode())
    selected = track.model_dump()
    request = {**selected, "direction": "import", "lyric_file": str(path)}
    preview = service.invoke(PREVIEW, request)
    assert preview["lyrics"] == words and not preview["existing_lyrics"]
    assert song.read_bytes() == original
    with pytest.raises(ValueError):
        service.invoke(
            EXECUTE, dict(direction="export", confirmation_id=preview["confirmation_id"])
        )
    applied = service.invoke(
        EXECUTE, dict(direction="import", confirmation_id=preview["confirmation_id"])
    )
    assert local_lyric_tags(song).select(None).words.text == words
    assert applied["undo_operation"] != "library.lyrics.local.undo"
    present = service.invoke(PREVIEW, request)
    assert present["existing_lyrics"] == [words] and "confirmation_id" not in present
    occupied = service.invoke(PREVIEW, {**selected, "direction": "export"})
    assert occupied["status"] == "refused" and "confirmation_id" not in occupied
    saved = path.rename(path.with_name("Earlier.lrc"))
    offered = service.invoke(PREVIEW, {**selected, "direction": "export"})
    assert offered["lyric_file"] == str(path)
    assert offered["lyrics"] == words and not path.exists()
    assert offered["backup_bytes"] == len(words.encode())
    with pytest.raises(ValueError):
        service.invoke(
            EXECUTE, dict(direction="import", confirmation_id=offered["confirmation_id"])
        )
    confirm = dict(direction="export", confirmation_id=offered["confirmation_id"])
    before = song.read_bytes()
    created = service.invoke(EXECUTE, confirm)
    assert created["undo_operation"] == UNDO
    assert path.read_bytes() == Path(created["backup_path"]).read_bytes() == words.encode()
    assert song.read_bytes() == before
    service.update_settings({"local_lyrics_enabled": False})
    service.invoke(UNDO, {"operation_id": created["operation_id"]})
    assert not path.exists() and saved.exists()
    service.update_settings({"local_lyrics_enabled": True})
    with pytest.raises(ValueError):
        service.invoke(EXECUTE, confirm)
    service.invoke(applied["undo_operation"], {"operation_id": applied["operation_id"]})
    assert song.read_bytes() == original and not path.exists()


@pytest.fixture
def with_words(local_song):
    service, track, song = local_song
    path = song.with_suffix(".txt")
    path.write_bytes(b"First")
    selection = track.model_dump()
    result = service.invoke(PREVIEW, dict(**selection, direction="import", lyric_file=str(path)))
    service.invoke(EXECUTE, dict(direction="import", confirmation_id=result["confirmation_id"]))
    path.rename(path.with_name("Original.txt"))
    yield service, selection, song


@pytest.mark.parametrize(
    "change", ["settings", "song", "exists", "lost_writer", "capacity", "root", "different_version"]
)
def test_export_confirms_the_exact_version_and_output(with_words, change, monkeypatch):
    service, selection, song = with_words
    offered = service.invoke(PREVIEW, dict(**selection, direction="export"))
    target = Path(offered["lyric_file"])
    values = dict(direction="export", confirmation_id=offered["confirmation_id"])
    if change == "settings":
        service.update_settings({"local_lyrics_enabled": False})
    elif change == "song":
        stamp = song.stat().st_mtime_ns
        song.write_bytes(song.read_bytes()[:-1] + b"Z")
        os.utime(song, ns=(stamp, stamp))
    elif change == "exists":
        target.write_bytes(b"Already there")
    elif change == "lost_writer":
        monkeypatch.setattr(AutomationService, "_writer_epoch", lambda self: None)
    elif change == "capacity":

        def full(self, root, *, reserve, **kwargs):
            assert reserve is True
            raise ValueError("No space for the new file.")

        monkeypatch.setattr(AutomationService, "_recovery_capacity", full)
    elif change == "root":
        service.update_settings({"backup_directory": str(song.parent.parent / "Alternative")})
    else:
        values["number"] = 1
    before = song.read_bytes()
    with pytest.raises(ValueError):
        service.invoke(EXECUTE, values)
    assert song.read_bytes() == before
    if change == "exists":
        assert target.read_bytes() == b"Already there"
    else:
        assert not target.exists()


def test_preview_accepts_no_caller_text_or_destination(with_words):
    service, selection, song = with_words
    for change in (
        {"inventory_id": selection["inventory_id"] + 1},
        {"lyrics": "Override"},
        {"number": True},
        {"number": 0},
        {"number": 2},
        {"lyric_file": str(song.parent / "Mine.txt")},
        {"direction": "import"},
    ):
        with pytest.raises(ValueError):
            service.invoke(PREVIEW, {**selection, "direction": "export", **change})
    assert not song.with_suffix(".txt").exists()


def test_exports_are_discoverable_for_undo_after_reopening_even_with_setting_off(
    with_words, request
):
    service, selection, song = with_words
    history = "library.lyrics.local.exports"
    assert service.invoke(history, selection)["exports"] == []
    offered = service.invoke(PREVIEW, {**selection, "direction": "export"})
    result = service.invoke(
        EXECUTE, dict(direction="export", confirmation_id=offered["confirmation_id"])
    )
    service.update_settings({"local_lyrics_enabled": False})
    fresh = AutomationService.open(service.paths)
    request.addfinalizer(fresh.close)
    with pytest.raises(ValueError):
        fresh.invoke(history, {**selection, "path": str(song.with_name("Fake.mp3"))})
    path = song.with_suffix(".txt")
    saved = fresh.invoke(history, selection)["exports"]
    assert saved == [{"lyric_file": str(path), "operation_id": result["operation_id"]}]
    previous = path.rename(path.with_name("Other.txt"))
    path.write_bytes(previous.read_bytes())
    with pytest.raises(ValueError, match="txt"):
        fresh.invoke(UNDO, {"operation_id": saved[0]["operation_id"]})
    assert path.exists()
    path.unlink()
    previous.rename(path)
    fresh.invoke(UNDO, {"operation_id": result["operation_id"]})
    assert fresh.invoke(history, selection)["exports"] == []


@pytest.mark.parametrize("mode", ["missing", "changing"])
@pytest.mark.parametrize("action", [PREVIEW, EXECUTE])
def test_export_requires_stable_file_numbers_before_any_attempt(
    with_words, monkeypatch, mode, action
):
    from sqlalchemy import text
    from tests.unit.application.test_v092_file_ids import _id_reports

    service, selection, song = with_words
    request = {**selection, "direction": "export"}
    if action == EXECUTE:
        offered = service.invoke(PREVIEW, request)
        request = dict(direction="export", confirmation_id=offered["confirmation_id"])
    recovery = song.parent.parent / "Recovery"
    original = set(recovery.rglob("*")) | set(song.parent.iterdir())
    with monkeypatch.context() as patch:
        _id_reports(patch, mode)
        for _ in range(2):
            with pytest.raises(ValueError, match="file numbers"):
                service.invoke(action, request)
    with service.session_factory() as session:
        assert session.scalar(text("SELECT count(*) FROM lyric_export_events")) == 0
    assert set(recovery.rglob("*")) | set(song.parent.iterdir()) == original


def test_export_requires_file_numbers_on_a_separate_recovery_drive(with_words, monkeypatch):
    service, selection, song = with_words
    recovery = song.parent.parent / "Another drive"
    recovery.mkdir()
    service.update_settings({"backup_directory": str(recovery / "Backups")})
    stat = Path.stat

    def missing_numbers(path, **kwargs):
        info = stat(path, **kwargs)
        if path != recovery:
            return info
        fields = {key: getattr(info, key) for key in dir(info) if key.startswith("st_")}
        values = list(info)
        values[1] = fields["st_ino"] = 0
        values[2] = fields["st_dev"] = info.st_dev + 1
        return os.stat_result(values, fields)

    monkeypatch.setattr(Path, "stat", missing_numbers)
    with pytest.raises(ValueError, match="file numbers"):
        service.invoke(PREVIEW, {**selection, "direction": "export"})
    assert not list(recovery.iterdir())


def test_export_checks_recovery_path_limit_before_offering_a_confirmation(with_words):
    service, selection, song = with_words
    root = song.parent.parent
    while len(str(root)) < 220:
        root = root / ("LongFolder" * 4)
    service.update_settings(
        {"path_length_limit": "windows_max_path", "backup_directory": str(root)}
    )
    with pytest.raises(ValueError, match="too long"):
        service.invoke(PREVIEW, {**selection, "direction": "export"})
    assert not song.with_suffix(".txt").exists() and not root.exists()


def test_close_interrupted_entry_needs_exact_confirmation_even_with_copying_off(
    local_song, tmp_path, monkeypatch
):
    from tests.unit.application.test_lyric_exports import _interrupted, _song

    from beatneat.application.lyric_exports import LyricExports

    service, _, _ = local_song
    exports = LyricExports(service.session_factory)
    event = _interrupted(exports, _song(tmp_path, "Sun"), monkeypatch)
    event.target.write_bytes(b"Mine")
    exports.recover_pending()
    service.update_settings({"local_lyrics_enabled": False})
    (entry,) = service.invoke("library.lyrics.local.interrupted", {})["entries"]
    assert entry["lyric_file"] == str(event.target)
    fields = dict(
        operation_id=entry["operation_id"], event_index=entry["event_index"], confirm=True
    )
    keep = "library.lyrics.local.keep"
    for bad in ({"confirm": False}, {"confirm": 1}, {"event_index": 1}, {"event_index": True}):
        with pytest.raises(ValueError):
            service.invoke(keep, fields | bad)
    assert service.invoke(keep, fields)["status"] == "kept"
    with pytest.raises(ValueError):
        service.invoke(keep, fields)
    assert event.target.read_bytes() == b"Mine"
    assert not service.invoke("library.lyrics.local.interrupted", {})["entries"]
