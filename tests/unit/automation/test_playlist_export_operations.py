"""0.9.11: playlists as files for other programs, and copies for Kodi and Navidrome. Made-up
songs, temporary folders and no server."""

from __future__ import annotations

import asyncio
import csv
import errno
import json
import os
import re
from collections.abc import Iterator
from configparser import RawConfigParser
from io import StringIO
from pathlib import Path
from time import perf_counter
from typing import Any
from xml.etree.ElementTree import fromstring

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application import playlist_copies, plex_nfo_transactions
from beatneat.application.kodi_playlists import KodiPlaylistForm
from beatneat.application.media_server_settings import NetworkPathMapping
from beatneat.application.playlist_export import ExportSong
from beatneat.application.playlist_index import forget_playlist_indexes
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.media_server_operations import MediaServerOperations
from beatneat.automation.playlist_export_operations import (
    PLAYLIST_EXPORT_CALLS,
    PLAYLIST_EXPORT_CATALOG,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.repositories import RootRepository
from beatneat.domain.scope import ScanRoot

pytestmark = pytest.mark.allow_loopback

EXPORT, ARRANGE = "library.playlists.export.", "library.playlists.arrange."
NAMES = ("Jazz/01 Tide.flac", "Jazz/02 Ebb.flac", "Rock/03 Naïve.mp3", "Jazz/01 Tide.flac")


@pytest.fixture
def service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[AutomationService]:
    forget_playlist_indexes()
    opened = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    asked: list[str] = []

    def scan(_self: Any, receipts: tuple[str, ...], **_more: Any) -> dict[str, Any]:
        asked.extend(receipts)
        return {}

    monkeypatch.setattr(MediaServerOperations, "refresh_receipts", scan)
    opened.scans = asked  # type: ignore[attr-defined]
    try:
        opened.update_settings({"backup_directory": str(tmp_path / "Recovery")})
        with opened.session_factory.begin() as session:
            RootRepository(session).upsert_root(ScanRoot(tmp_path / "Music"), available=True)
        yield opened
    finally:
        opened.close()


@pytest.fixture
def music(tmp_path: Path) -> Path:
    root = tmp_path / "Music"
    for name in set(NAMES):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(b"song")
    lines = "".join(f"#EXTINF:9,Song {n}\r\n{name}\r\n" for n, name in enumerate(NAMES, 1))
    (root / "Drive.m3u8").write_bytes(("#EXTM3U\r\n" + lines).encode())
    (tmp_path / "Out").mkdir()
    return root


def _ask(music: Path, **more: Any) -> dict[str, Any]:
    return {"playlist": f"file:{music / 'Drive.m3u8'}", **more}


def _preview(service: AutomationService, asked: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = service.invoke(EXPORT + "preview", asked)
    return result


def _write(service: AutomationService, row: dict[str, Any], **more: Any) -> dict[str, Any]:
    asked = {"confirmation_id": row["confirmation_id"], **more}
    result: dict[str, Any] = service.invoke(EXPORT + "execute", asked)
    return result


def _songs_in(path: Path) -> list[str]:
    """The songs as another program finds them in the file."""

    data = path.read_bytes()
    if path.suffix == ".xspf":
        from urllib.parse import unquote, urlparse
        from urllib.request import url2pathname

        found = fromstring(data).iter("{http://xspf.org/ns/0/}location")
        paths = [url2pathname(unquote(urlparse(item.text or "").path)) for item in found]
        return [str(Path(path)) for path in paths]
    text = data.decode("cp1252" if path.suffix == ".m3u" else "utf-8-sig")
    if path.suffix == ".csv":
        return [row["path"] for row in csv.DictReader(StringIO(text, newline=""))]
    if path.suffix == ".pls":
        parser = RawConfigParser()
        parser.read_string(text)
        section = parser["playlist"]
        return [section[f"File{n}"] for n in range(1, section.getint("NumberOfEntries") + 1)]
    return [line for line in text.splitlines() if line and not line.startswith("#")]


@pytest.mark.parametrize("kind", ["m3u8", "m3u", "pls", "xspf", "csv"])
def test_each_format_holds_the_asked_order(
    service: AutomationService, music: Path, tmp_path: Path, kind: str
) -> None:
    reading = service.invoke("library.playlists.read", _ask(music))
    ids = [entry["entry"] for entry in reading["entries"]]
    target = tmp_path / "Out" / f"Car.{kind}"
    order = [ids[2], ids[0], ids[3]]  # another order, without the second song
    asked = _ask(music, format=kind, path=str(target), digest=reading["digest"], order=order)
    row = _preview(service, asked)
    assert (row["status"], row["written"], row["left_out"]) == ("ready", 3, [])
    assert row["path"] == str(target) and row["replaces"] is None and not target.exists()
    assert "does not follow later changes" in row["message"]
    done = _write(service, row)
    assert done["status"] == "applied" and "compared every song" in done["message"]
    assert done["change_id"] is None and list(target.parent.iterdir()) == [target]
    assert _songs_in(target) == [str(music / NAMES[place]) for place in (2, 0, 3)]
    with pytest.raises(ValueError, match=r"[Pp]review"):
        _write(service, row)  # a confirmation works once


def test_excerpt_identity_and_copy_warnings_follow_the_requested_order(
    service: AutomationService, music: Path, tmp_path: Path
) -> None:
    intro = "#EXTINF:60,Intro\n#EXTVLCOPT:start-time=0\n#EXTVLCOPT:stop-time=60\n"
    encore = "#EXTINF:60,Encore\n#EXTVLCOPT:start-time=60\n#EXTVLCOPT:stop-time=120\n"
    other = intro + "#EXTVLCOPT:audio-track=1\n"
    source = music / "Drive.m3u8"
    source.write_bytes(
        "".join(part + NAMES[0] + "\n" for part in (intro, encore, other, intro, "")).encode()
    )
    reading = service.invoke("library.playlists.read", _ask(music))
    entries = reading["entries"]
    assert [e["title"] for e in entries[:2]] == ["Intro", "Encore"]
    assert entries[1]["start_time"] == "60" and entries[1]["stop_time"] == "120"
    assert len({e["song"] for e in entries}) == 4
    assert entries[0]["song"] == entries[3]["song"]
    assert "audio-track" not in str(reading)
    order = [entries[i]["entry"] for i in (1, 4, 0)]
    ask = _ask(music, digest=reading["digest"], order=order)
    for kind in ("m3u8", "m3u", "pls", "xspf", "csv"):
        target = tmp_path / "Out" / f"Excerpts.{kind}"
        preview = _preview(service, {**ask, "format": kind, "path": str(target)})
        assert preview["status"] == "ready" and not target.exists()
        if kind in {"m3u", "m3u8"}:
            assert not preview["warnings"]
            assert _write(service, preview)["status"] == "applied"
            lines = target.read_text(encoding="cp1252" if kind == "m3u" else "utf-8")
            assert encore in lines and intro in lines and lines.index(encore) < lines.index(intro)
        else:
            assert [(w["place"], w["title"]) for w in preview["warnings"]] == [
                (1, "Encore"),
                (3, "Intro"),
            ]
            assert all("whole file" in w["message"] for w in preview["warnings"])
    extra = tmp_path / "Out" / "Other.m3u8"
    preview = _preview(service, _ask(music, path=str(extra)))
    assert [(w["place"], w["reason"]) for w in preview["warnings"]] == [(3, "options")]
    assert _write(service, preview)["status"] == "applied"
    assert "audio-track" not in extra.read_text(encoding="utf-8")
    folder = tmp_path / "Device"
    folder.mkdir()
    _kodi(service, music, folder)
    _navidrome(service, music)
    for program in ("kodi", "navidrome"):
        preview = _preview(service, {**ask, "program": program, "name": "Excerpts"})
        assert preview["status"] == "ready"
        assert [w["title"] for w in preview["warnings"]] == ["Encore", "Intro"]


def test_export_preview_names_long_paths_and_titles_that_change(
    service: AutomationService, music: Path, tmp_path: Path
) -> None:
    source = music / "Drive.m3u8"
    (music / "x.mp3").write_bytes(b"song")
    # A short enough relative name becomes too long when exported as a full path.
    source.write_bytes(
        ("#EXTINF:1,Big\n" + "a/" * 2044 + "big.mp3\n#EXTINF:2,花\nx.mp3\n").encode()
    )
    row = _preview(service, _ask(music, format="m3u", path=str(tmp_path / "Out" / "Old.m3u")))
    assert row["status"] == "ready"
    assert [(w["title"], w["reason"]) for w in row["left_out"]] == [("Big", "too_long")]
    assert [w["title"] for w in row["warnings"]] == ["花"]


@pytest.mark.parametrize("kind", ["m3u8", "m3u", "pls", "xspf", "csv"])
def test_export_replacement_can_undo_only_its_own_file(
    service: AutomationService, music: Path, tmp_path: Path, kind: str
) -> None:
    target = tmp_path / "Out" / f"Existing.{kind}"
    old = b"earlier contents\r\n"
    target.write_bytes(old)
    row = _preview(service, _ask(music, format=kind, path=str(target)))
    assert row["status"] == "ready", row
    done = _write(service, row, replace=True)
    assert done["status"] == "applied" and done["choices"] == ["undo"], done
    [history] = service.invoke(ARRANGE + "changes", {})["changes"]
    assert history["name"] == target.name and history["copy_name"] is None
    assert history["playlist"] == f"file:{target}"
    change = {"change_id": done["change_id"]}
    assert service.invoke(ARRANGE + "undo", change)["status"] == "undone"
    assert target.read_bytes() == old

    again = _preview(service, _ask(music, format=kind, path=str(target)))
    written = _write(service, again, replace=True)
    assert written["status"] == "applied"
    target.write_bytes(b"outside edit")
    refused = service.invoke(ARRANGE + "undo", {"change_id": written["change_id"]})
    assert refused["status"] == "refused"
    assert target.read_bytes() == b"outside edit"


def test_a_file_that_is_there_goes_only_after_the_question(
    service: AutomationService, music: Path, tmp_path: Path
) -> None:
    target = tmp_path / "Out" / "Car.m3u8"
    target.write_bytes(b"mine.mp3\n")
    asked = _ask(music, path=str(target))
    row = _preview(service, asked)
    assert row["status"] == "ready" and row["replaces"]["size_bytes"] == 9
    assert "replaces the file that is there now" in row["message"]
    with pytest.raises(ValueError, match="is there already"):
        _write(service, row)
    assert target.read_bytes() == b"mine.mp3\n"
    # The person agreed to lose that file, not the one another program saved meanwhile.
    target.write_bytes(b"newer.mp3\n")
    late = _write(service, row, replace=True)
    assert late["status"] == "refused" and target.read_bytes() == b"newer.mp3\n"

    row = _preview(service, asked)
    assert _write(service, row, replace=True)["status"] == "applied"
    kept = list((tmp_path / "Recovery" / "playlist-files").rglob("original.m3u8"))
    assert [item.read_bytes() for item in kept] == [b"newer.mp3\n"]
    assert _songs_in(target) == [str(music / name) for name in NAMES]
    assert _preview(service, asked)["status"] == "unchanged"

    target.write_bytes(b"mine.mp3\n")
    service.update_settings({"backup_directory": None})
    assert _preview(service, asked)["blocked"]["code"] == "no_recovery_folder"
    # A new name needs no recovery folder, because nothing is replaced.
    free = _preview(service, _ask(music, path=str(target.with_name("New.m3u8"))))
    target.with_name("New.m3u8").write_bytes(b"first.mp3\n")
    assert _write(service, free)["status"] == "refused"
    assert target.with_name("New.m3u8").read_bytes() == b"first.mp3\n"


def test_a_name_taken_in_the_last_moment_is_kept(
    service: AutomationService, music: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "Out" / "Car.m3u8"
    row = _preview(service, _ask(music, path=str(target)))
    real = os.fsync

    def meanwhile(descriptor: int) -> None:
        real(descriptor)
        target.write_bytes(b"mine.mp3\n")

    monkeypatch.setattr(playlist_copies.os, "fsync", meanwhile)
    result = _write(service, row)
    assert result["status"] == "refused" and "now is a file" in result["message"]
    assert target.read_bytes() == b"mine.mp3\n" and list(target.parent.iterdir()) == [target]


@pytest.mark.parametrize("there", [False, True])
def test_a_full_disk_leaves_no_file_and_the_old_one(
    service: AutomationService,
    music: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    there: bool,
) -> None:
    target = tmp_path / "Out" / "Car.m3u8"
    if there:
        target.write_bytes(b"mine.mp3\n")
    row = _preview(service, _ask(music, path=str(target)))

    def full(_descriptor: int) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(playlist_copies.os, "fsync", full)
    result = _write(service, row, replace=there)
    said = result["message"]
    assert result["status"] == "refused" and "Nothing changed." in said, said
    assert re.match(
        r"(Drive [A-Z]:|The drive for the (backup|destination) folder) is full\. ", said
    )
    assert list(target.parent.iterdir()) == ([target] if there else [])
    # The copy for Undo already held something. It stays, and the message says where.
    left = re.search(r'unfinished file may be left at "(.+)"\.', said)
    assert (left is not None) == there, said
    assert left is None or Path(left[1]).read_bytes() == b"mine.mp3\n"
    assert not there or target.read_bytes() == b"mine.mp3\n"


@pytest.mark.parametrize("failure", [errno.ENOSPC, errno.EIO])
@pytest.mark.parametrize("short", [True, False])
def test_a_refused_export_clears_its_written_stage(
    service: AutomationService,
    music: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: int,
    short: bool,
) -> None:
    target = tmp_path / "Out" / "Mix.m3u8"
    target.write_bytes(b"old.mp3\n")
    row = _preview(service, _ask(music, path=str(target)))
    real = os.fsync

    def fail_stage(fd: int) -> None:
        if any(
            item != target and os.path.samestat(item.stat(), os.fstat(fd))
            for item in target.parent.iterdir()
        ):
            if short:
                os.ftruncate(fd, 5)
            raise OSError(failure, "write refused")
        real(fd)

    monkeypatch.setattr(playlist_copies.os, "fsync", fail_stage)
    result = _write(service, row, replace=True)
    assert result["status"] == "refused"
    assert target.read_bytes() == b"old.mp3\n"
    assert list(target.parent.iterdir()) == [target]


@pytest.mark.parametrize("left", ["ours", "replaced", "changed", "linked", "unfinished"])
def test_the_next_export_retries_only_its_folders_proven_stages(
    service: AutomationService,
    music: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    left: str,
) -> None:
    from beatneat.application import playlist_recipe_files

    folder = tmp_path / "Out"
    target = folder / "Mix.m3u8"
    target.write_bytes(b"old.mp3\n")
    row = _preview(service, _ask(music, path=str(target)))

    def refuse(*_args: Any) -> None:
        raise OSError(errno.ENOSPC, "full")

    with monkeypatch.context() as patch:
        if left == "unfinished":
            real = os.fsync

            def full(fd: int) -> None:
                if any(item != target for item in folder.iterdir()):
                    raise OSError(errno.ENOSPC, "full")
                real(fd)

            patch.setattr(playlist_copies.os, "fsync", full)
        else:
            patch.setattr(plex_nfo_transactions, "_retire", refuse)
        patch.setattr(playlist_recipe_files, "_discard_abandoned_stage", lambda *_: None)
        result = _write(service, row, replace=True)
    assert result["status"] == "refused"
    (stage,) = [item for item in folder.iterdir() if item != target]
    stranger = folder / (stage.name + ".other")
    stranger.write_bytes(stage.read_bytes())
    if left == "replaced":
        replacement = folder / "other"
        replacement.write_bytes(stage.read_bytes())
        stamp = stage.stat().st_mtime_ns
        os.utime(replacement, ns=(stamp, stamp))
        replacement.replace(stage)
    elif left == "changed":
        stamp = stage.stat().st_mtime_ns
        stage.write_bytes(b"x" * stage.stat().st_size)
        os.utime(stage, ns=(stamp, stamp))
    elif left == "linked":
        (folder / "another").hardlink_to(stage)
    before = stage.read_bytes()
    for destination in (tmp_path / "Other.m3u8", folder / "New.m3u8"):
        next_row = _preview(service, _ask(music, path=str(destination)))
        assert stage.exists()
        assert _write(service, next_row)["status"] == "applied"
        if destination.parent == folder and left in {"ours", "unfinished"}:
            assert not stage.exists()
        else:
            assert stage.read_bytes() == before
    assert stranger.exists() and target.read_bytes() == b"old.mp3\n"


def test_what_reads_back_differently_is_said(
    service: AutomationService, music: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "Out" / "Car.m3u8"
    row = _preview(service, _ask(music, path=str(target)))
    real = playlist_copies.PlaylistCopies._save

    def cut(self: Any, made: Any) -> None:
        real(self, made)
        target.write_bytes(target.read_bytes()[:40])

    monkeypatch.setattr(playlist_copies.PlaylistCopies, "_save", cut)
    result = _write(service, row)
    assert result["status"] == "interrupted" and "something else" in result["message"]


def test_a_changed_playlist_and_wrong_places_are_refused(
    service: AutomationService, music: Path, tmp_path: Path
) -> None:
    source, target = music / "Drive.m3u8", tmp_path / "Out" / "Car.m3u8"
    row = _preview(service, _ask(music, path=str(target)))
    source.write_bytes(source.read_bytes() + b"Jazz/02 Ebb.flac\r\n")
    late = _write(service, row)
    assert late["status"] == "refused" and "changed after" in late["message"]
    assert not target.exists()

    before = source.read_bytes()
    assert _preview(service, _ask(music, path=str(source)))["blocked"]["code"] == "same_file"
    stale = _preview(service, _ask(music, path=str(target), digest="0" * 64))
    assert stale["blocked"]["code"] == "changed"
    for wrong in (
        {"path": str(target), "format": "csv"},  # the ending of another kind
        {"path": "Car.m3u8"},
        {},
        {"path": str(target), "order": ["3"]},  # without the digest it belongs to
        {"program": "kodi", "path": str(target)},
        {"program": "navidrome", "format": "csv"},
        {"program": "winamp"},
        {"path": str(target), "device": "Den"},
    ):
        with pytest.raises(ValueError):
            _preview(service, _ask(music, **wrong))
    missing = _preview(service, _ask(music, path=str(tmp_path / "No" / "Car.m3u8")))
    assert "is not there" in missing["blocked"]["reason"]
    assert source.read_bytes() == before


def test_songs_a_file_cannot_name_are_named_in_the_preview(
    service: AutomationService, music: Path, tmp_path: Path
) -> None:
    (music / "Rock" / "04 夜.mp3").write_bytes(b"song")
    with (music / "Drive.m3u8").open("ab") as stream:
        stream.write("https://radio.example/live\r\nRock/04 夜.mp3\r\n".encode())
    asked = _ask(music, format="m3u", path=str(tmp_path / "Out" / "Car.m3u"))
    row = _preview(service, asked)
    assert [(song["place"], song["reason"]) for song in row["left_out"]] == [
        (5, "no_file"),
        (6, "encoding"),
    ]
    assert "leaves out 2 songs" in row["message"] and "M3U8" in row["left_out"][1]["message"]
    done = _write(service, row)
    assert done["status"] == "applied" and done["left_out"] == row["left_out"]
    (music / "Drive.m3u8").write_bytes(b"https://radio.example/live\r\n")
    empty = _preview(service, asked)
    assert empty["blocked"]["code"] == "nothing_to_write" and len(empty["left_out"]) == 1


def test_the_preview_says_what_a_file_can_not_hold(
    service: AutomationService, music: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("夜.mp3", "a.mp3"):
        (music / name).write_bytes(b"song")
    (music / "Drive.m3u8").write_bytes("a.mp3\r\n夜.mp3\r\n".encode())
    titles = {"a.mp3": "Night 夜"}

    def titled(path: str, _title: str | None, *more: Any) -> ExportSong:
        return ExportSong(path, titles.get(Path(path).name, "Two"), *more)

    monkeypatch.setattr(playlist_copies, "ExportSong", titled)
    out = tmp_path / "Out"
    row = _preview(service, _ask(music, format="m3u", path=str(out / "Car.m3u")))
    assert [(song["place"], song["reason"]) for song in row["left_out"]] == [(2, "encoding")]
    assert (row["status"], row["written"], row["titles_changed"]) == ("ready", 1, 1)
    assert "M3U can't write every letter of 1 title. M3U8 keeps them." in row["message"]
    assert _write(service, row)["status"] == "applied"
    assert _songs_in(out / "Car.m3u") == [str(music / "a.mp3")]
    whole = _preview(service, _ask(music, path=str(out / "Car.m3u8")))
    assert (whole["written"], whole["titles_changed"]) == (2, 0)
    assert "title" not in whole["message"]

    # More than programs read in one cell of a table.
    titles["a.mp3"] = "x" * csv.field_size_limit() + "y"
    table = _preview(service, _ask(music, format="csv", path=str(out / "Car.csv")))
    assert table["status"] == "blocked" and table["confirmation_id"] is None
    assert table["blocked"]["reason"].startswith("The title of song 1 is too long for a table.")


def _kodi(service: AutomationService, music: Path, folder: Path, **more: Any) -> None:
    device = {
        "enabled": True,
        "name": "Den",
        "url": "http://127.0.0.1:9",
        "mappings": [{"local_root": str(music / "Jazz"), "server_root": "smb://nas/jazz"}],
        "playlist_folder": str(folder),
        **more,
    }
    service.update_settings({"media_server_kodi": [device]})


def test_copy_names_missing_songs_and_uses_the_chosen_title(
    service: AutomationService, music: Path, tmp_path: Path
) -> None:
    folder = tmp_path / "Kodi"
    folder.mkdir()
    _kodi(service, music, folder)
    (music / "Drive.m3u8").write_bytes(b"Jazz/02 Ebb.flac\nJazz/Gone.mp3\n")
    file_request = _ask(music, path=str(tmp_path / "Out" / "Weekend.m3u8"))
    ordinary = _preview(service, file_request)
    assert ordinary["written"] == 1 and ordinary["missing"][0]["title"] == "Gone"
    keep = _preview(service, {**file_request, "keep_missing": True})
    assert keep["written"] == 2 and keep["missing"] == ordinary["missing"]
    asked = _ask(music, program="kodi", name="Weekend")
    row = _preview(service, asked)
    assert row["missing"][0]["title"] == "Gone"
    assert row["written"] == 1
    kept = _preview(service, {**asked, "keep_missing": True})
    assert kept["written"] == 2 and kept["missing"] == row["missing"]
    assert _write(service, kept)["status"] == "applied"
    assert b"#PLAYLIST:Weekend" in (folder / "Weekend.m3u8").read_bytes()


def test_a_copy_for_kodi_uses_its_paths_and_has_an_undo(
    service: AutomationService, music: Path, tmp_path: Path
) -> None:
    folder = tmp_path / "Kodi" / "playlists" / "music"
    folder.mkdir(parents=True)
    _kodi(service, music, folder)
    [target] = service.invoke(EXPORT + "targets", {})["targets"]
    assert (target["program"], target["device"], target["blocked"]) == ("kodi", "Den", None)

    row = _preview(service, _ask(music, program="kodi"))
    assert row["status"] == "ready" and row["path"] == str(folder / "Drive.m3u8")
    assert [(song["place"], song["reason"]) for song in row["left_out"]] == [(3, "outside")]
    assert "for Den" in row["message"] and "leaves out 1 song." in row["message"]
    done = _write(service, row)
    assert done["status"] == "applied" and done["choices"] == ["undo"]
    lines = _songs_in(folder / "Drive.m3u8")
    assert lines == [
        f"smb://nas/{NAMES[place].lower()[:5]}{NAMES[place][5:]}" for place in (0, 1, 3)
    ]
    mapping = NetworkPathMapping(local_root=str(music / "Jazz"), server_root="smb://nas/jazz")
    form = KodiPlaylistForm("Den", (mapping,))
    assert [form.local_path(line) for line in lines] == [music / NAMES[n] for n in (0, 1, 3)]
    [change] = service.invoke(ARRANGE + "changes", {})["changes"]
    assert change["change_id"] == done["change_id"] and "It is for Den" in change["message"]
    # The playlist itself is free: a copy is another file.
    assert service.invoke("library.playlists.read", _ask(music))["blocked"] is None
    assert _preview(service, _ask(music, program="kodi"))["status"] == "unchanged"

    # The same playlist's copy is written again. No other file is ever replaced.
    source = music / "Drive.m3u8"
    source.write_bytes(b"Jazz/02 Ebb.flac\r\n")
    again = _preview(service, _ask(music, program="kodi"))
    assert "replaces the copy that BeatNeat wrote" in again["message"]
    second = _write(service, again, replace=True)
    assert second["status"] == "applied" and len(_songs_in(folder / "Drive.m3u8")) == 1
    undone = service.invoke(ARRANGE + "undo", {"change_id": second["change_id"]})
    assert undone["status"] == "undone" and len(_songs_in(folder / "Drive.m3u8")) == 3
    (folder / "Theirs.m3u8").write_bytes(b"special://x.mp3\n")
    for name, words in (("Theirs", "did not write"), ("a/b", "name")):
        refused = _preview(service, _ask(music, program="kodi", name=name))
        assert refused["status"] == "blocked" and words in refused["blocked"]["reason"]
    (folder / "Drive.m3u8").write_bytes(b"special://edited.mp3\n")
    assert _preview(service, _ask(music, program="kodi"))["status"] == "blocked"
    assert (folder / "Theirs.m3u8").read_bytes() == b"special://x.mp3\n"


def test_a_kodi_that_is_not_ready_says_what_is_missing(
    service: AutomationService, music: Path, tmp_path: Path
) -> None:
    asked = _ask(music, program="kodi")
    assert _preview(service, asked)["blocked"]["code"] == "not_set_up"
    _kodi(service, music, tmp_path / "Out", playlist_folder="")
    assert _preview(service, asked)["blocked"]["code"] == "no_playlist_folder"
    _kodi(service, music, tmp_path / "Out", enabled=False)
    row = service.invoke(EXPORT + "targets", {})["targets"][0]
    assert row["blocked"]["code"] == "not_set_up" and "Settings" in row["blocked"]["help"]
    assert _preview(service, _ask(music, program="navidrome"))["blocked"]["code"] == "not_set_up"


def _navidrome(service: AutomationService, *roots: Path) -> None:
    mappings = [{"local_root": str(root), "library_id": n} for n, root in enumerate(roots, 1)]
    connection = {"enabled": True, "url": "http://127.0.0.1:9", "username": "me"}
    service.update_settings({"media_server_navidrome": {**connection, "mappings": mappings}})


def test_a_copy_for_navidrome_stands_in_the_music_folder_and_asks_for_a_scan(
    service: AutomationService, music: Path
) -> None:
    _navidrome(service, music)
    row = _preview(service, _ask(music, program="navidrome", name="Road"))
    assert row["path"] == str(music / "Road.m3u8") and "next scan" in row["message"]
    done = _write(service, row)
    assert done["status"] == "applied" and _songs_in(music / "Road.m3u8") == list(NAMES)
    assert service.scans == [done["change_id"]]  # type: ignore[attr-defined]
    # The playlist's own name is taken by the playlist itself.
    taken = _preview(service, _ask(music, program="navidrome"))
    assert taken["status"] == "blocked"
    undone = service.invoke(ARRANGE + "undo", {"change_id": done["change_id"]})
    assert undone["status"] == "undone" and not (music / "Road.m3u8").exists()


def test_navidrome_libraries_hold_only_their_own_songs(
    service: AutomationService, music: Path
) -> None:
    _navidrome(service, music / "Rock", music / "Jazz")
    row = _preview(service, _ask(music, program="navidrome"))
    assert row["path"] == str(music / "Jazz" / "Drive.m3u8") and row["written"] == 3
    assert [song["reason"] for song in row["left_out"]] == ["outside"]
    rock = _preview(service, _ask(music, program="navidrome", folder=str(music / "Rock")))
    assert rock["path"] == str(music / "Rock" / "Drive.m3u8") and rock["written"] == 1
    with pytest.raises(ValueError, match="music folders"):
        _preview(service, _ask(music, program="navidrome", folder=str(music)))


def test_ten_thousand_songs_take_seconds(
    service: AutomationService, music: Path, tmp_path: Path
) -> None:
    (tmp_path / "Kodi").mkdir()
    _kodi(service, music, tmp_path / "Kodi")
    lines = [f"Jazz/{n % 700}/{n:05}.flac" for n in range(10_000)]
    (music / "Drive.m3u8").write_bytes("\n".join(lines).encode())
    for more in (
        {"program": "kodi", "keep_missing": True},
        {"format": "xspf", "path": str(tmp_path / "Out" / "a.xspf"), "keep_missing": True},
    ):
        begun = perf_counter()
        done = _write(service, _preview(service, _ask(music, **more)))
        assert (done["status"], done["written"]) == ("applied", 10_000)
        print(f"10,000 songs, {more.get('program', 'file')}: {perf_counter() - begun:.1f} s")
        assert perf_counter() - begun < 60


def test_a_copy_that_stopped_is_settled_at_the_next_start(
    service: AutomationService, music: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Crash(BaseException):
        pass

    def crash(*_args: Any) -> None:
        raise Crash

    _navidrome(service, music)
    asked = _ask(music, program="navidrome", name="Road")
    row = _preview(service, asked)
    with monkeypatch.context() as patch, pytest.raises(Crash):
        patch.setattr(plex_nfo_transactions, "_publish_without_replace", crash)
        _write(service, row)
    assert _preview(service, asked)["blocked"]["code"] == "open_change"
    export = _preview(service, _ask(music, path=str(music / "Road.m3u8")))
    assert export["blocked"]["code"] == "open_change"
    recover_media_transactions(service.session_factory)
    assert sorted(item.name for item in music.iterdir()) == ["Drive.m3u8", "Jazz", "Rock"]
    assert _write(service, _preview(service, asked))["status"] == "applied"


def test_http_mcp_and_the_generic_call_agree(
    service: AutomationService, music: Path, tmp_path: Path
) -> None:
    def tool(name: str, arguments: dict[str, Any]) -> Any:
        async def call() -> Any:
            async with Client(create_mcp_server(service)) as client:
                return await client.call_tool(name, arguments)

        result = asyncio.run(call())
        return json.loads("".join(getattr(item, "text", "") for item in result.content))

    headers = {"Authorization": "Bearer export-token"}
    web = TestClient(create_api_app(service, api_token="export-token"), headers=headers)
    base = "/v1/library/playlists/export/"
    targets = service.invoke(EXPORT + "targets", {})
    assert targets == web.get(base + "targets").json()
    assert targets == tool("library_playlists_export_targets", {})
    asked = _ask(music, format="xspf", path=str(tmp_path / "Out" / "Car.xspf"))
    answers = [
        _preview(service, asked),
        web.post(base + "preview", json=asked).json(),
        tool("library_playlists_export_preview", asked),
    ]
    confirmations = [answer.pop("confirmation_id") for answer in answers]
    assert answers[0] == answers[1] == answers[2]
    old = web.post(base + "execute", json={"confirmation_id": confirmations[0]})
    assert old.status_code == 400  # a newer preview took its place
    assert web.post(base + "preview", json={**asked, "to": "x"}).status_code == 422
    done = tool("library_playlists_export_execute", {"confirmation_id": confirmations[2]})
    assert done["status"] == "applied" and (tmp_path / "Out" / "Car.xspf").exists()
    assert {name for name, _words, _flags in PLAYLIST_EXPORT_CATALOG} == set(PLAYLIST_EXPORT_CALLS)
