"""Offline import fixtures differ only in conductor metadata, never in decoded audio."""

import hashlib
import shutil
import subprocess
from pathlib import Path
from typing import Any

import mutagen
import pytest
from mutagen.id3 import ID3

_KINDS = ("mp3-23", "mp3-24", "flac", "ogg", "opus", "m4a")
_NAMES = ("Mira Dahl", "Éva Sol", "Mira Dahl")
_TITLES = ("River Suite (Take 1)", "River Suite (Take 2)", "Summer Rain")


def test_refuses_to_reuse_an_output_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.conductor_samples import generate

    root = tmp_path / "already here"
    root.mkdir()
    sentinel = root / "README.txt"
    sentinel.write_bytes(b"keep this")
    monkeypatch.setattr(shutil, "which", lambda _: "ffmpeg")
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("unexpected encoder"))
    with pytest.raises(FileExistsError):
        generate(root)
    assert list(root.iterdir()) == [sentinel]
    assert sentinel.read_bytes() == b"keep this"


def test_missing_encoder_creates_no_library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts.conductor_samples import generate

    monkeypatch.setattr(shutil, "which", lambda _: None)
    root = tmp_path / "samples"
    with pytest.raises(RuntimeError, match="ffmpeg"):
        generate(root)
    assert not root.exists()


def test_encoder_failure_leaves_no_completed_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts.conductor_samples import generate

    root = tmp_path / "tones & more"

    def fail(arguments: list[str], **options: Any) -> None:
        assert not options.get("shell")
        assert options["check"] and 0 < options["timeout"] <= 30
        assert arguments.count("-i") == 1
        assert arguments[arguments.index("-i") + 1].startswith("sine=frequency=")
        assert "-n" in arguments and "-nostdin" in arguments
        raise subprocess.CalledProcessError(1, arguments)

    monkeypatch.setattr(shutil, "which", lambda _: "ffmpeg")
    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(subprocess.CalledProcessError):
        generate(root)
    assert not (root / "SHA256SUMS.txt").exists()
    assert not (root / "README.txt").exists()


def _decode(path: Path, ffmpeg: str) -> bytes:
    return subprocess.run(
        [ffmpeg, "-v", "error", "-nostdin", "-i", str(path), "-map", "0:a", "-f", "s16le", "-"],
        capture_output=True,
        check=True,
        timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stdout


def _check_tags(path: Path, kind: str, index: int, name: str | None) -> dict[str, Any]:
    from beatneat.audio.conductor import read_conductor

    stored = read_conductor(path)
    assert not stored.protected and stored.value == name, (kind, index, name, stored)
    track = mutagen.File(path)
    assert 4.9 <= track.info.length <= 5.2
    title = _TITLES[index - 1]
    work = ["River Suite"] if index < 3 else []
    expected = [name] if name else []
    if kind.startswith("mp3"):
        tags = ID3(path, translate=False)
        assert tags.version[:2] == (2, int(kind[-1]))
        assert tags["TIT2"].text == [title]
        assert tags["TALB"].text == [f"River Sessions ({kind})"]
        assert tags["TRCK"].text == [str(index)]
        assert tags["TPE1"].text == tags["TPE2"].text == ["Willow House Ensemble"]
        assert tags["TCOM"].text == ["Nora Field"]
        assert [v for f in tags.getall("TXXX:WORK") for v in f.text] == work
        assert [v for f in tags.getall("TPE3") for v in f.text] == expected
        if name:
            assert tags["TPE3"].encoding == (1 if kind == "mp3-23" else 3)
        field = "TPE3"
    elif kind == "m4a":
        tags = track.tags
        assert tags["©nam"] == [title]
        assert tags["©alb"] == [f"River Sessions ({kind})"]
        assert tags["trkn"] == [(index, 3)]
        assert tags["©ART"] == tags["aART"] == ["Willow House Ensemble"]
        assert tags["©wrt"] == ["Nora Field"]
        assert tags.get("©wrk", []) == work
        field = "----:com.apple.iTunes:CONDUCTOR"
        assert [v.decode("utf-8") for v in tags.get(field, [])] == expected
    else:
        tags = track.tags
        assert tags["TITLE"] == [title]
        assert tags["ALBUM"] == [f"River Sessions ({kind})"]
        assert tags["TRACKNUMBER"] == [str(index)]
        assert tags["ARTIST"] == tags["ALBUMARTIST"] == ["Willow House Ensemble"]
        assert tags["COMPOSER"] == ["Nora Field"]
        assert tags.get("WORK", []) == work
        field = "CONDUCTOR"
        assert tags.get(field, []) == expected
    assert (field in tags) == bool(name)
    return {key: value for key, value in tags.items() if key.casefold() != field.casefold()}


def test_matched_player_libraries_and_manifest(tmp_path: Path) -> None:
    from scripts.conductor_samples import generate

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("The playable conductor samples require ffmpeg")
    root = tmp_path / "new samples & tones"
    generate(root)
    expected_files: dict[str, str] = {}
    for kind in _KINDS:
        heard = set()
        for index, name in enumerate(_NAMES, 1):
            filename = f"{index:02d}.{kind.split('-')[0]}"
            control = root / "without" / kind / filename
            sample = root / "with" / kind / filename
            assert _check_tags(control, kind, index, None) == _check_tags(sample, kind, index, name)
            pcm = _decode(control, ffmpeg)
            assert pcm and any(pcm)
            assert _decode(sample, ffmpeg) == pcm
            heard.add(hashlib.sha256(pcm).digest())
            for path in (control, sample):
                expected_files[path.relative_to(root).as_posix()] = hashlib.sha256(
                    path.read_bytes()
                ).hexdigest()
        assert len(heard) == 3
    actual = (root / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines()
    assert actual == [f"{value}  {key}" for key, value in sorted(expected_files.items())]
    assert {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()} == {
        "README.txt",
        "SHA256SUMS.txt",
        *expected_files,
    }
    note = (root / "README.txt").read_text(encoding="utf-8")
    assert all(word in note for word in ("with", "without", "Mira Dahl", "Éva Sol"))
