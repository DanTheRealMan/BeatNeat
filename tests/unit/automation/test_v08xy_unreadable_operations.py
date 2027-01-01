"""Files BeatNeat cannot read, and their recoverable removal (0.8.x, unreleased; part Y4).

Example: 61 files stayed unreadable on the current fingerprint chain; most have a
readable copy of the same song, and the backups hold the same bytes. ``library.unreadable.list``
lists them with their readable copies and whether the file name agrees with the tags;
``library.unreadable.recycle.preview`` / ``.execute`` remove the ones with a confirmed readable
copy recoverably (managed recovery for a network file), carrying their playlist entries to the
copy, and ``library.recovery.restore`` brings them back. Synthetic files and a temporary library.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import update
from tests.lossy_made_fixtures import journal_conversion
from tests.unit.application.test_v0911_sound_origins import record
from tests.unit.automation.test_v0766_duplicate_whole_albums import _track as _rush_track

from beatneat.application import companion_removal, duplicate_recycle
from beatneat.automation import service as service_module
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import normalize_path


def _track(path: Path, **options: Any) -> Path:
    """A synthetic MP3 tagged with generic names only."""

    options.setdefault("artist", "Your Artist")
    options.setdefault("album", "Your Album")
    options.setdefault("album_artist", "Your Artist")
    return _rush_track(path, **options)


def _state(service: AutomationService, path: Path, **values: Any) -> None:
    with service.session_factory.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.normalized_path == normalize_path(path))
            .values(**values)
        )


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    files = {
        # Unreadable, with a readable copy of the same song elsewhere.
        "unreadable": _track(
            music / "Old" / "Your Artist - Song A.mp3", title="Song A", number=1, marker=b"OLD-A"
        ),
        "copy": _track(music / "Your Artist" / "01 Song A.mp3", title="Song A", number=1),
        # Named after Song A but tagged Song B: the Song B copy is not its copy.
        "mismatch": _track(
            music / "Mixed" / "Your Artist - Song A.mp3", title="Song B", number=2, marker=b"MIX"
        ),
        "song_b": _track(music / "Your Artist" / "02 Song B.mp3", title="Song B", number=2),
        # Unreadable without any readable copy.
        "alone": _track(music / "Old" / "Your Artist - Song C.mp3", title="Song C", number=3),
    }
    service.add_root(music)
    service.scan(roots=[music])
    for key in ("unreadable", "mismatch", "alone"):
        _state(
            service,
            files[key],
            fingerprint_state="failed",
            fingerprint_engine_version=2,
            fingerprint_failure_kind="drm_protected" if key != "alone" else "not_audio",
        )
    for key in ("copy", "song_b"):
        _state(service, files[key], fingerprint_state="ready")
    backups = tmp_path / "recovery"
    backups.mkdir()
    service.update_settings({"backup_directory": str(backups)})
    try:
        yield service, music, files
    finally:
        service.close()


def test_the_list_names_kinds_copies_and_name_tag_disagreements(library: Any) -> None:
    service, _music, files = library

    listed = service.invoke("library.unreadable.list", {})

    assert listed["read_only"] is True and listed["count"] == 3
    assert listed["by_kind"] == {"drm_protected": 2, "not_audio": 1}
    by_path = {Path(item["path"]): item for item in listed["items"]}
    unreadable = by_path[files["unreadable"]]
    assert unreadable["status"] == "removable" and unreadable["kind"] == "drm_protected"
    assert unreadable["copy"] == str(files["copy"])
    assert unreadable["message"].startswith("Copy-protected (DRM)")
    mismatch = by_path[files["mismatch"]]
    assert mismatch["name_agrees"] is False and mismatch["name_title"] == "Song A"
    assert mismatch["status"] == "name_tags_disagree" and mismatch["copy"] is None
    assert by_path[files["alone"]]["status"] == "no_readable_copy"
    assert listed["removable_count"] == 1
    assert listed["next_step"]["operation"] == "library.unreadable.recycle.preview"
    only = service.invoke("library.unreadable.list", {"kinds": ["not_audio"]})
    assert [item["path"] for item in only["items"]] == [str(files["alone"])]


def test_a_fingerprinted_file_stays_in_full_decode_findings_only(library: Any) -> None:
    from beatneat.db.decode_verify_repository import DecodeVerifyStore, VerificationEntry
    from beatneat.domain.decode_verify import DecodeMeasurement, verdict

    service, _music, files = library
    store = DecodeVerifyStore(service.session_factory)
    measurement = DecodeMeasurement(status="undecodable")
    ready = files["copy"]
    pending = files["alone"]
    _state(service, pending, fingerprint_state="not_started", fingerprint_failure_kind=None)
    entries = [
        VerificationEntry(
            str(path),
            path.stat().st_size,
            path.stat().st_mtime_ns,
            measurement,
            verdict(measurement, "standard"),
            "standard",
        )
        for path in (ready, pending)
    ]
    assert store.put_many(entries) == 2
    assert store.page(["undecodable"], limit=10)[1] == 2
    listed = service.invoke("library.unreadable.list", {})["decode_failures"]
    assert listed["count"] == 1
    assert [item["path"] for item in listed["items"]] == [str(pending)]


def test_unreadable_removal_previews_playlist_choice_and_restores_exact_bytes(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music, files = library
    source = files["unreadable"]
    playlist = music / "Review.m3u8"
    unrelated = b"#EXTM3U\r\nKeep/Other.mp3\r\n"
    original = unrelated + str(source.relative_to(music)).encode() + b"\r\n"
    playlist.write_bytes(original)
    service.update_settings({"local_removal_destination": "windows_recycle_bin"})
    monkeypatch.setattr(duplicate_recycle, "is_network_path", lambda _path: False)
    monkeypatch.setattr(
        duplicate_recycle,
        "send2trash",
        lambda _path: pytest.fail("Explicit managed recovery must not call Recycle Bin"),
    )
    args = {"paths": [str(source)]}
    choice = service.invoke("library.unreadable.recycle.preview", args)
    assert choice["playlist_choice_required"] and choice["confirmation_id"] is None
    chosen_args = {**args, "playlist_removal_choice": "use_recovery"}
    plan = service.invoke("library.unreadable.recycle.preview", chosen_args)
    assert plan["removal_destinations"] == {str(source): "managed_recovery"}
    assert [edit["original"]["identity"]["path"] for edit in plan["playlist_edits"]] == [
        str(playlist)
    ]
    assert plan["recovery_capacity"]["planned_file_count"] == 2
    playlist.write_bytes(original + b"# new comment\r\n")
    with pytest.raises(ValueError, match="confirmation"):
        service.invoke(
            "library.unreadable.recycle.execute",
            {**chosen_args, "confirmation_id": plan["confirmation_id"]},
        )
    assert source.is_file()
    playlist.write_bytes(original)
    fresh = service.invoke("library.unreadable.recycle.preview", chosen_args)
    removed = service.invoke(
        "library.unreadable.recycle.execute",
        {**chosen_args, "confirmation_id": fresh["confirmation_id"]},
    )
    assert removed["removed_count"] == 1
    assert playlist.read_bytes() == unrelated
    restore = service.preview_recovery_restore(run_ids=[removed["run_id"]])
    service.execute_recovery_restore(
        run_ids=[removed["run_id"]], confirmation_id=restore["confirmation_id"]
    )
    assert source.is_file() and playlist.read_bytes() == original


def test_the_preview_refuses_what_has_no_confirmed_copy_or_a_better_backup(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files = library
    paths = [files["unreadable"], files["mismatch"], files["alone"], files["copy"]]

    preview = service.preview_unreadable_recycle(paths)

    states = {Path(item["path"]): (item["status"], item.get("reason")) for item in preview["items"]}
    assert states[files["unreadable"]] == ("ready", None)
    assert states[files["mismatch"]] == ("refused", "name_tags_disagree")
    assert states[files["alone"]] == ("refused", "no_readable_copy")
    assert states[files["copy"]] == ("refused", "not_unreadable")
    assert preview["confirmation_id"] and preview["ready_count"] == 1
    assert next(item for item in preview["items"] if item["status"] == "ready")["backup"] == {
        "status": "no_mirror_folders"
    }
    chosen = service.preview_unreadable_recycle(
        [files["unreadable"]], copies={str(files["unreadable"]): str(files["song_b"])}
    )
    assert chosen["items"][0]["reason"] == "copy_not_listed"

    # A backup copy that decodes better means replace, not remove.
    mirror = files["unreadable"].parent.parent.parent / "Mirror"
    service.update_settings(
        {"genre_restore_mirror_roots": [f"{files['unreadable'].parent.parent} = {mirror}"]}
    )
    from beatneat.automation import audio_repair_operations

    def better(_self: Any, paths: Any) -> dict[str, Any]:
        return {
            "items": [
                {
                    "path": str(path),
                    "status": "ready",
                    "plan": {
                        "copy": str(mirror / path.name),
                        "errors_before": 9,
                        "errors_after": 0,
                    },
                }
                for path in paths
            ]
        }

    monkeypatch.setattr(audio_repair_operations.AudioRepairOperations, "backup_preview", better)
    monkeypatch.setattr(
        "beatneat.audio.quality_analysis.resolve_ffmpeg", lambda _configured: "ffmpeg"
    )
    refused = service.preview_unreadable_recycle([files["unreadable"]])
    assert refused["items"][0]["reason"] == "backup_decodes_better"
    assert refused["confirmation_id"] is None
    listed = service.list_unreadable_files(check_backups=True)
    item = next(entry for entry in listed["items"] if entry["path"] == str(files["unreadable"]))
    assert item["status"] == "backup_better"
    assert item["backup"]["replace"] == "audio.replace_from_backup"


@pytest.mark.parametrize("network", [False, True])
def test_execute_removes_recoverably_and_the_restore_brings_it_back(
    library: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, network: bool
) -> None:
    service, _music, files = library
    service.update_settings({"local_removal_destination": "windows_recycle_bin"})
    monkeypatch.setattr(service_module, "is_network_path", lambda _path: network)
    monkeypatch.setattr(duplicate_recycle, "is_network_path", lambda _path: network)
    bin_path = tmp_path / "$Recycle.Bin"
    if not network:
        bin_path.mkdir()

        def send_to_bin(raw: str) -> None:
            Path(raw).rename(bin_path / str(len(list(bin_path.iterdir()))))

        monkeypatch.setattr(duplicate_recycle, "send2trash", send_to_bin)
        monkeypatch.setattr(companion_removal, "send2trash", send_to_bin)
    target = files["unreadable"]
    original = target.read_bytes()
    original_check = service.preview_unreadable_recycle([target])["confirmation_id"]
    companion = target.with_suffix(".lrc")
    companion.write_bytes(b"[00:00.00]Synthetic lyrics")
    preview = service.preview_unreadable_recycle([target])
    assert preview["recovery_capacity"] is not None
    assert preview["confirmation_id"] != original_check
    item = preview["items"][0]
    assert item["companion_paths"] == [str(companion)]
    status = companion.stat()
    companion.write_bytes(b"[00:00.00]Different lyrics")
    os.utime(companion, ns=(status.st_atime_ns, status.st_mtime_ns))
    with pytest.raises(ValueError, match="changed"):
        service.execute_unreadable_recycle([target], confirmation_id=preview["confirmation_id"])
    assert target.read_bytes() == original
    assert companion.read_bytes() == b"[00:00.00]Different lyrics"
    preview = service.preview_unreadable_recycle([target])

    result = service.invoke(
        "library.unreadable.recycle.execute",
        {"paths": [str(target)], "confirmation_id": preview["confirmation_id"]},
    )
    assert result["removed_count"] == 1 and not target.exists()
    assert result["removed"][0]["companion_paths"] == [str(companion)]
    assert [entry["path"] for entry in result["companion_completed"]] == [str(companion)]
    assert not companion.exists()
    assert files["copy"].exists()
    assert result["media_changed"] is True and result["run_id"]
    if not network:
        assert {path.read_bytes() for path in bin_path.iterdir()} == {
            original,
            b"[00:00.00]Different lyrics",
        }
    restore = service.invoke("library.recovery.restore.preview", {"run_ids": [result["run_id"]]})
    expected_restores = 2 if network else 1
    assert restore["restorable_count"] == expected_restores
    assert {entry["path"] for entry in restore["restorable"]} == (
        {str(target), str(companion)} if network else {str(companion)}
    )
    from beatneat.db.models import DuplicateRecoveryEventModel

    with service.session_factory() as session:
        payloads = [
            str(row.payload_document)
            for row in session.query(DuplicateRecoveryEventModel).filter(
                DuplicateRecoveryEventModel.event_type == "COMPLETED"
            )
        ]
    assert any(
        result["unreadable_run_id"] in payload
        and '"unreadable_kind":"drm_protected"' in payload.replace(" ", "")
        and str(files["copy"]).replace("\\", "\\\\") in payload
        for payload in payloads
    )
    restored = service.invoke(
        "library.recovery.restore.execute",
        {"run_ids": [result["run_id"]], "confirmation_id": restore["confirmation_id"]},
    )
    assert restored["restored_count"] == expected_restores
    if network:
        assert target.read_bytes() == original
    else:
        assert not target.exists()
    assert companion.read_bytes() == b"[00:00.00]Different lyrics"


def test_companion_removal_failure_keeps_its_original_and_the_audio_is_restorable(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files = library
    monkeypatch.setattr(service_module, "is_network_path", lambda _path: True)
    monkeypatch.setattr(duplicate_recycle, "is_network_path", lambda _path: True)
    target = files["unreadable"]
    original = target.read_bytes()
    companion = target.with_suffix(".lrc")
    companion.write_bytes(b"[00:00.00]Synthetic lyrics")
    preview = service.preview_unreadable_recycle([target])

    def refuse_removal(*_args: Any, **_kwargs: Any) -> None:
        raise PermissionError("Synthetic refusal")

    monkeypatch.setattr(companion_removal, "_remove_verified_source", refuse_removal)
    result = service.execute_unreadable_recycle(
        [target], confirmation_id=preview["confirmation_id"]
    )

    assert result["removed_count"] == 1
    assert result["companion_completed"] == []
    assert [entry["path"] for entry in result["companion_failed"]] == [str(companion)]
    assert companion.read_bytes() == b"[00:00.00]Synthetic lyrics"
    restore = service.invoke("library.recovery.restore.preview", {"run_ids": [result["run_id"]]})
    assert [entry["path"] for entry in restore["restorable"]] == [str(target)]
    restored = service.invoke(
        "library.recovery.restore.execute",
        {"run_ids": [result["run_id"]], "confirmation_id": restore["confirmation_id"]},
    )
    assert restored["restored_count"] == 1
    assert target.read_bytes() == original
    assert companion.read_bytes() == b"[00:00.00]Synthetic lyrics"


def test_a_file_changed_since_the_preview_is_refused(library: Any) -> None:
    service, _music, files = library
    preview = service.preview_unreadable_recycle([files["unreadable"]])
    with files["copy"].open("ab") as stream:  # the readable copy changed
        stream.write(b"\x00")

    with pytest.raises(ValueError, match="preview again"):
        service.execute_unreadable_recycle(
            [files["unreadable"]], confirmation_id=str(preview["confirmation_id"])
        )
    assert files["unreadable"].exists()


def test_the_removed_files_playlist_entries_go_to_its_readable_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.automation.test_v0745_plex_playlist_carry import FakePlex, Mapper

    from beatneat.application.plex_integration import PlexClient
    from beatneat.config import UserSettings

    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        music = tmp_path / "Music"
        unreadable = _track(music / "Your Artist - Song A.mp3", title="Song A", number=1)
        copy = _track(music / "Album" / "01 Song A.mp3", title="Song A", number=1, marker=b"KEPT")
        service.add_root(music)
        service.scan(roots=[music])
        _state(
            service,
            unreadable,
            fingerprint_state="failed",
            fingerprint_engine_version=2,
            fingerprint_failure_kind="audio_all_zero",
        )
        _state(service, copy, fingerprint_state="ready")
        plex = FakePlex()
        settings = UserSettings(
            plex_enabled=True,
            plex_credential_ref="keyring:synthetic",
            plex_library_key="1",
            plex_windows_root=str(music),
            plex_server_root="/music",
        )
        client = PlexClient("http://127.0.0.1:32400", transport=plex)
        monkeypatch.setattr(
            service, "_configured_plex", lambda **_kwargs: (settings, client, Mapper(music))
        )
        monkeypatch.setattr(
            "beatneat.application.duplicate_recycle.send2trash", lambda raw: Path(raw).unlink()
        )
        service.update_settings({"local_removal_destination": "windows_recycle_bin"})
        plex.add_track("101", "/music/Your Artist - Song A.mp3")
        plex.add_track("202", "/music/Album/01 Song A.mp3")
        plex.add_track("p", "/music/p.mp3")
        plex.add_playlist("9", "Favourites", ["p", "101"])

        preview = service.preview_unreadable_recycle([unreadable])
        result = service.execute_unreadable_recycle(
            [unreadable], confirmation_id=str(preview["confirmation_id"])
        )

        assert result["removed_count"] == 1 and not unreadable.exists()
        assert result["playlist_carry"]["carried_count"] == 1
        assert plex.keys("9") == ["p", "202"]
    finally:
        service.close()


def test_the_removed_files_plex_rating_goes_to_its_readable_copy_and_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from urllib.parse import parse_qs, urlparse

    from tests.unit.automation.test_v0745_plex_playlist_carry import FakePlex, Mapper

    from beatneat.application.plex_integration import PlexClient
    from beatneat.config import UserSettings

    class RatedPlex(FakePlex):
        def __init__(self) -> None:
            super().__init__()
            self.ratings: dict[str, float] = {}

        def __call__(
            self, method: str, url: str, headers: Any, timeout: float, limit: int
        ) -> bytes:
            parsed = urlparse(url)
            if method == "PUT" and parsed.path == "/:/rate":
                query = parse_qs(parsed.query)
                self.requests.append((method, parsed.path))
                self.ratings[query["key"][0]] = float(query["rating"][0])
                return b""
            return super().__call__(method, url, headers, timeout, limit)

        def _row(self, key: str, entry: int | None) -> dict[str, Any]:
            row = super()._row(key, entry)
            if key in self.ratings:
                row["userRating"] = self.ratings[key]
            return row

    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        music = tmp_path / "Music"
        unreadable = _track(music / "Your Artist - Song A.mp3", title="Song A", number=1)
        copy = _track(music / "Album" / "01 Song A.mp3", title="Song A", number=1, marker=b"KEPT")
        service.add_root(music)
        service.scan(roots=[music])
        _state(
            service,
            unreadable,
            fingerprint_state="failed",
            fingerprint_engine_version=2,
            fingerprint_failure_kind="drm_protected",
        )
        _state(service, copy, fingerprint_state="ready")
        backups = tmp_path / "recovery"
        backups.mkdir()
        service.update_settings(
            {
                "backup_directory": str(backups),
                "plex_enabled": True,
                "plex_credential_ref": "keyring:synthetic",
                "plex_library_key": "1",
                "plex_windows_root": str(music),
                "plex_server_root": "/music",
            }
        )
        plex = RatedPlex()
        settings = UserSettings(
            plex_enabled=True,
            plex_credential_ref="keyring:synthetic",
            plex_library_key="1",
            plex_windows_root=str(music),
            plex_server_root="/music",
        )
        client = PlexClient("http://127.0.0.1:32400", transport=plex)
        monkeypatch.setattr(
            service, "_configured_plex", lambda **_kwargs: (settings, client, Mapper(music))
        )
        monkeypatch.setattr(
            service, "_run_plex_mutation", lambda call, *args, **kw: call(*args, **kw)
        )
        monkeypatch.setattr(service_module, "is_network_path", lambda _path: True)
        monkeypatch.setattr(duplicate_recycle, "is_network_path", lambda _path: True)
        plex.add_track("101", "/music/Your Artist - Song A.mp3")
        plex.add_track("202", "/music/Album/01 Song A.mp3")
        plex.ratings["101"] = 8.0

        preview = service.preview_unreadable_recycle([unreadable])
        ready = preview["items"][0]
        assert ready["status"] == "ready" and ready["user_data_authority"]
        result = service.execute_unreadable_recycle(
            [unreadable], confirmation_id=str(preview["confirmation_id"])
        )

        assert result["removed_count"] == 1
        (carry,) = result["user_data_carries"]
        assert carry["state"] == "CARRIED" and plex.ratings["202"] == 8.0
        # The restore brings the file back and undoes the carry.
        restore = service.invoke(
            "library.recovery.restore.preview", {"run_ids": [result["run_id"]]}
        )
        restored = service.invoke(
            "library.recovery.restore.execute",
            {"run_ids": [result["run_id"]], "confirmation_id": restore["confirmation_id"]},
        )
        assert restored["restored_count"] == 1 and unreadable.exists()
        assert [item["result"] for item in restored["user_data_carry_undo"]] == ["undone"]
    finally:
        service.close()


def test_library_health_and_job_summaries_count_the_kinds(library: Any) -> None:
    from beatneat.application.unreadable_files import (
        health_fingerprint_failures,
        unreadable_summary,
    )

    service, _music, files = library
    _state(service, files["copy"], fingerprint_state="failed", fingerprint_engine_version=None)

    facts = health_fingerprint_failures(service.session_factory, service._settings())

    assert facts.unreadable == 3 and facts.by_kind == {"drm_protected": 2, "not_audio": 1}
    assert facts.unreadable_line == "3 files BeatNeat can't read (2 copy-protected)"
    assert facts.outdated == 1 and facts.outdated_paths == (str(files["copy"]),)
    assert facts.outdated_line == "1 file failed to fingerprint on an older version of BeatNeat"
    summary = unreadable_summary(service.session_factory, [files["unreadable"], files["alone"]])
    assert summary == "2 can't be read: 1 copy-protected (DRM), 1 not audio"


def test_damaged_sources_lists_a_copy_protected_wma(tmp_path: Path) -> None:
    from beatneat.audio.synthetic_media import write_wma

    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        music = tmp_path / "Music"
        protected = write_wma(
            music / "Your Artist - Song A.wma",
            tags={"Title": "Song A", "Author": "Your Artist"},
            drm=True,
        )
        plain = write_wma(music / "Your Artist - Song B.wma", tags={"Title": "Song B"})
        service.add_root(music)
        service.scan(roots=[music])

        service.integrity_audit([protected, plain])
        listed = service.invoke("review.damaged_sources.list", {})

        paths = {Path(item["path"]) for item in listed["items"]}
        assert protected in paths and plain not in paths
        (item,) = [entry for entry in listed["items"] if Path(entry["path"]) == protected]
        assert "Copy-protected (DRM)" in " ".join(str(value) for value in item.values())
    finally:
        service.close()


def test_a_copy_with_changed_sound_takes_no_songs_place_by_itself(library: Any) -> None:
    """0.9.11: the Sound workshop changed the only readable copy."""

    service, _music, files = library
    journal_conversion(
        service.session_factory,
        files["unreadable"],
        files["copy"],
        sound=record("tone", codec="mp3"),
        kept=True,
    )
    (item,) = service.invoke("library.unreadable.list", {"kinds": ["drm_protected"]})["items"][1:]
    assert item["path"] == str(files["unreadable"])
    assert (item["status"], item["copy"]) == ("only_changed_copy", None)
    (refused,) = service.preview_unreadable_recycle([files["unreadable"]])["items"]
    assert (refused["status"], refused["reason"]) == ("refused", "only_changed_copy")
    chosen = service.preview_unreadable_recycle(
        [files["unreadable"]], copies={str(files["unreadable"]): str(files["copy"])}
    )
    assert chosen["items"][0]["status"] == "ready"
    assert chosen["items"][0]["copy_chosen_by"] == "you"
