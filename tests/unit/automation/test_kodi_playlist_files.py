"""Kodi's playlist files follow every change that rewrites local playlist entries (0.8.64).

Each test runs a real route of the automation service against a synthetic library and a
synthetic Kodi playlist folder in a pytest tmp folder, written as Kodi writes its playlists
(``#EXTCPlayListM3U::M3U``, ``#EXTINF:<seconds>,<label>``, then the path as Kodi names it). No
Kodi is involved: Kodi's remote control never edits saved playlists.
"""

from __future__ import annotations

import os
import shutil
from codecs import BOM_UTF8
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0761_duplicate_copies import _mp3

from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths

OPTIONS = {"path_update_mode": "standardized", "naming_template": "{artist} - {title}.mp3"}
SERVER_ROOT = "smb://nas/Music"
BLANK = "Living room's playlist files weren't checked: Kodi: Playlist folder is blank."


def _use_kodi(service: AutomationService, music: Path, folder: Path | None) -> None:
    service.update_settings(
        {
            "media_server_kodi": [
                {
                    "enabled": True,
                    "name": "Living room",
                    "mappings": [{"local_root": str(music), "server_root": SERVER_ROOT}],
                    "playlist_folder": "" if folder is None else str(folder),
                }
            ]
        }
    )


def _line(music: Path, path: Path, root: str = SERVER_ROOT) -> str:
    return f"{root}/{path.relative_to(music).as_posix()}"


def _kodi_playlist(*paths: str, ending: str = "\n") -> str:
    return f"#EXTCPlayListM3U::M3U{ending}" + "".join(
        f"#EXTINF:{200 + number},Artist - Track {number}{ending}{path}{ending}"
        for number, path in enumerate(paths, start=1)
    )


@pytest.fixture
def kodi_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "Kodi" / "userdata" / "playlists" / "music"
    folder.mkdir(parents=True)
    return folder


@pytest.fixture
def seed(tmp_path: Path) -> UatSeedResult:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-kodi-playlists")


def test_a_review_move_rewrites_kodi_s_playlists_and_undo_puts_their_bytes_back(
    seed: UatSeedResult, kodi_folder: Path
) -> None:
    from beatneat.application.metadata_mutation import MetadataMutationError

    music, source = seed.media_directory, seed.source_path
    evening = kodi_folder / "Evening.m3u"
    evening_bytes = _kodi_playlist(_line(music, source), f"{SERVER_ROOT}/Other/02.mp3").encode()
    evening.write_bytes(evening_bytes)
    mixed = kodi_folder / "Mixed case.m3u8"
    mixed_line = _line(music, source, "SMB://NAS/music")
    mixed_bytes = BOM_UTF8 + _kodi_playlist(mixed_line, ending="\r\n").encode()
    mixed.write_bytes(mixed_bytes)
    with closing(AutomationService.open(seed.app_paths)) as service:
        _use_kodi(service, music, kodi_folder)
        service.approve(source, seed.candidate_id)
        preview = service.preview_review_apply(source, seed.candidate_id, **OPTIONS)
        target = Path(preview["manifest"]["target_path"])
        assert target != source
        edits = {edit["original"]["identity"]["path"]: edit for edit in preview["playlist_edits"]}
        assert set(edits) == {str(evening), str(mixed)}
        assert edits[str(evening)]["kodi"]["device"] == "Living room"
        assert edits[str(evening)]["entries"] == [
            {"line": 3, "before": _line(music, source), "after": _line(music, target)}
        ]
        assert edits[str(mixed)]["entries"][0]["after"] == _line(music, target, "SMB://NAS/music")
        assert preview["playlist_problems"] == [] and preview["playlist_notes"] == []
        assert evening.read_bytes() == evening_bytes

        receipt = service.execute_review_apply(
            source,
            seed.candidate_id,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            **OPTIONS,
        )
        assert not source.exists() and target.exists()
        assert evening.read_bytes() == evening_bytes.replace(
            _line(music, source).encode(), _line(music, target).encode()
        )
        assert mixed.read_bytes() == mixed_bytes.replace(
            mixed_line.encode(), _line(music, target, "SMB://NAS/music").encode()
        )

        # Undo needs the folder to be a Kodi playlist folder still.
        _use_kodi(service, music, None)
        with pytest.raises(MetadataMutationError, match="Kodi: Playlist folder"):
            service.undo_review_apply(receipt["operation_id"])
        assert target.exists()
        _use_kodi(service, music, kodi_folder)
        service.undo_review_apply(receipt["operation_id"])
        assert source.exists() and not target.exists()
        assert evening.read_bytes() == evening_bytes
        assert mixed.read_bytes() == mixed_bytes


def test_a_blank_playlist_folder_says_so_and_the_move_goes_ahead(
    seed: UatSeedResult, kodi_folder: Path
) -> None:
    music, source = seed.media_directory, seed.source_path
    evening = kodi_folder / "Evening.m3u"
    evening_bytes = _kodi_playlist(_line(music, source)).encode()
    evening.write_bytes(evening_bytes)
    with closing(AutomationService.open(seed.app_paths)) as service:
        _use_kodi(service, music, None)
        service.approve(source, seed.candidate_id)
        preview = service.preview_review_apply(source, seed.candidate_id, **OPTIONS)
        assert preview["playlist_edits"] == [] and preview["playlist_problems"] == []
        assert preview["playlist_notes"] == [{"path": None, "reason": BLANK}]
        assert preview["playlist_exception_confirmation_id"] is None
        service.execute_review_apply(
            source,
            seed.candidate_id,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            **OPTIONS,
        )
        assert not source.exists()
        assert evening.read_bytes() == evening_bytes


def test_a_rename_rewrites_kodi_s_playlist_and_its_undo_restores_it(
    seed: UatSeedResult, kodi_folder: Path
) -> None:
    music, source = seed.media_directory, seed.source_path
    evening = kodi_folder / "Evening.m3u"
    evening_bytes = _kodi_playlist(_line(music, source)).encode()
    evening.write_bytes(evening_bytes)
    smart = kodi_folder / "This album.xsp"
    smart_bytes = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>\n<smartplaylist type="songs">'
        f'<rule field="filename" operator="is"><value>{source.name}</value></rule>'
        "</smartplaylist>\n"
    ).encode()
    smart.write_bytes(smart_bytes)
    with closing(AutomationService.open(seed.app_paths)) as service:
        _use_kodi(service, music, kodi_folder)
        service.update_settings(OPTIONS)
        preview = service.preview_filename_rename([source])
        (edit,) = preview["playlist_edits"]
        assert edit["original"]["identity"]["path"] == str(evening) and "kodi" in edit
        (note,) = preview["playlist_notes"]
        assert note["path"] == str(smart) and "filename rule" in note["reason"]
        receipt = service.execute_filename_rename(
            [source], confirmation_id=preview["confirmation_id"]
        )
        target = Path(receipt["changes"][0]["target"])
        assert evening.read_bytes() == evening_bytes.replace(
            _line(music, source).encode(), _line(music, target).encode()
        )
        assert smart.read_bytes() == smart_bytes
        service.undo_filename_rename(receipt["operation_id"])
        assert source.exists() and evening.read_bytes() == evening_bytes


@pytest.fixture
def duplicates(tmp_path: Path, kodi_folder: Path):  # type: ignore[no-untyped-def]
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    music.mkdir()
    service.update_settings(
        {
            "backup_directory": str(tmp_path / "backups"),
            "local_removal_destination": "managed_recovery",
            "duplicate_copies_location_priority": [
                str(music / "Main Library"),
                "*",
                str(music / "Device Copies"),
            ],
        }
    )
    service.add_root(music)
    _use_kodi(service, music, kodi_folder)
    try:
        yield service, music
    finally:
        service.close()


def test_only_an_older_list_needs_a_warning_after_two_songs_trade_names(
    duplicates: tuple[AutomationService, Path], kodi_folder: Path
) -> None:
    service, music = duplicates
    first = _mp3(music / "First.mp3", title="Second")
    second = _mp3(music / "Second.mp3", title="First", marker=b"BBBB")
    service.scan(roots=[music])
    current = kodi_folder / "Evening.m3u8"
    original = _kodi_playlist(_line(music, first), _line(music, second)).encode()
    current.write_bytes(original)
    original_time = current.stat().st_mtime_ns

    def rename(path: Path, template: str) -> Path:
        service.update_settings({"path_update_mode": "standardized", "naming_template": template})
        plan = service.preview_filename_rename([path])
        assert len(plan["playlist_edits"]) == 1
        result = service.execute_filename_rename([path], confirmation_id=plan["confirmation_id"])
        return Path(result["changes"][0]["target"])

    temporary = rename(first, "{title} temporary.mp3")
    assert rename(second, "{title}.mp3") == first
    assert rename(temporary, "{title}.mp3") == second
    assert (
        current.read_bytes() == _kodi_playlist(_line(music, second), _line(music, first)).encode()
    )
    # Simulate reconnecting stale lists both before and after the updated one in folder order.
    stale = [kodi_folder / name for name in ("Early.m3u8", "Late.m3u8")]
    for playlist in stale:
        playlist.write_bytes(original)
        os.utime(playlist, ns=(original_time, original_time))

    def check() -> None:
        result = service.preview_kodi_playlist_files("Living room")
        assert not result["playlists"] and result["confirmation_id"] is None
        assert result["nothing_to_change"] == 1
        assert [issue["path"] for issue in result["playlist_problems"]] == [
            str(path) for path in stale for _ in range(2)
        ]

    check()
    # A later manual reorder can have the old bytes again. The list now names today's songs.
    current.write_bytes(original)
    check()
    assert current.read_bytes() == original


def test_a_removed_copy_s_kodi_places_go_to_the_kept_copy_and_restore_gives_them_back(
    duplicates: tuple[AutomationService, Path], kodi_folder: Path
) -> None:
    service, music = duplicates
    kept = _mp3(music / "Main Library" / "Cosmic Thing" / "Roam.mp3", title="Roam")
    removed = music / "Device Copies" / "Roam.mp3"
    removed.parent.mkdir()
    shutil.copy2(kept, removed)
    service.scan(roots=[music])
    evening = kodi_folder / "Evening.m3u"
    evening_bytes = _kodi_playlist(_line(music, removed), _line(music, kept)).encode()
    evening.write_bytes(evening_bytes)
    paths = [kept, removed]
    plan = service.preview_duplicate_copies_removal(paths=paths)
    (edit,) = plan["playlist_edits"]
    assert edit["kodi"]["device"] == "Living room"
    assert edit["entries"] == [
        {"line": 3, "before": _line(music, removed), "after": _line(music, kept)}
    ]
    result = service.execute_duplicate_copies_removal(
        paths=paths, confirmation_id=plan["confirmation_id"]
    )
    assert result["files_removed"] == 1 and not removed.exists()
    assert evening.read_bytes() == evening_bytes.replace(
        _line(music, removed).encode(), _line(music, kept).encode()
    )
    restore = service.restore_duplicate_copies(result["run_id"])
    assert restore["restored_count"] == 1
    assert removed.is_file() and evening.read_bytes() == evening_bytes


def test_a_format_conversion_points_kodi_s_entries_at_the_new_file(
    seed: UatSeedResult, kodi_folder: Path
) -> None:
    from tests.unit.application.lossless_conversion_support import write_wav

    from beatneat.audio.lossless_codec import FfmpegCodec

    if not FfmpegCodec().availability().available:
        pytest.skip("FFmpeg and FFprobe are required for synthetic conversion.")
    music = seed.media_directory
    source = music / "First.wav"
    write_wav(source)
    evening = kodi_folder / "Evening.m3u"
    evening_bytes = _kodi_playlist(_line(music, source)).encode()
    evening.write_bytes(evening_bytes)
    with closing(AutomationService.open(seed.app_paths)) as service:
        _use_kodi(service, music, kodi_folder)
        preview = service.invoke(
            "library.convert_formats.preview",
            {"request": {"scope": {"paths": [str(source)]}, "location": "replace"}},
        )
        (edit,) = preview["playlist_edits"]
        assert edit["entries"][0]["after"] == f"{SERVER_ROOT}/First.flac"
        assert preview["playlist_notes"] == []
        run = service.invoke(
            "library.convert_formats.execute", {"confirmation_id": preview["confirmation_id"]}
        )
        if run["status"] != "completed":
            run = service.get_operation_run(run["run_id"], wait_seconds=30)
        (item,) = run["result"]["items"]
        assert item["state"] == "COMMITTED"
        assert evening.read_bytes() == evening_bytes.replace(b"First.wav", b"First.flac")
        undo = service.invoke("library.convert_formats.undo", {"operation_id": item["id"]})
        assert undo["state"] == "UNDONE", undo
        assert evening.read_bytes() == evening_bytes


def test_a_confirmation_shows_the_notes_without_asking_for_a_choice() -> None:
    from beatneat.ui.playlist_file_confirmation import (
        playlist_exception_dialog_fields,
        playlist_removal_dialog_fields,
    )

    notes = [{"path": None, "reason": BLANK}]
    fields = playlist_exception_dialog_fields((), ("1 left out: a reason.",), notes)
    assert fields["problems"] == ("1 left out: a reason.", BLANK)
    assert fields["required_acknowledgement"] == "" and fields["extra_details"] == ""
    blocked = [{"path": r"C:\Lists\Old.m3u", "reason": "The playlist needs a supported text."}]
    fields = playlist_exception_dialog_fields(blocked, (), notes)
    assert fields["problems"][0] == BLANK and fields["required_acknowledgement"]
    removal = playlist_removal_dialog_fields({"playlist_problems": [], "playlist_notes": notes})
    assert removal["problems"] == (BLANK,) and removal["required_acknowledgement"] == ""


def test_a_content_rename_carries_kodi_s_playlist_and_shows_its_notes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kodi_folder: Path
) -> None:
    """0.8.62's content rename (a WebM renamed to .mka) follows playlists too."""

    from tests.unit.automation.test_v0862_mka_rename import (
        EXECUTE,
        PREVIEW,
        UNDO,
        _service,
        _tags,
    )

    from beatneat.audio.synthetic_media import write_matroska

    music = tmp_path / "Music"
    song = write_matroska(
        music / "Tide Pool" / "Low Tide" / "01 Low Tide.webm", doc_type="webm", tags=_tags("x")
    )
    evening = kodi_folder / "Evening.m3u8"
    evening_bytes = _kodi_playlist(_line(music, song)).encode()
    evening.write_bytes(evening_bytes)
    service, _playlists, _synced, _servers = _service(
        tmp_path, monkeypatch, matroska_rename_to_mka=True
    )
    try:
        _use_kodi(service, music, None)
        blank = service.invoke(PREVIEW, {"paths": [str(song)]})
        assert blank["playlist_edits"] == [] and blank["playlist_notes"] == [
            {"path": None, "reason": BLANK}
        ]
        _use_kodi(service, music, kodi_folder)
        preview = service.invoke(PREVIEW, {"paths": [str(song)]})
        (edit,) = preview["playlist_edits"]
        assert "kodi" in edit and preview["playlist_notes"] == []
        result = service.invoke(
            EXECUTE, {"paths": [str(song)], "confirmation_id": preview["confirmation_id"]}
        )
        renamed = evening.read_bytes()
        service.invoke(UNDO, {"operation_id": result["operation_id"]})
        restored = evening.read_bytes()
    finally:
        service.close()
    assert renamed == evening_bytes.replace(b"01 Low Tide.webm", b"01 Low Tide.mka")
    assert restored == evening_bytes


def test_a_removal_and_its_restore_queue_kodi_s_carry_and_give_back_from_the_journals(
    duplicates: tuple[AutomationService, Path], kodi_folder: Path
) -> None:
    """0.8.64 (Kodi phase 2): the duplicate removal's and restore's own journals name the kept
    copy and the removal undone, and Kodi's waiting changes hold them, without a word to Kodi."""

    service, music = duplicates
    service.update_settings(
        {
            "media_server_kodi": [
                {
                    "enabled": True,
                    "name": "Living room",
                    "url": "http://127.0.0.1:9",
                    "username": "kodi",
                    "mappings": [{"local_root": str(music), "server_root": SERVER_ROOT}],
                }
            ]
        }
    )
    kept = _mp3(music / "Main Library" / "Cosmic Thing" / "Roam.mp3", title="Roam")
    removed = music / "Device Copies" / "Roam.mp3"
    removed.parent.mkdir()
    shutil.copy2(kept, removed)
    service.scan(roots=[music])
    paths = [kept, removed]
    plan = service.preview_duplicate_copies_removal(paths=paths)
    result = service.execute_duplicate_copies_removal(
        paths=paths, confirmation_id=plan["confirmation_id"]
    )
    assert result["files_removed"] == 1
    kodi = service.media_server_operations.kodi
    assert kodi is not None
    view = kodi.follow_up.devices()[0]

    def changes() -> list[dict[str, Any]]:
        return [
            dict(change)
            for entry in kodi.follow_up.journal.open_entries(view.scope)
            for change in entry.started.get("changes") or ()
        ]

    [copy] = [change for change in changes() if change["kind"] == "removed_copy"]
    assert (copy["path"], copy["kept_path"], copy["carry"]) == (str(removed), str(kept), True)
    service.restore_duplicate_copies(result["run_id"])
    [back] = [change for change in changes() if change["kind"] == "restored_copy"]
    assert (back["path"], back["removal_id"]) == (str(removed), copy["operation_id"])
