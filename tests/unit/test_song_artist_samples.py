"""The two server libraries differ in their separate artists, never in their credits."""

import shutil
from pathlib import Path

import mutagen
import pytest


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="server samples require ffmpeg")
def test_generate_paired_samples(tmp_path: Path) -> None:
    from scripts.song_artist_samples import generate

    root = tmp_path / "samples"
    generate(root)
    readme = (root / "README.txt").read_text(encoding="utf-8")
    assert "ID3v2.3" in readme
    credits = (
        ("The Alders", "The Feathers"),
        ("Lark & Lantern", "The Brambles"),
    )
    for variant in ("with", "without"):
        files = list((root / variant).glob("*/*"))
        assert len(files) == 10
        for kind in ("mp3-23", "mp3-24", "flac", "opus", "m4a"):
            for index, names in enumerate(credits, 1):
                path = root / variant / kind / f"{index:02d}.{kind.split('-')[0]}"
                media = mutagen.File(path)
                assert 4.9 <= media.info.length <= 5.2
                tags = media.tags
                ids = [f"00000000-0000-4000-8000-{n:012}" for n in (2 * index - 1, 2 * index)]
                display = " feat. ".join(names)
                expected = list(names) if variant == "with" else []
                if kind.startswith("mp3"):
                    assert tags.version[:2] == (2, int(kind[-1]))
                    assert tags["TPE1"].text == [display]
                    assert "TXXX:Artists" not in tags
                    actual = [s for frame in tags.getall("TXXX:ARTISTS") for s in frame.text]
                    if kind == "mp3-23":
                        ids = ["/".join(ids)]
                        expected = []
                        assert (
                            path.read_bytes() == (root / "without" / kind / path.name).read_bytes()
                        )
                    assert tags["TXXX:MusicBrainz Artist Id"].text == ids
                elif kind == "m4a":
                    assert tags["©ART"] == [display]
                    prefix = "----:com.apple.iTunes:"
                    assert [b.decode() for b in tags[prefix + "MusicBrainz Artist Id"]] == ids
                    actual = [b.decode() for b in tags.get(prefix + "ARTISTS", [])]
                else:
                    assert tags["ARTIST"] == [display]
                    assert tags["MUSICBRAINZ_ARTISTID"] == ids
                    actual = tags.get("ARTISTS", [])
                assert actual == expected
    with pytest.raises(FileExistsError):
        generate(root)
