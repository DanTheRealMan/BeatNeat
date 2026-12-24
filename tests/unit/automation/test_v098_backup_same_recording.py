"""0.9.8: Replace from backup takes audio only from a copy that is proven to be the recording.

An equal length used to be enough, so another song of the same length could replace a damaged one,
and a copy that ends sooner could replace a whole song.
"""

from __future__ import annotations

import shutil
import subprocess
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.unit.audio import duration_header_fixtures as fx
from tests.unit.automation.test_v08xd_audio_repairs import _service

from beatneat.audio.backup_audio import same_encoding
from beatneat.automation.audio_repair_operations import AudioRepairOperations

pytestmark = pytest.mark.skipif(not fx.has_lame(), reason="ffmpeg with libmp3lame is not installed")
NAME = "Marla Voss/01 Song.mp3"


def _sound(path: Path, source: str, *more: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    assert fx.FFMPEG is not None
    command = [fx.FFMPEG, "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", source, *more]
    subprocess.run([*command, "-ac", "1", "-b:a", "96k", str(path)], check=True)
    return path


def _noise(seconds: float, seed: int) -> str:
    return f"anoisesrc=d={seconds}:c=pink:r=44100:a=0.3:seed={seed}"


def _damage(path: Path) -> None:
    data = bytearray(path.read_bytes())
    for part in (3, 5):
        at = len(data) * part // 8
        data[at : at + 900] = b"\x00" * 900
    path.write_bytes(bytes(data))
    if fx.decode(path)[1] == 0:
        pytest.skip("this ffmpeg decodes the damage without an error line")


def _item(tmp_path: Path, song: Path) -> dict[str, Any]:
    roots = [f"{tmp_path / 'Music'}={tmp_path / 'Mirror'}"]
    service = _service(tmp_path, genre_restore_mirror_roots=roots)
    with closing(service):
        (item,) = service.preview_backup_replacement([song])["items"]
    return dict(item)


def test_another_song_of_the_same_length_is_refused(tmp_path: Path) -> None:
    song = _sound(tmp_path / "Music" / NAME, _noise(20, 7))
    _damage(song)
    _sound(tmp_path / "Mirror" / NAME, "sine=frequency=440:duration=20.4:sample_rate=44100")
    item = _item(tmp_path, song)
    assert item["status"] == "not_needed"
    (copy,) = item["copies"]
    assert not copy["usable"] and copy["reason"] in {"other_recording", "not_proven"}
    assert copy["same_recording"] is None


def test_a_copy_that_ends_sooner_is_refused(tmp_path: Path) -> None:
    song = _sound(tmp_path / "Music" / NAME, _noise(20, 7))
    whole = song.read_bytes()
    copy = tmp_path / "Mirror" / NAME
    copy.parent.mkdir(parents=True)
    copy.write_bytes(whole[: len(whole) // 2])
    _damage(song)
    item = _item(tmp_path, song)
    assert item["status"] == "not_needed" and item["reason"] == "shorter_copy"


def test_this_file_from_before_the_damage_is_taken_without_a_fingerprint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _sound(tmp_path / "Music" / NAME, _noise(20, 7))
    copy = tmp_path / "Mirror" / NAME
    copy.parent.mkdir(parents=True)
    shutil.copyfile(song, copy)
    _damage(song)
    assert same_encoding(song, copy)
    from beatneat.audio import fingerprint

    def missing(*_args: Any, **_kwargs: Any) -> Any:
        raise fingerprint.FingerprintToolMissing("not installed")

    monkeypatch.setattr(fingerprint.ChromaprintAdapter, "fingerprint", missing)
    item = _item(tmp_path, song)
    assert item["status"] == "ready", item
    assert item["plan"]["same_recording"] == "encoding"


def test_a_copy_that_cannot_be_compared_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _sound(tmp_path / "Music" / NAME, _noise(20, 7))
    # The same sound encoded once more: no shared bytes, and no fingerprint program.
    copy = tmp_path / "Mirror" / NAME
    copy.parent.mkdir(parents=True)
    assert fx.FFMPEG is not None
    subprocess.run(
        [fx.FFMPEG, "-nostdin", "-v", "error", "-i", str(song), "-b:a", "128k", str(copy)],
        check=True,
    )
    _damage(song)
    assert not same_encoding(song, copy)
    monkeypatch.setattr(AudioRepairOperations, "_same_sound", lambda *_args: lambda _copy: None)
    item = _item(tmp_path, song)
    assert item["status"] == "not_needed" and item["reason"] == "not_proven"


def test_a_shared_cover_is_no_shared_audio(tmp_path: Path) -> None:
    cover = fx.tag_bytes() + bytes(range(256)) * 400
    first = _sound(tmp_path / "a.mp3", _noise(5, 1), "-write_xing", "0", "-id3v2_version", "0")
    second = _sound(tmp_path / "b.mp3", _noise(5, 2), "-write_xing", "0", "-id3v2_version", "0")
    assert not same_encoding(first, second) and same_encoding(first, first)
    for path in (first, second):  # an unreadable tag in front must not count as audio either
        path.write_bytes(b"ID3\x03\x00\x00\xff\xff\xff\xff" + cover + path.read_bytes())
    assert not same_encoding(first, second)
