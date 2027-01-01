"""Create paired synthetic libraries for isolated conductor-tag import trials.

Run uv run --frozen python scripts/conductor_samples.py NEW_FOLDER with ffmpeg on PATH.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import mutagen
from mutagen.id3 import ID3, TALB, TCOM, TIT2, TPE1, TPE2, TRCK, TXXX

from beatneat.audio.classical_credits import apply_credit, require_credit_written
from beatneat.audio.conductor import apply_conductor, require_conductor_written
from beatneat.domain.classical_credits import split_soloist


@dataclass(frozen=True)
class _Track:
    title: str
    conductor: str
    frequency: int
    orchestra: str
    soloists: tuple[str, ...]
    work: str | None = None


_ARTIST = "Willow House Ensemble"
_COMPOSER = "Nora Field"
_VIOLIN = "Ana Vale (violin)"
_PIANO = "Bo Ström (piano)"
_TRACKS = (
    _Track(
        "River Suite (Take 1)",
        "Mira Dahl",
        330,
        "Forest Orchestra",
        (_VIOLIN, _PIANO),
        "River Suite",
    ),
    _Track("River Suite (Take 2)", "Éva Sol", 440, "Lake Orchestra", (_VIOLIN,), "River Suite"),
    _Track("Summer Rain", "Mira Dahl", 550, "Lake Orchestra", (_PIANO,)),
)
_CODECS = {
    "mp3": "libmp3lame",
    "flac": "flac",
    "ogg": "libvorbis",
    "opus": "libopus",
    "m4a": "aac",
}
_README = """Use separate empty libraries for 'without' and 'with'. Never import both together.
Use the same 18 files in each set for Kodi, Navidrome and MPD. Keep this folder offline.
The five-second clips are synthetic tones. Each format has three tracks.
Expected conductor searches in 'with' per format
  Mira Dahl    01 River Suite (Take 1) and 03 Summer Rain
  Éva Sol      02 River Suite (Take 2)
Neither name should appear in 'without'. Summer Rain has no work tag.
Willow House Ensemble is the artist and Nora Field is the composer throughout.
Record actual results by player version and format, including missed or merged tracks.
SHA256SUMS.txt lists the original file hashes. See docs/developer-reference/tests-and-ci.md.
"""


def _tone(ffmpeg: str, path: Path, codec: str, frequency: int) -> bytes:
    """Use a private, seekable destination so even the AAC sample is a normal M4A."""

    subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-n",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={frequency}:duration=5",
            "-c:a",
            codec,
            "-threads",
            "1",
            str(path),
        ],
        check=True,
        timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return path.read_bytes()


def _control(tone: bytes, kind: str, number: int, track: _Track) -> bytes:
    stream = io.BytesIO(tone)
    album = f"River Sessions ({kind})"
    if kind.startswith("mp3"):
        tags = ID3()
        for frame, value in (
            (TIT2, track.title),
            (TALB, album),
            (TPE1, _ARTIST),
            (TPE2, _ARTIST),
            (TCOM, _COMPOSER),
            (TRCK, str(number)),
        ):
            tags.add(frame(encoding=1, text=[value]))
        if track.work:
            tags.add(TXXX(encoding=1, desc="WORK", text=[track.work]))
        tags.save(stream, v2_version=int(kind[-1]))
    else:
        audio = mutagen.File(stream)
        if audio.tags is None:
            audio.add_tags()
        if kind == "m4a":
            audio["©nam"] = [track.title]
            audio["©alb"] = [album]
            audio["©ART"] = [_ARTIST]
            audio["aART"] = [_ARTIST]
            audio["©wrt"] = [_COMPOSER]
            audio["trkn"] = [(number, len(_TRACKS))]
            if track.work:
                audio["©wrk"] = [track.work]
        else:
            audio["TITLE"] = [track.title]
            audio["ALBUM"] = [album]
            audio["ARTIST"] = [_ARTIST]
            audio["ALBUMARTIST"] = [_ARTIST]
            audio["COMPOSER"] = [_COMPOSER]
            audio["TRACKNUMBER"] = [str(number)]
            if track.work:
                audio["WORK"] = [track.work]
        stream.seek(0)
        audio.save(stream)
    return stream.getvalue()


def _with_credits(control: bytes, kind: str, track: _Track, classical: bool) -> bytes:
    """Change only an in-memory copy, then verify each serialized native field."""

    stream = io.BytesIO(control)
    native = "id3" if kind.startswith("mp3") else "mp4" if kind == "m4a" else "vorbis"
    extra = {}
    if classical:
        extra["orchestra"] = (track.orchestra,)
        if kind != "mp3-23":
            extra["soloists"] = track.soloists
    if native == "id3":
        tags = ID3(stream, translate=False)
    else:
        audio = mutagen.File(stream)
        tags = audio.tags
    apply_conductor(tags, track.conductor, kind=native)
    for role, values in extra.items():
        apply_credit(tags, role, values, kind=native)
    stream.seek(0)
    if native == "id3":
        tags.save(stream, v2_version=int(kind[-1]))
    else:
        audio.save(stream)
    stream.seek(0)
    saved = ID3(stream, translate=False) if native == "id3" else mutagen.File(stream).tags
    require_conductor_written(saved, track.conductor, kind=native)
    for role, values in extra.items():
        require_credit_written(saved, role, values, kind=native)
    return stream.getvalue()


def _create(path: Path, content: bytes) -> None:
    with path.open("xb") as output:
        output.write(content)


def _worksheet(kinds: list[str]) -> bytes:
    """List the names encoded in each library, not guesses about player behavior."""

    credits: dict[tuple[str, str], list[str]] = {}
    for index, track in enumerate(_TRACKS, 1):
        people = [("conductor", track.conductor), ("orchestra", track.orchestra)]
        for soloist in track.soloists:
            pair = split_soloist(soloist)
            if pair is None:
                raise ValueError("The sample needs a soloist with an instrument.")
            people.append(("soloist", pair[0]))
        for person in people:
            credits.setdefault(person, []).append(f"{index:02}")

    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(
        (
            "player",
            "version",
            "library",
            "format",
            "role",
            "search",
            "expected",
            "displayed",
            "found",
            "notes",
        )
    )
    for player in ("Plex", "Jellyfin", "Emby", "Navidrome", "Kodi"):
        for variant in ("without", "with"):
            for kind in kinds:
                for (role, name), tracks in credits.items():
                    expected = "none"
                    if variant == "with":
                        unsupported = kind == "mp3-23" and role == "soloist"
                        expected = "not encoded" if unsupported else " ".join(tracks)
                    writer.writerow((player, "", variant, kind, role, name, expected, "", "", ""))
    return stream.getvalue().encode("utf-8")


def generate(root: Path, *, classical: bool = False) -> None:
    """Write only new synthetic files. Never read media from the destination."""

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("These samples need ffmpeg on PATH.")
    root.mkdir(mode=0o700)
    for variant in ("with", "without"):
        (root / variant).mkdir()
    checksums: dict[str, str] = {}
    formats = []
    with tempfile.TemporaryDirectory(prefix="beatneat-tones-") as temp:
        for suffix, codec in _CODECS.items():
            kinds = ("mp3-23", "mp3-24") if suffix == "mp3" else (suffix,)
            formats.extend(kinds)
            for kind in kinds:
                for variant in ("with", "without"):
                    (root / variant / kind).mkdir()
            for number, track in enumerate(_TRACKS, 1):
                filename = f"{number:02d}.{suffix}"
                tone = _tone(ffmpeg, Path(temp) / filename, codec, track.frequency)
                for kind in kinds:
                    control = _control(tone, kind, number, track)
                    sample = _with_credits(control, kind, track, classical)
                    for variant, data in (("without", control), ("with", sample)):
                        relative = Path(variant) / kind / filename
                        _create(root / relative, data)
                        checksums[relative.as_posix()] = hashlib.sha256(data).hexdigest()
    manifest = "".join(f"{digest}  {key}\n" for key, digest in sorted(checksums.items()))
    _create(root / "SHA256SUMS.txt", manifest.encode("utf-8"))
    note = _README
    if classical:
        _create(root / "trials.csv", _worksheet(formats))
        note = """Import 'without' and 'with' into separate empty, offline test libraries.
Use the same settings with online lookups and tag writing off. Do not import the parent.
Each library has 18 synthetic five-second tones in six formats, three tracks per album.
Only 'with' includes conductor, orchestra and soloists. ID3v2.3 omits soloists by design.
The expected column of trials.csv lists track numbers from the tags, not player results.
Record player and client version, displayed credits and actual search hits separately.
Note missing filters, merged songs and missing files. Blank results mean not yet tested.
SHA256SUMS.txt lists the original file hashes. See docs/developer-reference/tests-and-ci.md.
"""
    _create(root / "README.txt", note.encode("utf-8"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="New folder for two temporary test libraries")
    parser.add_argument(
        "--classical",
        action="store_true",
        help="Include orchestras, soloists and a blank player worksheet",
    )
    args = parser.parse_args()
    generate(args.directory, classical=args.classical)
