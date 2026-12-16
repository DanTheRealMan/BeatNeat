"""0.8.62: independent tools read every file the Matroska writer produces.

MKVToolNix's mkvinfo and mkvextract (the portable build, from ``MP3_CLEANER_MKVTOOLNIX`` or
``C:\\mp3dev\\test-tools\\mkvtoolnix-104.0\\mkvtoolnix``) and FFmpeg's ffprobe must read each
written file with the tags BeatNeat's reader reads, and the audio packets must stay
bit-identical (``ffmpeg -map 0:a -c copy -f framemd5``). The sources are byte-built synthetic
files, files FFmpeg makes at test time, and the pinned files of
``tests/fixtures/matroska/manifest.json`` when ``MP3_CLEANER_MATROSKA_TEST_FILES`` names a folder
holding them. The ffprobe checks (tags, packet hashes, the cover) run wherever ffmpeg and
ffprobe are; the mkvinfo and mkvextract checks run where MKVToolNix is too and are left out
where it is not. Nothing reaches the network.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import xml.etree.ElementTree as ElementTree
from collections.abc import Iterator
from pathlib import Path

import pytest

from beatneat.audio import matroska_media
from beatneat.audio.id3_writer import EmbeddedArtwork, ManagedID3Values
from beatneat.audio.synthetic_media import matroska_tag, write_matroska

_MANIFEST = Path(__file__).resolve().parents[2] / "fixtures" / "matroska" / "manifest.json"
_DEFAULT_TOOLS = Path(r"C:\mp3dev\test-tools\mkvtoolnix-104.0\mkvtoolnix")


def _png() -> bytes:
    from io import BytesIO

    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", (8, 8), (180, 60, 40)).save(buffer, format="PNG")
    return buffer.getvalue()


def _mkvtoolnix() -> Path | None:
    folder = Path(os.environ.get("MP3_CLEANER_MKVTOOLNIX") or _DEFAULT_TOOLS)
    found = folder / "mkvinfo.exe"
    if found.is_file():
        return folder
    which = shutil.which("mkvinfo")
    return None if which is None else Path(which).parent


_TOOLS = _mkvtoolnix()
_FFPROBE = shutil.which("ffprobe")
_FFMPEG = shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(
    _FFPROBE is None or _FFMPEG is None, reason="ffmpeg and ffprobe are test-only tools"
)
needs_mkvtoolnix = pytest.mark.skipif(
    _TOOLS is None or _FFPROBE is None or _FFMPEG is None,
    reason="mkvinfo/mkvextract (MKVToolNix) are test-only tools",
)


def _tool(name: str) -> str:
    if _TOOLS is None:
        pytest.skip("MKVToolNix is not available")
    executable = _TOOLS / f"{name}.exe"
    return str(executable if executable.is_file() else _TOOLS / name)


def _run(*command: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(command, capture_output=True, check=False, timeout=300)


_VALUES = ManagedID3Values(
    title="Written Title",
    artist="Written Artist",
    album_artist="Written Album Artist",
    album="Written Album",
    track_number=2,
    track_total=11,
    disc_number=1,
    disc_total=2,
    date="2024-06-01",
    genre="Jazz",
)


def write_and_cover(source: Path, *, ffmpeg_names: bool = True) -> tuple[Path, bytes | None]:
    """A staged copy with the metadata write (and a cover, unless WebM) applied."""

    staged = source.with_name(f".{source.stem}.0123456789abcdef.stage{source.suffix}")
    staged.unlink(missing_ok=True)
    values = (
        _VALUES
        if ffmpeg_names
        else ManagedID3Values(
            **{
                **{
                    name: getattr(_VALUES, name)
                    for name in (
                        "title",
                        "artist",
                        "album_artist",
                        "album",
                        "track_number",
                        "track_total",
                        "disc_number",
                        "disc_total",
                        "date",
                        "genre",
                    )
                },
                "matroska_ffmpeg_names": False,
            }
        )
    )
    matroska_media.stage_matroska_metadata_copy(source, staged, values)
    if matroska_media.read_file(staged).webm:
        return staged, None
    cover = _png()
    matroska_media.replace_matroska_artwork_in_staged_copy(
        staged, EmbeddedArtwork(cover, "image/png", "Front cover")
    )
    return staged, cover


def mkvextract_tags(path: Path) -> list[tuple[int, tuple[str, ...], str, str | None]]:
    """``(level, targets, name path, text)`` of every SimpleTag mkvextract reads."""

    completed = _run(_tool("mkvextract"), str(path), "tags", "-")
    assert completed.returncode == 0, completed.stderr
    if not completed.stdout.strip():
        return []
    root = ElementTree.fromstring(completed.stdout)
    found: list[tuple[int, tuple[str, ...], str, str | None]] = []
    for tag in root.iter("Tag"):
        targets = tag.find("Targets")
        level = 50
        uids: list[str] = []
        if targets is not None:
            value = targets.findtext("TargetTypeValue")
            level = int(value) if value else 50
            for kind, label in (
                ("TrackUID", "track"),
                ("EditionUID", "edition"),
                ("ChapterUID", "chapter"),
                ("AttachmentUID", "attachment"),
            ):
                uids += [f"{label}={item.text}" for item in targets.findall(kind)]

        def walk(
            simple: ElementTree.Element, prefix: str, level: int, uids: tuple[str, ...]
        ) -> None:
            name = f"{prefix}{simple.findtext('Name')}"
            found.append((level, uids, name, simple.findtext("String")))
            for child in simple.findall("Simple"):
                walk(child, f"{name}/", level, uids)

        for simple in tag.findall("Simple"):
            walk(simple, "", level, tuple(uids))
    return found


def our_tags(path: Path) -> list[tuple[int, tuple[str, ...], str, str | None]]:
    file = matroska_media.read_file(path)
    found: list[tuple[int, tuple[str, ...], str, str | None]] = []

    def walk(
        item: matroska_media.SimpleTag, prefix: str, level: int, uids: tuple[str, ...]
    ) -> None:
        name = f"{prefix}{item.name}"
        found.append((level, uids, name, item.text))
        for child in item.nested:
            walk(child, f"{name}/", level, uids)

    for tag in file.tags:
        uids = tuple(f"{kind}={uid}" for kind, uid in tag.uids)
        for item in tag.simple:
            walk(item, "", tag.level, uids)
    return found


def ffprobe_tags(path: Path) -> dict[str, str]:
    completed = _run(
        _FFPROBE or "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format_tags",
        "-of",
        "json",
        str(path),
    )
    assert completed.returncode == 0, completed.stderr
    tags = json.loads(completed.stdout)["format"].get("tags", {})
    return {key.casefold(): value for key, value in tags.items()}


def packets(path: Path) -> list[str]:
    completed = _run(
        _FFMPEG or "ffmpeg",
        "-v",
        "error",
        "-i",
        str(path),
        "-map",
        "0:a",
        "-c",
        "copy",
        "-f",
        "framemd5",
        "-",
    )
    assert completed.returncode == 0, completed.stderr
    return [
        line
        for line in completed.stdout.decode("ascii").splitlines()
        if line and not line.startswith("#")
    ]


def check_written(source: Path) -> dict[str, bool]:
    """Write ``source`` and check it with every tool; the result names what matched."""

    staged, cover = write_and_cover(source)
    if _TOOLS is not None:
        info = _run(_tool("mkvinfo"), str(staged))
        assert info.returncode == 0, info.stdout[-2000:] + info.stderr
        assert mkvextract_tags(staged) == our_tags(staged)
    probed = ffprobe_tags(staged)
    expected = {
        "title": "Written Title",
        "artist": "Written Artist",
        "album": "Written Album",
        "album_artist": "Written Album Artist",
        "genre": "Jazz",
        "date": "2024-06-01",
    }
    assert {key: probed.get(key) for key in expected} == expected, probed
    track = probed.get("track", "")
    assert track.split("/")[0] == "2", probed
    assert probed.get("disc", "").split("/")[0] == "1", probed
    assert packets(staged) == packets(source)
    if cover is not None:
        assert attached_picture(staged) == cover
        if _TOOLS is not None:
            out = staged.with_name("extracted-cover.png")
            out.unlink(missing_ok=True)
            extracted = _run(_tool("mkvextract"), str(staged), "attachments", f"1:{out}")
            assert extracted.returncode == 0, extracted.stderr
            assert out.read_bytes() == cover
    return {"mkvinfo": _TOOLS is not None, "ffprobe": True, "audio": True}


def attached_picture(path: Path) -> bytes:
    """The cover FFmpeg reads: the attachment it shows as an attached-picture stream."""

    completed = _run(
        _FFMPEG or "ffmpeg",
        "-v",
        "error",
        "-i",
        str(path),
        "-map",
        "0:v:0",
        "-c",
        "copy",
        "-frames:v",
        "1",
        "-f",
        "image2pipe",
        "-",
    )
    assert completed.returncode == 0, completed.stderr
    return completed.stdout


# -- byte-built files --------------------------------------------------------------------------


def _synthetic(folder: Path) -> Iterator[Path]:
    spec = [
        matroska_tag([("TITLE", "Old Album"), ("ARTIST", "Old Album Artist")], level=50),
        matroska_tag([("TITLE", "Old"), ("ARTIST", "Old Artist"), ("PART_NUMBER", "1")], level=30),
    ]
    yield write_matroska(folder / "spec.mka", tags=spec, crc=True, chapters=True)
    yield write_matroska(folder / "padded.mka", tags=spec, void_after_tags=4096)
    yield write_matroska(folder / "plain.mka", seek_head=False, cues=False)
    yield write_matroska(folder / "laced.mka", lacing="ebml", tags=spec)
    yield write_matroska(folder / "xiph.mka", lacing="xiph", clusters=4)
    yield write_matroska(folder / "two.mka", second_audio=True, tags=spec)
    yield write_matroska(
        folder / "flat.mka",
        title="Old",
        muxing_app="Lavf63.16.100",
        tags=[matroska_tag([("ARTIST", "Old Artist"), ("ALBUM", "Old Album")])],
    )
    yield write_matroska(folder / "audio.webm", doc_type="webm", tags=spec)


@needs_ffmpeg
@pytest.mark.parametrize(
    "name", ["spec", "padded", "plain", "laced", "xiph", "two", "flat", "audio.webm"]
)
def test_tools_read_written_synthetic_files(tmp_path: Path, name: str) -> None:
    sources = {
        path.stem if path.suffix == ".mka" else path.name: path for path in _synthetic(tmp_path)
    }
    check_written(sources[name])


# -- files FFmpeg makes at test time -----------------------------------------------------------

_SINE = ["-f", "lavfi", "-i", "sine=frequency=440:duration=3:sample_rate=48000"]
_GENERATED: dict[str, list[str]] = {
    "opus.mka": [*_SINE, "-c:a", "libopus", "-metadata", "title=Old", "-metadata", "album=A"],
    "vorbis.mka": [*_SINE, "-c:a", "libvorbis"],
    "flac.mka": [*_SINE, "-c:a", "flac", "-metadata", "artist=Old Artist"],
    "aac.mka": [*_SINE, "-c:a", "aac"],
    "pcm.mka": [*_SINE, "-c:a", "pcm_s16le"],
    "cues-front.mka": [*_SINE, "-c:a", "libopus", "-reserve_index_space", "2048"],
    "opus.webm": [*_SINE, "-c:a", "libopus", "-metadata", "title=Old"],
    "vorbis.webm": [*_SINE, "-c:a", "libvorbis"],
}


@needs_ffmpeg
@pytest.mark.parametrize("name", sorted(_GENERATED))
def test_tools_read_written_ffmpeg_files(tmp_path: Path, name: str) -> None:
    source = tmp_path / name
    made = _run(
        _FFMPEG or "ffmpeg", "-v", "error", "-y", "-nostdin", *_GENERATED[name], str(source)
    )
    if made.returncode != 0:
        pytest.skip(f"this FFmpeg cannot make {name}: {made.stderr[-200:]!r}")
    check_written(source)


@needs_mkvtoolnix
def test_matroska_names_only_still_read_by_mkvextract(tmp_path: Path) -> None:
    source = next(path for path in _synthetic(tmp_path) if path.name == "spec.mka")
    staged, _cover = write_and_cover(source, ffmpeg_names=False)
    assert _run(_tool("mkvinfo"), str(staged)).returncode == 0
    tags = mkvextract_tags(staged)
    assert tags == our_tags(staged)
    assert (50, (), "PART_NUMBER", "1") in tags and (60, (), "TOTAL_PARTS", "2") in tags
    assert packets(staged) == packets(source)


# -- the pinned files ------------------------------------------------------------------------------


def _manifest() -> dict[str, object]:
    return json.loads(_MANIFEST.read_text(encoding="utf-8"))


def test_the_manifest_pins_every_file() -> None:
    manifest = _manifest()
    assert manifest["version"] == 1
    files = manifest["files"]
    assert isinstance(files, list) and files
    names = [entry["name"] for entry in files]
    assert len(names) == len(set(names))
    for entry in files:
        assert entry["kind"] in {"generated", "download"}, entry
        assert entry.get("expect", "write") in {"write", "read_only", "refused"}, entry
        assert entry.get("licence"), entry
        assert isinstance(entry.get("size"), int) and entry["size"] > 0, entry
        assert len(entry.get("sha256", "")) == 64, entry
        if entry["kind"] == "download":
            assert str(entry["url"]).startswith("https://"), entry
        else:
            assert entry["command"][0] in {"{ffmpeg}", "{mkvmerge}"}, entry
    tools = manifest["tools"]
    assert isinstance(tools, dict)
    assert len(tools["mkvtoolnix"]["sha256"]) == 64


def _pinned() -> list[tuple[Path, str]]:
    """The pinned Matroska and WebM files present (and matching their SHA-256) with what the
    manifest expects of each: ``write``, ``read_only`` (a video file) or ``refused``."""

    folder = os.environ.get("MP3_CLEANER_MATROSKA_TEST_FILES")
    if not folder:
        return []
    found: list[tuple[Path, str]] = []
    for entry in _manifest()["files"]:  # type: ignore[union-attr]
        path = Path(folder) / entry["name"]
        if path.suffix.casefold() not in {".mka", ".mkv", ".webm"} or not path.is_file():
            continue
        if path.stat().st_size != entry["size"]:
            continue
        if hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
            continue
        found.append((path, str(entry.get("expect", "write"))))
    return found


@needs_ffmpeg
@pytest.mark.parametrize(
    "pinned", _pinned() or [None], ids=lambda item: item[0].name if item else "none"
)
def test_tools_read_written_pinned_files(tmp_path: Path, pinned: tuple[Path, str] | None) -> None:
    if pinned is None:
        pytest.skip("MP3_CLEANER_MATROSKA_TEST_FILES names no folder with the pinned files")
    source, expect = pinned
    copy = tmp_path / source.name
    shutil.copyfile(source, copy)
    if expect == "write":
        check_written(copy)
        return
    from beatneat.audio.id3_writer import ID3WriteError
    from beatneat.audio.media import inspect_media

    before = copy.read_bytes()
    with pytest.raises(ID3WriteError):
        matroska_media.require_matroska_writable(copy)
    staged = copy.with_name(f".{copy.stem}.0123456789abcdef.stage{copy.suffix}")
    with pytest.raises(ID3WriteError):
        matroska_media.stage_matroska_metadata_copy(copy, staged, _VALUES)
    assert not staged.exists()
    assert copy.read_bytes() == before
    # A video file is read; a file BeatNeat cannot bound is listed as an error.
    assert inspect_media(copy).status == ("error" if expect == "refused" else "ok")
