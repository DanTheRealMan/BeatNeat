"""0.9.9: Release IDs decides from the album in the file, never from the last scan.

A file BeatNeat wrote and another program retagged since still had its old album in the Library
until the next scan. The check called it repairable, the preview took it, and the repair put the
old release's IDs on the file of the new album.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest
from mutagen.id3 import ID3, TALB, TPE2
from mutagen.mp4 import MP4
from tests.unit.automation.test_v0750_release_identity import (
    COMPILATION,
    RELEASE,
    _ids,
    _picard_seed,
    _written_library,
)

from beatneat.application import release_id_audit
from beatneat.audio import synthetic_media
from beatneat.audio.media import inspect_media
from beatneat.audio.release_identity import read_album_tags, read_musicbrainz_identifiers
from beatneat.automation.service import AutomationService

__all__ = ["_picard_seed"]  # the autouse fixture that tags every seeded release file like Picard

type Retag = Callable[[Path], None]


def _retagged(path: Path, *, keep_times: bool = False, **frames: str) -> None:
    """Another program's change: the album or the album artist, and nothing else."""

    before = path.stat()
    tags = ID3(path)
    for name, frame in (("TALB", TALB), ("TPE2", TPE2)):
        if name in frames:
            tags.setall(name, [cast(Any, frame)(encoding=3, text=[frames[name]])])
    tags.save(path, v2_version=3)
    if keep_times:
        # Some programs keep a file's times, and the tag's padding keeps its size.
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        assert path.stat().st_size == before.st_size


_OTHER_ALBUM: dict[str, Retag] = {
    "another album": lambda path: _retagged(path, TALB="Night Ferry"),
    "another album, the same size and time": lambda path: _retagged(
        path, keep_times=True, TALB="Night Ferry"
    ),
    "the album of another artist": lambda path: _retagged(path, TPE2="Delta Fenwick"),
    "no album": lambda path: _retagged(path, TALB=""),
}


def _status(service: AutomationService, path: Path) -> str:
    (item,) = service.audit_release_ids(
        paths=[path], statuses=list(release_id_audit.AUDIT_STATUSES)
    )["items"]
    return str(item["status"])


@pytest.mark.parametrize("retag", _OTHER_ALBUM.values(), ids=_OTHER_ALBUM)
@pytest.mark.parametrize("kind", ["set", "remove"])
def test_a_file_retagged_since_the_scan_is_never_repaired(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, retag: Retag, kind: str
) -> None:
    service, _seeded, files = _written_library(tmp_path, monkeypatch, "retagged")
    path = files[kind]
    try:
        offered = service.preview_release_id_repair(paths=[path])
        assert offered["file_count"] == 1
        retag(path)
        retagged = path.read_bytes()
        audit = service.audit_release_ids(paths=[path], statuses=["changed_since_scan"])
        (item,) = audit["items"]
        assert item["repairable"] is False and item["planned"] is None
        assert item["album"] == (inspect_media(path).metadata.album)
        assert audit["summary"]["repairable"] == 0
        # Neither a new preview nor the one confirmed before writes it.
        preview = service.preview_release_id_repair(paths=[path], include_unverified=True)
        assert preview["confirmation_id"] is None
        assert preview["refused_by_reason"] == {"changed_since_scan": 1}
        with pytest.raises(ValueError, match="no file was written"):
            service.execute_release_id_repair(
                confirmation_id=offered["confirmation_id"], paths=[path]
            )
        assert path.read_bytes() == retagged
        assert _ids(path).album_id == (COMPILATION,)
    finally:
        service.close()


@pytest.mark.parametrize("name", ["another album", "the album of another artist", "no album"])
def test_after_a_scan_the_other_album_is_the_persons_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    service, _seeded, files = _written_library(tmp_path, monkeypatch, "rescanned")
    try:
        _OTHER_ALBUM[name](files["set"])
        service.scan(selected_files=[files["set"]])
        assert _status(service, files["set"]) == "changed_since_write"
        preview = service.preview_release_id_repair(paths=[files["set"]])
        assert preview["confirmation_id"] is None
    finally:
        service.close()


def test_another_spelling_of_the_same_album_is_still_repaired(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _seeded, files = _written_library(tmp_path, monkeypatch, "spelling")
    path = files["set"]
    try:
        album = str(inspect_media(path).metadata.album)
        _retagged(path, TALB=album.upper())
        preview = service.preview_release_id_repair(paths=[path])
        result = service.execute_release_id_repair(
            confirmation_id=preview["confirmation_id"], paths=[path]
        )
        assert result["status"] == "completed"
        assert _ids(path).album_id == (RELEASE,)
        assert inspect_media(path).metadata.album == album.upper()  # not put back
    finally:
        service.close()


@pytest.mark.parametrize("retag", _OTHER_ALBUM.values(), ids=_OTHER_ALBUM)
def test_a_file_retagged_between_the_plan_and_the_write_is_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, retag: Retag
) -> None:
    """The last look is right before the write: the size and the time alone don't tell."""

    service, _seeded, files = _written_library(tmp_path, monkeypatch, "last-look")
    changed, other = files["set"], files["remove"]
    try:
        paths = [changed, other]
        preview = service.preview_release_id_repair(paths=paths)
        assert preview["file_count"] == 2
        reserve = service._require_recovery_capacity

        def planned(*args: Any, **kwargs: Any) -> Any:
            retag(changed)
            return reserve(*args, **kwargs)

        monkeypatch.setattr(service, "_require_recovery_capacity", planned)
        result = service.execute_release_id_repair(
            confirmation_id=preview["confirmation_id"], paths=paths
        )
        (failed,) = result["failed_files"]
        assert Path(failed["path"]) == changed
        assert failed["reason"] == "changed_since_preview"
        assert [Path(item["target"]) for item in result["files"]] == [other]
        assert _ids(changed).album_id == (COMPILATION,)
        assert _ids(other).album_id == ()
    finally:
        service.close()


def test_files_that_share_a_release_are_grouped_by_the_album_they_carry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _seeded, files = _written_library(tmp_path, monkeypatch, "groups")
    try:
        _retagged(files["set"], TALB="Night Ferry")
        (group,) = service.audit_release_ids()["conflict_groups"]
        assert {item["album"] for item in group["files"]} == {"Night Ferry", "Other Album"}
    finally:
        service.close()


def _tagged(path: Path) -> Path:
    """One song of each format, tagged as other programs tag it."""

    names = {"album": "Paper Moons", "album_artist": "Mara Quill"}
    comments = {"ALBUM": "Paper Moons", "ALBUMARTIST": "Mara Quill"}
    build: dict[str, Callable[[], Path]] = {
        ".mp3": lambda: synthetic_media.write_mp2(path, layer=3, tags=names),
        ".mp2": lambda: synthetic_media.write_mp2(path, tags=names),
        ".flac": lambda: synthetic_media.write_flac(path, comments=comments),
        ".ogg": lambda: synthetic_media.write_ogg_vorbis(path, comments=comments),
        ".opus": lambda: synthetic_media.write_ogg_opus(path, comments=comments),
        ".ape": lambda: synthetic_media.write_ape(
            path, tags={"Album": "Paper Moons", "Album Artist": "Mara Quill"}
        ),
        ".wma": lambda: synthetic_media.write_wma(
            path, tags={"WM/AlbumTitle": "Paper Moons", "WM/AlbumArtist": "Mara Quill"}
        ),
        ".m4a": lambda: synthetic_media.write_m4a(path, title="Lantern Song"),
        ".wav": lambda: synthetic_media.write_wav(
            path, info={"IPRD": "Paper Moons"}, tags={"album_artist": "Mara Quill"}
        ),
        ".dff": lambda: synthetic_media.write_dff(path, tags=names),
        ".mka": lambda: synthetic_media.write_matroska(
            path,
            tags=[
                synthetic_media.matroska_tag(
                    [("TITLE", "Paper Moons"), ("ARTIST", "Mara Quill")], level=50
                )
            ],
        ),
    }
    build[path.suffix]()
    if path.suffix == ".m4a":
        tags = MP4(path)
        tags["\N{COPYRIGHT SIGN}alb"], tags["aART"] = ["Paper Moons"], ["Mara Quill"]
        tags.save()
    return path


@pytest.mark.parametrize(
    "suffix",
    [".mp3", ".mp2", ".flac", ".ogg", ".opus", ".ape", ".wma", ".m4a", ".wav", ".dff", ".mka"],
)
def test_the_album_is_read_as_a_scan_reads_it(tmp_path: Path, suffix: str) -> None:
    path = _tagged(tmp_path / f"song{suffix}")
    scanned = inspect_media(path).metadata
    assert (scanned.album, scanned.album_artist) == ("Paper Moons", "Mara Quill")
    tags = read_album_tags(path)
    assert tags is not None
    assert (tags.album, tags.album_artist) == ("Paper Moons", "Mara Quill")
    assert tags.identifiers == read_musicbrainz_identifiers(path)


def test_an_album_only_in_the_info_list_or_in_no_tag_is_read_as_a_scan_reads_it(
    tmp_path: Path,
) -> None:
    info = synthetic_media.write_wav(tmp_path / "info.wav", info={"IPRD": "Paper Moons"})
    behind_id3 = synthetic_media.write_flac(tmp_path / "behind.flac")
    bare = behind_id3.read_bytes()
    tag = synthetic_media.id3_tag_bytes({"album": "Night Ferry"})
    behind_id3.write_bytes(tag + bare)
    empty = synthetic_media.write_flac(tmp_path / "empty.flac")
    for path in (info, behind_id3, empty):
        scanned = inspect_media(path)
        tags = read_album_tags(path)
        assert tags is not None and scanned.status != "error"
        assert (tags.album, tags.album_artist) == (
            scanned.metadata.album,
            scanned.metadata.album_artist,
        )
    assert read_album_tags(info).album == "Paper Moons"


def test_a_file_whose_tags_cannot_be_read_says_nothing_of_its_album(tmp_path: Path) -> None:
    assert read_album_tags(tmp_path / "away.mp3") is None
    broken = tmp_path / "broken.flac"
    broken.write_bytes(b"no audio at all")
    assert read_album_tags(broken) is None
