"""0.8.62: audio-only .webm and .mkv files are proposed the .mka name (``matroska_rename_to_mka``).

Plex, Jellyfin, Emby and Navidrome skip .webm and audio-only .mkv files and add the same file
named .mka. With the setting on (off by default), ``library.content_mismatch.audit`` lists each
.webm and .mkv Library file whose every track is audio as kind ``mka_name``; the content-mismatch
rename renames it through the filename-only transaction (verified backup, journal, Undo), inside
the Plex playlist carry's scope, and the media servers are told the old and new paths. A file
with a video or subtitle track, unreadable tracks or a taken name is never proposed. Synthetic
files from the branch's EBML writer only.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from beatneat.application.duplicate_copies import load_rows
from beatneat.application.filename_rename import FilenameRenameService
from beatneat.application.video_tracks import VideoTrackIndex
from beatneat.audio.synthetic_media import matroska_tag, write_matroska
from beatneat.automation import content_mismatch_operations
from beatneat.automation.media_server_operations import MediaServerOperations
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.media_server_receipts import media_changes_for_operation
from beatneat.db.repositories import InventoryRepository

AUDIT = "library.content_mismatch.audit"
PREVIEW = "library.content_mismatch.rename.preview"
EXECUTE = "library.content_mismatch.rename.execute"
UNDO = "library.content_mismatch.rename.undo"


class _Scope:
    def __init__(self) -> None:
        self.moves: list[tuple[Path, Path]] = []

    def moved(self, source: Path, target: Path) -> None:
        self.moves.append((source, target))

    def summary(self) -> dict[str, Any]:
        return {"carried": len(self.moves)}


class _Playlists:
    """The Plex playlist carry (and the rename user-data carry riding on its scope), stubbed."""

    def __init__(self) -> None:
        self.scopes: list[tuple[str, list[Path], _Scope]] = []

    @contextmanager
    def scope(self, sources: Any, *, operation_kind: str, **_kwargs: Any) -> Iterator[_Scope]:
        scope = _Scope()
        self.scopes.append((operation_kind, [Path(path) for path in sources], scope))
        yield scope


class _Servers:
    """Jellyfin, Emby and Navidrome, stubbed: the changes each refresh would send."""

    def __init__(self) -> None:
        self.sent: list[tuple[tuple[str, str], ...]] = []

    def any_integration_enabled(self) -> bool:
        return True

    def preview_changes(self, changes: Sequence[tuple[str, str]]) -> Any:
        raise AssertionError("no preview is asked")

    def refresh_changes(self, changes: Sequence[tuple[str, str]]) -> dict[str, Any]:
        self.sent.append(tuple(changes))
        return {"jellyfin": {"status": "requested"}}

    def check_lidarr(self, library_roots: Sequence[str]) -> dict[str, Any]:
        return {"status": "disabled"}


def _tags(title: str) -> list[bytes]:
    return [
        matroska_tag([("TITLE", title), ("ARTIST", "Tide Pool")], level=30),
        matroska_tag([("TITLE", "Low Tide")], level=50),
    ]


def _service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **settings: Any
) -> tuple[AutomationService, _Playlists, list[list[Path]], _Servers]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    library = tmp_path / "Music"
    library.mkdir(exist_ok=True)
    (tmp_path / "backups").mkdir()
    service.add_root(library)
    service.scan(roots=[library])
    service.update_settings({"backup_directory": str(tmp_path / "backups"), **settings})
    playlists = _Playlists()
    synced: list[list[Path]] = []
    monkeypatch.setattr(service, "_plex_playlists", lambda: playlists)

    def plex_after(paths: list[Path], **_kwargs: Any) -> dict[str, Any]:
        synced.append(list(paths))
        return {"status": "stubbed"}

    monkeypatch.setattr(service, "_automatic_plex_after_apply", plex_after)
    servers = _Servers()
    monkeypatch.setattr(
        service,
        "media_server_operations",
        MediaServerOperations(
            servers,
            lambda operation: media_changes_for_operation(service.session_factory, operation),
        ),
    )
    return service, playlists, synced, servers


def _record(service: AutomationService, path: Path) -> Any:
    with service.session_factory() as session:
        return InventoryRepository(session).get_by_path(path)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _key(path: str | Path) -> str:
    return os.path.normcase(str(path))


def test_the_setting_is_off_by_default_and_proposes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert UserSettings().matroska_rename_to_mka is False
    song = write_matroska(tmp_path / "Music" / "Low Tide.webm", doc_type="webm", tags=_tags("A"))
    service, _playlists, _synced, _servers = _service(tmp_path, monkeypatch)
    try:
        audit = service.invoke(AUDIT, {})
        preview = service.invoke(PREVIEW, {"paths": [str(song)]})
    finally:
        service.close()
    assert audit["settings"] == {"matroska_rename_to_mka": False}
    assert audit["items"] == [] and audit["counts"]["mka_names"] == 0
    item = preview["items"][0]
    assert (item["kind"], item["status"], item["reason"]) == (
        "mka_name",
        "refused",
        "matroska_rename_to_mka_off",
    )
    assert preview["executable"] is False and preview["confirmation_id"] is None
    assert song.exists() and not song.with_suffix(".mka").exists()


def test_audio_only_webm_and_mkv_are_renamed_with_backup_carry_servers_and_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    album = tmp_path / "Music" / "Tide Pool" / "Low Tide"
    webm = write_matroska(album / "01 Low Tide.webm", doc_type="webm", tags=_tags("Low Tide"))
    mkv = write_matroska(album / "02 Undertow.mkv", tags=_tags("Undertow"), second_audio=True)
    video = write_matroska(album / "03 Undertow (video).mkv", video=True, tags=_tags("V"))
    clip = write_matroska(album / "04 Clip.webm", doc_type="webm", video=True)
    subtitled = write_matroska(album / "05 Words.mkv", subtitle=True, tags=_tags("Words"))
    sources = [webm, mkv, video, clip, subtitled]
    before = {path: _digest(path) for path in sources}
    service, playlists, synced, servers = _service(
        tmp_path, monkeypatch, matroska_rename_to_mka=True
    )
    try:
        records = {path: _record(service, path) for path in (webm, mkv)}
        audit = service.invoke(AUDIT, {})
        preview = service.invoke(PREVIEW, {"paths": [str(path) for path in sources]})
        result = service.invoke(
            EXECUTE,
            {
                "paths": [str(path) for path in sources],
                "confirmation_id": preview["confirmation_id"],
            },
        )
        receipt = FilenameRenameService(service.session_factory).committed_receipt(
            result["operation_id"]
        )
        moved = {path: _record(service, path.with_suffix(".mka")) for path in (webm, mkv)}
        audit_after = service.invoke(AUDIT, {})
        undone = service.invoke(UNDO, {"operation_id": result["operation_id"]})
        restored = {path: _record(service, path) for path in (webm, mkv)}
    finally:
        service.close()

    # The audit proposes the two audio-only files; the video and subtitle files are left out.
    proposed = {item["path"]: item for item in audit["items"]}
    assert set(proposed) == {str(webm), str(mkv)}
    for path in (webm, mkv):
        item = proposed[str(path)]
        assert item["kind"] == "mka_name" and item["content"] == "matroska"
        assert item["suggested_path"] == str(path.with_suffix(".mka"))
        assert item["next_step"] == {"operation": PREVIEW, "arguments": {"paths": [str(path)]}}
        assert not item["suggested_path_exists"] and not item["suggested_path_claimed"]
        assert "Plex, Jellyfin, Emby and Navidrome" in item["message"]
    assert proposed[str(webm)]["extension_format"] == "webm"
    assert proposed[str(mkv)]["extension_format"] == "matroska"
    assert audit["counts"]["mka_names"] == 2 and audit["counts"]["mismatched"] == 0
    assert audit["counts"]["mka_left_out"] == {"not_audio_only": 3, "tracks_unreadable": 0}

    # The exact preview: every old path and new path, bound to the bytes and the setting.
    by_path = {item["path"]: item for item in preview["items"]}
    assert preview["files"] == [
        {"path": str(path), "target_path": str(path.with_suffix(".mka"))} for path in (webm, mkv)
    ]
    for path in (video, clip, subtitled):
        assert (by_path[str(path)]["status"], by_path[str(path)]["reason"]) == (
            "skipped",
            "matroska_not_audio_only",
        )
    assert preview["settings"]["matroska_rename_to_mka"] is True
    assert preview["recovery_capacity"] is not None

    # The rename: the bytes are unchanged, a verified backup is kept, the record follows.
    assert result["renamed_count"] == 2 and result["kinds"] == {"mka_name": 2}
    assert result["changes"] == [
        {"source": str(path), "target": str(path.with_suffix(".mka"))} for path in (webm, mkv)
    ]
    assert result["registration"] == {"scan": "done", "integrity_audit": "done"}
    assert [Path(item.target_path) for item in receipt.plan.members] == [
        webm.with_suffix(".mka"),
        mkv.with_suffix(".mka"),
    ]
    assert all(backup.is_file() for backup in receipt.backup_paths)
    assert [_digest(backup) for backup in receipt.backup_paths] == [before[webm], before[mkv]]
    for path in (webm, mkv):
        assert records[path] is not None and moved[path] is not None
        assert moved[path].id == records[path].id
    assert audit_after["counts"]["mka_names"] == 0

    # Plex: the playlist (and user-data) carry saw each move; Plex was synchronized.
    kind, carried, scope = playlists.scopes[0]
    assert kind == "library.content_mismatch.rename"
    assert carried == [webm, mkv]
    assert scope.moves == [(webm, webm.with_suffix(".mka")), (mkv, mkv.with_suffix(".mka"))]
    assert synced[0] == [webm.with_suffix(".mka"), mkv.with_suffix(".mka")]
    # The other media servers were told the old paths are gone and the new ones are there.
    rename_changes = {(_key(path), change) for path, change in servers.sent[0]}
    for path in (webm, mkv):
        assert (_key(path), "deleted") in rename_changes
        assert (_key(path.with_suffix(".mka")), "created") in rename_changes
    assert result["media_server_refresh"]["status"] == "reported"

    # Undo: the former names, the same bytes, the same records; the servers are told again.
    assert undone["restored_count"] == 2
    for path in sources:
        assert path.exists() and _digest(path) == before[path]
    assert not webm.with_suffix(".mka").exists() and not mkv.with_suffix(".mka").exists()
    assert all(restored[path].id == records[path].id for path in (webm, mkv))
    undo_changes = {(_key(path), change) for path, change in servers.sent[-1]}
    assert (_key(webm), "created") in undo_changes
    assert (_key(webm.with_suffix(".mka")), "deleted") in undo_changes


def test_a_taken_name_is_never_proposed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    music = tmp_path / "Music"
    on_disk = write_matroska(music / "On Disk.webm", doc_type="webm")
    (music / "On Disk.mka").write_bytes(b"someone else's file")
    held = write_matroska(music / "Held.webm", doc_type="webm")
    holder = write_matroska(music / "Held.mka")
    twins = [
        write_matroska(music / "Twins.webm", doc_type="webm"),
        write_matroska(music / "Twins.mkv"),
    ]
    free = write_matroska(music / "Free.mkv")
    service, _playlists, _synced, _servers = _service(
        tmp_path, monkeypatch, matroska_rename_to_mka=True
    )
    try:
        # A current Library record keeps holding Held.mka although its file went away.
        holder.unlink()
        assert _record(service, holder) is not None
        audit = service.invoke(AUDIT, {})
        alone = service.invoke(PREVIEW, {"paths": [str(twins[0])]})
        both = service.invoke(PREVIEW, {"paths": [str(path) for path in twins]})
        refused = service.invoke(PREVIEW, {"paths": [str(on_disk), str(held)]})
    finally:
        service.close()

    items = {Path(item["path"]).name: item for item in audit["items"]}
    assert items["On Disk.webm"]["suggested_path_exists"] is True
    assert items["Held.webm"]["suggested_path_in_inventory"] is True
    assert items["Twins.webm"]["suggested_path_claimed"] is True
    assert items["Twins.mkv"]["suggested_path_claimed"] is True
    for name in ("On Disk.webm", "Held.webm", "Twins.webm", "Twins.mkv"):
        assert "next_step" not in items[name], name
    assert items["Free.mkv"]["next_step"]["operation"] == PREVIEW
    assert str(free.with_suffix(".mka")) == items["Free.mkv"]["suggested_path"]

    # Previewed alone or together, the twins are refused: the other one wants the name too.
    assert [(item["status"], item["reason"]) for item in alone["items"]] == [
        ("refused", "target_claimed")
    ]
    assert [(item["status"], item["reason"]) for item in both["items"]] == [
        ("refused", "target_claimed"),
        ("refused", "target_claimed"),
    ]
    assert both["confirmation_id"] is None
    assert [(item["status"], item["reason"]) for item in refused["items"]] == [
        ("refused", "target_exists"),
        ("refused", "target_exists"),
    ]
    assert (music / "On Disk.mka").read_bytes() == b"someone else's file"


def test_a_name_in_another_letter_case_is_taken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows: a folder read case-sensitively (or a share) may hold SONG.MKA beside the
    song.mka that does not exist yet; the name counts as taken."""

    folder = tmp_path / "folder"
    folder.mkdir()
    (folder / "SONG.MKA").write_bytes(b"x")
    target = folder / "song.mka"
    monkeypatch.setattr(content_mismatch_operations.os.path, "lexists", lambda _path: False)
    monkeypatch.setattr(content_mismatch_operations.os, "name", "nt")
    assert content_mismatch_operations.name_taken(target) is True
    assert content_mismatch_operations.name_taken(folder / "other.mka") is False
    # A folder that cannot be listed: nothing is proposed into it.
    assert content_mismatch_operations.name_taken(tmp_path / "missing" / "song.mka") is True


def test_unreadable_tracks_and_a_changed_setting_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    music = tmp_path / "Music"
    broken = write_matroska(music / "Broken.webm", doc_type="webm")
    song = write_matroska(music / "Song.mkv")
    service, _playlists, _synced, _servers = _service(
        tmp_path, monkeypatch, matroska_rename_to_mka=True
    )
    try:
        broken.write_bytes(b"\x1a\x45\xdf\xa3" + b"\xff" * 64)
        unreadable = service.invoke(PREVIEW, {"paths": [str(broken)]})
        preview = service.invoke(PREVIEW, {"paths": [str(song)]})
        service.update_settings({"matroska_rename_to_mka": False})
        with pytest.raises(ValueError, match="confirmation"):
            service.invoke(
                EXECUTE, {"paths": [str(song)], "confirmation_id": preview["confirmation_id"]}
            )
    finally:
        service.close()
    item = unreadable["items"][0]
    assert (item["status"], item["reason"]) == ("refused", "matroska_tracks_unreadable")
    assert preview["items"][0]["status"] == "ready"
    assert song.exists() and not song.with_suffix(".mka").exists()


def test_video_files_stay_out_of_duplicates_and_renames(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.61's video track checks keep every Matroska and WebM file with a video track out of
    Duplicates (under Include too), whatever the .mka setting says; neither is it proposed a new
    name."""

    music = tmp_path / "Music"
    tags = _tags("Love Shack")
    videos = [
        write_matroska(music / "Love Shack (video).mkv", video=True, tags=tags),
        write_matroska(music / "Love Shack (clip).webm", doc_type="webm", video=True, tags=tags),
    ]
    audio = write_matroska(music / "Love Shack.webm", doc_type="webm", tags=tags)
    service, _playlists, _synced, _servers = _service(
        tmp_path, monkeypatch, matroska_rename_to_mka=True
    )
    try:
        rows = load_rows(
            service.session_factory,
            videos=VideoTrackIndex(service.session_factory, policy="include"),
        )
        audit = service.invoke(AUDIT, {})
    finally:
        service.close()
    assert [Path(row.path).name for row in rows] == [audio.name]
    assert [item["path"] for item in audit["items"]] == [str(audio)]
    assert all(path.exists() for path in videos)


def test_a_matroska_video_under_another_name_is_never_renamed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T0994 (high): Matroska bytes under any name pass the track check before either kind of
    rename. A Matroska video named .mp3 is listed without a rename step, its preview is never
    executable (with the .mka setting off or on), and it claims no name a sibling wants. An
    audio-only Matroska file under an .mp3 name is still renamed to .mka, its content's
    extension."""

    music = tmp_path / "Music"
    video = write_matroska(music / "Clip.mp3", video=True, tags=_tags("Clip"))
    subtitled = write_matroska(music / "Words.mp3", subtitle=True, tags=_tags("Words"))
    audio = write_matroska(music / "Song.mp3", tags=_tags("Song"))
    sibling = write_matroska(music / "Clip.webm", doc_type="webm", tags=_tags("Clip"))
    service, _playlists, _synced, _servers = _service(tmp_path, monkeypatch)
    try:
        assert service._settings().matroska_rename_to_mka is False
        previews = [service.invoke(PREVIEW, {"paths": [str(video), str(subtitled)]})]
        audits = [service.invoke(AUDIT, {})]
        with pytest.raises(ValueError):
            service.invoke(EXECUTE, {"paths": [str(video)], "confirmation_id": "0" * 32})
        service.update_settings({"matroska_rename_to_mka": True})
        previews.append(service.invoke(PREVIEW, {"paths": [str(video), str(subtitled)]}))
        audits.append(service.invoke(AUDIT, {}))
        webm = service.invoke(PREVIEW, {"paths": [str(sibling)]})
        renamed = service.invoke(PREVIEW, {"paths": [str(audio)]})
    finally:
        service.close()

    for preview in previews:
        assert [(item["status"], item["reason"]) for item in preview["items"]] == [
            ("skipped", "matroska_not_audio_only"),
            ("skipped", "matroska_not_audio_only"),
        ]
        assert preview["executable"] is False and preview["confirmation_id"] is None
    for audit in audits:
        listed = {item["path"]: item for item in audit["items"]}
        for held in (video, subtitled):
            assert "next_step" not in listed[str(held)]
            assert listed[str(held)]["matroska_tracks"] == "not_audio_only"
        assert listed[str(audio)]["next_step"]["operation"] == PREVIEW
    # Clip.mp3 is a video, so it wants no name: Clip.webm's .mka name is its own.
    assert not {item["path"]: item for item in audits[1]["items"]}[str(sibling)][
        "suggested_path_claimed"
    ]
    assert webm["items"][0]["status"] == "ready" and webm["executable"] is True
    assert renamed["items"][0]["status"] == "ready"
    assert renamed["items"][0]["target_path"] == str(audio.with_suffix(".mka"))
    assert video.exists() and subtitled.exists() and not video.with_suffix(".mka").exists()


# -- local playlist files (0.8.60's playlist_files_follow_changes) ------------------------------


def _playlisted(tmp_path: Path) -> tuple[Path, Path, bytes]:
    album = tmp_path / "Music" / "Tide Pool" / "Low Tide"
    song = write_matroska(album / "01 Low Tide.webm", doc_type="webm", tags=_tags("Low Tide"))
    playlist = tmp_path / "Music" / "Favourites.m3u8"
    original = b"#EXTM3U\r\nTide Pool/Low Tide/01 Low Tide.webm\r\nElsewhere/Other.mp3\r\n"
    playlist.write_bytes(original)
    return song, playlist, original


def test_a_local_playlist_follows_a_webm_renamed_to_mka_and_undo_restores_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rename carries local M3U and M3U8 entries like every other rename: the preview shows
    the exact line and binds it, the rename writes it with the file, and Undo puts the playlist
    back byte for byte."""

    song, playlist, original = _playlisted(tmp_path)
    target = song.with_suffix(".mka")
    service, _playlists, _synced, _servers = _service(
        tmp_path, monkeypatch, matroska_rename_to_mka=True
    )
    try:
        assert service._settings().playlist_files_follow_changes is True  # the default
        preview = service.invoke(PREVIEW, {"paths": [str(song)]})
        untouched = playlist.read_bytes()
        result = service.invoke(
            EXECUTE, {"paths": [str(song)], "confirmation_id": preview["confirmation_id"]}
        )
        renamed = playlist.read_bytes()
        undone = service.invoke(UNDO, {"operation_id": result["operation_id"]})
        restored = playlist.read_bytes()
    finally:
        service.close()

    (edit,) = preview["playlist_edits"]
    assert edit["original"]["identity"]["path"] == str(playlist)
    assert edit["entries"] == [
        {
            "line": 2,
            "before": "Tide Pool/Low Tide/01 Low Tide.webm",
            "after": "Tide Pool/Low Tide/01 Low Tide.mka",
        }
    ]
    assert preview["playlist_problems"] == [] and preview["executable"] is True
    assert preview["recovery_capacity"]["planned_file_count"] == 2
    assert untouched == original
    assert result["playlist_edits"] == preview["playlist_edits"]
    assert renamed == original.replace(b"01 Low Tide.webm", b"01 Low Tide.mka")
    assert undone["restored_count"] == 1 and song.exists() and not target.exists()
    assert restored == original


def test_a_playlist_changed_after_the_preview_refuses_the_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song, playlist, original = _playlisted(tmp_path)
    service, _playlists, _synced, _servers = _service(
        tmp_path, monkeypatch, matroska_rename_to_mka=True
    )
    try:
        preview = service.invoke(PREVIEW, {"paths": [str(song)]})
        changed = original + b"Tide Pool/Low Tide/01 Low Tide.webm\r\n"
        playlist.write_bytes(changed)
        with pytest.raises(ValueError, match="confirmation"):
            service.invoke(
                EXECUTE, {"paths": [str(song)], "confirmation_id": preview["confirmation_id"]}
            )
        # Turned off, the playlist is left as it is and no line is bound.
        service.update_settings({"playlist_files_follow_changes": False})
        off = service.invoke(PREVIEW, {"paths": [str(song)]})
        service.invoke(EXECUTE, {"paths": [str(song)], "confirmation_id": off["confirmation_id"]})
    finally:
        service.close()
    assert off["playlist_edits"] == [] and off["confirmation_id"] != preview["confirmation_id"]
    assert playlist.read_bytes() == changed
    assert song.with_suffix(".mka").exists() and not song.exists()


def test_a_playlist_that_cannot_be_checked_holds_the_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song, playlist, _original = _playlisted(tmp_path)
    # An M3U8 playlist that is not UTF-8 cannot be read safely, so it may name the file.
    legacy = playlist.with_name("Legacy.m3u8")
    legacy_bytes = b"#EXTM3U\n# Caf\xe9\nTide Pool/Low Tide/01 Low Tide.webm\n"
    legacy.write_bytes(legacy_bytes)
    service, _playlists, _synced, _servers = _service(
        tmp_path, monkeypatch, matroska_rename_to_mka=True
    )
    try:
        preview = service.invoke(PREVIEW, {"paths": [str(song)]})
        with pytest.raises(ValueError, match="cannot be checked"):
            service.invoke(EXECUTE, {"paths": [str(song)], "confirmation_id": "0" * 32})
    finally:
        service.close()
    assert preview["executable"] is False and preview["confirmation_id"] is None
    assert [problem["path"] for problem in preview["playlist_problems"]] == [str(legacy)]
    assert "nothing is renamed" in preview["playlist_refusal"]
    assert legacy.read_bytes() == legacy_bytes
    assert song.exists() and not song.with_suffix(".mka").exists()


def test_the_library_note_counts_only_while_a_skipping_server_is_set_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.mka_names import (
        configured_skipping_servers,
        library_note,
        noted_names,
    )
    from beatneat.domain.library import InventoryFilter

    music = tmp_path / "Music"
    write_matroska(music / "One.webm", doc_type="webm")
    write_matroska(music / "Two.MKV", video=True)
    write_matroska(music / "Three.mka")
    service, _playlists, _synced, _servers = _service(tmp_path, monkeypatch)
    scope = InventoryFilter(include_unavailable=False)
    plex = UserSettings(plex_enabled=True)
    try:
        with service.session_factory() as session:
            counts = (
                noted_names(session, scope, UserSettings()),
                noted_names(session, scope, plex),
                noted_names(
                    session, scope, UserSettings(plex_enabled=True, matroska_rename_to_mka=True)
                ),
            )
    finally:
        service.close()
    # Counted by name only (a video file too: the note names the files the servers skip).
    assert counts == (0, 2, 0)
    assert configured_skipping_servers(UserSettings()) == ()
    assert configured_skipping_servers(plex) == ("Plex",)
    assert library_note(("Plex",), 2).startswith("Plex skips the 2 .webm and .mkv files here.")
    assert library_note(("Plex", "Emby"), 1).startswith("Plex and Emby skip the 1 .webm and .mkv")


def test_the_check_up_counts_the_proposed_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_matroska(tmp_path / "Music" / "Song.webm", doc_type="webm")
    service, _playlists, _synced, _servers = _service(
        tmp_path, monkeypatch, matroska_rename_to_mka=True
    )
    try:
        from beatneat.automation.checkup_operations import _run_explicit_audit

        counts = _run_explicit_audit(
            service,
            "content_mismatch",
            lambda: False,
            lambda _done, _total, _message: None,
            backup_checkpoint=None,
        )
    finally:
        service.close()
    # The words of the tool's own page.
    assert counts.found == 1 and counts.summary == "1 file to rename"
