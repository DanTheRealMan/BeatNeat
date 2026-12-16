"""0.7.44: MusicBrainz release ids are read from every container's own tag format, read-only."""

from __future__ import annotations

from pathlib import Path

from mutagen.id3 import ID3, TIT2, TXXX
from mutagen.mp4 import MP4FreeForm

from beatneat.audio.release_identity import (
    ReleaseIdentifiers,
    read_release_identifiers,
    release_identifiers_from_tags,
)

RELEASE = "c7f648e2-9c6d-32df-b5ee-ccab3e696a51"
GROUP = "72d15666-99a7-321e-b1f3-a3f8c09dff9f"


def test_each_tag_format_names_the_ids_its_own_way() -> None:
    expected = ReleaseIdentifiers(album_id=RELEASE, release_group_id=GROUP)
    vorbis = [("MUSICBRAINZ_ALBUMID", RELEASE), ("musicbrainz_releasegroupid", GROUP)]
    mp4 = {
        "----:com.apple.iTunes:MusicBrainz Album Id": [MP4FreeForm(RELEASE.encode())],
        "----:com.apple.iTunes:MusicBrainz Release Group Id": [MP4FreeForm(GROUP.encode())],
    }
    asf = {"MusicBrainz/Album Id": [RELEASE], "MusicBrainz/Release Group Id": [GROUP.upper()]}
    ape = {"MUSICBRAINZ_ALBUMID": RELEASE, "MusicBrainz Release Group Id": f"{GROUP}/other"}
    assert release_identifiers_from_tags(vorbis) == expected
    assert release_identifiers_from_tags(mp4) == expected
    assert release_identifiers_from_tags(asf) == expected
    assert release_identifiers_from_tags(ape) == expected
    assert release_identifiers_from_tags({"MusicBrainz Album Id": "not-a-uuid"}) == (
        ReleaseIdentifiers(None, None)
    )


def test_an_mp3_is_read_and_an_unreadable_file_has_no_ids(tmp_path: Path) -> None:
    path = tmp_path / "Taxman.mp3"
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Taxman"]))
    tags.add(TXXX(encoding=3, desc="MusicBrainz Album Id", text=[RELEASE]))
    tags.add(TXXX(encoding=3, desc="MusicBrainz Release Group Id", text=[GROUP]))
    tags.save(path, v2_version=3)
    with path.open("ab") as stream:
        stream.write(b"\xff\xfb\x90\x64" + b"\x00" * 400)
    before = path.read_bytes()

    assert read_release_identifiers(path) == ReleaseIdentifiers(RELEASE, GROUP)
    assert path.read_bytes() == before
    garbage = tmp_path / "broken.flac"
    garbage.write_bytes(b"not audio")
    assert read_release_identifiers(garbage) == ReleaseIdentifiers(None, None)
    assert read_release_identifiers(tmp_path / "missing.mp3") == ReleaseIdentifiers(None, None)
