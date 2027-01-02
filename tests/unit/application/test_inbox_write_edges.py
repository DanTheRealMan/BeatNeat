"""An Inbox write replaces what it planned wherever the file keeps it, and nothing else."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from tests.unit.application.test_inbox_write import _plan, _song

from beatneat.application.inbox_write import InboxSong
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.audio import ape_media, ape_tagged_media, matroska_media
from beatneat.audio import synthetic_media as fake
from beatneat.audio.id3_writer import ID3WriteError, stage_id3_copy
from beatneat.audio.tag_preservation import capture, item_texts
from beatneat.domain.loudness import (
    ALBUM_MEMBERSHIP,
    R128_ALBUM_GAIN,
    R128_TRACK_GAIN,
    TRACK_GAIN,
    TRACK_PEAK,
    LoudnessTags,
)
from beatneat.domain.tag_editor import TagPatch


def _only_tags(song: InboxSong, **fields: str) -> InboxSong:
    """The song as it is on disk now, with these fields as its whole plan."""
    return replace(
        song,
        source=capture_source_identity(song.source.path),
        tags=TagPatch.from_mapping({name: (value,) for name, value in fields.items()}),
        loudness=None,
        clear=frozenset(),
        artwork=None,
        provenance=None,
    )


def _stage(root: Path, song: InboxSong) -> Path:
    (row,) = _plan(root, song)
    manifest = row.manifest
    assert manifest is not None
    return stage_id3_copy(
        song.source.path, manifest.staging_path, manifest.managed_values, artwork=row.artwork
    )


def _texts(path: Path, name: str) -> list[str]:
    return [
        text
        for item in capture(path).items
        if item.key.rpartition(":")[2].casefold() == name.casefold()
        for text in item_texts(item.value)
    ]


@pytest.mark.parametrize("part", ["loudness", "tempo", "both"])
@pytest.mark.parametrize("layout", ["ffmpeg", "matroska"])
@pytest.mark.parametrize("held", [False, True])
def test_matroska_keeps_its_layout_and_one_value(
    tmp_path: Path, part: str, layout: str, held: bool
) -> None:
    old = [("BPM", "90"), (TRACK_GAIN, "+1.00 dB"), (TRACK_PEAK, "0.5")] if held else []
    if layout == "ffmpeg":
        names = [("ARTIST", "Echo"), ("ALBUM", "Keep"), ("PART_NUMBER", "3/10")]
        tags = [fake.matroska_tag([*names, ("ENCODER", "Lavf63.16.100"), *old])]
    else:
        # The old values lie in the album's part, where another program put them.
        tags = [
            fake.matroska_tag([("TITLE", "Keep"), *old], level=50),
            fake.matroska_tag([("TITLE", "Old"), ("ARTIST", "Echo")], level=30),
        ]
    song = _song(tmp_path, "mka")
    path = song.source.path
    path.unlink()
    fake.write_matroska(path, tags=tags, title="Old")
    gain = song.loudness
    assert gain is not None
    song = replace(
        _only_tags(song, bpm="128"),
        **({"tags": None} if part == "loudness" else {}),
        **({"loudness": gain} if part != "tempo" else {}),
    )
    before = matroska_media.read_file(path)
    staged = matroska_media.read_file(_stage(tmp_path, song))
    assert matroska_media.tag_layout(staged) == layout == matroska_media.tag_layout(before)
    assert matroska_media.metadata_of(staged) == matroska_media.metadata_of(before)
    wanted = {} if part == "loudness" else {"BPM": "128"}
    wanted.update(gain.document() if part != "tempo" else {})
    names = [(item.key, item.text) for tag in staged.tags for item in tag.simple]
    for name, text in wanted.items():
        assert [value for key, value in names if key == name] == [text]


@pytest.mark.parametrize("suffix", ["wma", "ape", "wv", "mpc", "mka", "flac"])
def test_a_mood_in_the_song_is_never_replaced(tmp_path: Path, suffix: str) -> None:
    song = _song(tmp_path, suffix)
    _stage(tmp_path, _only_tags(song, mood="Upbeat")).replace(song.source.path)
    with pytest.raises(ID3WriteError, match="already has a mood"):
        _stage(tmp_path, _only_tags(song, mood="Calm"))
    # The other parts still go in, and the mood stays.
    staged = _stage(tmp_path, _only_tags(song, bpm="128"))
    assert _texts(staged, "WM/Mood" if suffix == "wma" else "MOOD") == ["Upbeat"]


@pytest.mark.parametrize(
    "suffix,stored,name",
    [
        ("ape", "Bpm", "BPM"),
        ("ape", "InitialKey", "INITIALKEY"),
        ("ape", "Mood", "MOOD"),
        ("wma", "wm/beatsperminute", "WM/BeatsPerMinute"),
        ("wma", "wm/initialkey", "WM/InitialKey"),
        ("wma", "wm/mood", "WM/Mood"),
    ],
)
def test_a_name_in_other_letters_is_the_same_field(
    tmp_path: Path, suffix: str, stored: str, name: str
) -> None:
    from mutagen.apev2 import APEv2
    from mutagen.asf import ASF

    song = _song(tmp_path, suffix)
    path = song.source.path
    old = "" if "mood" in stored.casefold() else "90"
    if suffix == "ape":
        tag = APEv2()
        tag[stored] = old
        tag.save(path)
    else:
        audio = ASF(path)
        audio.tags[stored] = [old]
        audio.save()
    fields = {"bpm": "128", "initial_key": "F#m", "mood": "Upbeat"}
    staged = _stage(tmp_path, _only_tags(song, **fields))
    assert _texts(staged, name) in (["128"], ["F#m"], ["Upbeat"])


@pytest.mark.parametrize("suffix", ["ape", "wv"])
def test_a_lost_older_tag_refuses_the_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, suffix: str
) -> None:
    song = _song(tmp_path, suffix)
    path = song.source.path
    path.write_bytes(path.read_bytes() + b"TAG" + b"Old".ljust(124, b"\x00") + b"\xff")
    _stage(tmp_path, _only_tags(song, bpm="128")).unlink()

    def loses_it(audio, staged: Path) -> None:
        audio.save(staged)

    monkeypatch.setattr(ape_media, "_save_keeping_id3v1", loses_it)
    monkeypatch.setattr(ape_tagged_media, "_save_keeping_id3v1", loses_it)
    with pytest.raises(ID3WriteError):
        _stage(tmp_path, _only_tags(song, bpm="128"))


def test_an_opus_album_gain_comes_with_its_album_mark(tmp_path: Path) -> None:
    levels = {R128_TRACK_GAIN: "-640", R128_ALBUM_GAIN: "-500", ALBUM_MEMBERSHIP: "a" * 64}
    song = replace(_song(tmp_path, "opus"), loudness=LoudnessTags.from_document(levels))
    (row,) = _plan(tmp_path, song)
    assert not row.omitted
    staged = _stage(tmp_path, song)
    assert {name: _texts(staged, name) for name in levels} == {
        name: [value] for name, value in levels.items()
    }
