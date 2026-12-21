"""Generate synthetic five-second song pairs for isolated player imports.

Run uv run python scripts/song_artist_samples.py NEW_FOLDER with ffmpeg on PATH.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path

import mutagen
from mutagen.id3 import ID3, TALB, TIT2, TPE1, TPE2, TRCK, TXXX
from mutagen.mp4 import MP4, MP4FreeForm

_CREDITS = (("The Alders", "The Feathers"), ("Lark & Lantern", "The Brambles"))
_CODECS = {
    "mp3-23": "libmp3lame",
    "mp3-24": "libmp3lame",
    "flac": "flac",
    "opus": "libopus",
    "m4a": "aac",
}


def _tag(path: Path, kind: str, index: int, names: tuple[str, str], include: bool) -> None:
    ids = [f"00000000-0000-4000-8000-{n:012}" for n in (2 * index - 1, 2 * index)]
    credit = " feat. ".join(names)
    album = f"Artist samples {kind}"
    title = ("Morning Light", "Nightfall")[index - 1]
    if kind.startswith("mp3"):
        version = int(kind[-1])
        tags = ID3()
        for frame, value in (
            (TIT2, title),
            (TALB, album),
            (TPE1, credit),
            (TPE2, "Various Artists"),
            (TRCK, str(index)),
        ):
            tags.add(frame(encoding=1, text=[value]))
        tags.add(TXXX(encoding=1, desc="MusicBrainz Artist Id", text=ids))
        if include and version == 4:
            tags.add(TXXX(encoding=1, desc="ARTISTS", text=list(names)))
        tags.save(path, v2_version=version, v23_sep="/")
    elif kind == "m4a":
        audio = MP4(path)
        audio["©nam"] = [title]
        audio["©alb"] = [album]
        audio["©ART"] = [credit]
        audio["aART"] = ["Various Artists"]
        audio["trkn"] = [(index, 2)]
        prefix = "----:com.apple.iTunes:"
        audio[prefix + "MusicBrainz Artist Id"] = [MP4FreeForm(v.encode()) for v in ids]
        if include:
            audio[prefix + "ARTISTS"] = [MP4FreeForm(v.encode()) for v in names]
        audio.save()
    else:
        audio = mutagen.File(path)
        audio["TITLE"] = [title]
        audio["ALBUM"] = [album]
        audio["ARTIST"] = [credit]
        audio["ALBUMARTIST"] = ["Various Artists"]
        audio["TRACKNUMBER"] = [str(index)]
        audio["MUSICBRAINZ_ARTISTID"] = ids
        if include:
            audio["ARTISTS"] = list(names)
        audio.save()


def generate(root: Path) -> None:
    """Only create new fixtures, never tag an input file or reuse a destination."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("These samples need ffmpeg on PATH.")
    root = root.resolve()
    root.mkdir()
    for kind, codec in _CODECS.items():
        for variant in ("with", "without"):
            (root / variant / kind).mkdir(parents=True)
        for index, names in enumerate(_CREDITS, 1):
            filename = f"{index:02d}.{kind.split('-')[0]}"
            control = root / "without" / kind / filename
            sample = root / "with" / kind / filename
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
                    f"sine=frequency={220 * index}:duration=5",
                    "-c:a",
                    codec,
                    str(control),
                ],
                check=True,
                timeout=30,
            )
            with control.open("rb") as original, sample.open("xb") as copy:
                shutil.copyfileobj(original, copy)
            _tag(control, kind, index, names, False)
            _tag(sample, kind, index, names, True)
    (root / "README.txt").write_text(
        "Import one folder at a time into a fresh test library.\n"
        "Only 'with' adds ARTISTS. Both folders leave ID3v2.3 MP3s without a list.\n"
        "Check both credits and artist links. Lark & Lantern is one band.\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="New folder for two test libraries")
    generate(parser.parse_args().directory)
