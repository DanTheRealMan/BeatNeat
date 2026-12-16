"""0.7.51: a write that manages producer (or composer, or publisher) keeps what it does not change.

Found by the v0.7.50 measurement: the ID3 writer replaced the whole involved-people list (TIPL,
and IPLS of an ID3v2.3 tag) with the producer alone, so every engineer, mix, DJ-mix or arranger
credit in it was lost, and every writer collapsed several producers (or composers, or labels) into
one value, even when the write set the value the file already had. Production evidence: byte-
identical copies of written files' originals still hold, for example, Jane's Addiction "Thank You
Boys" with four engineer and two mix credits beside two producers; the written file holds one
producer entry. Synthetic fixtures only.
"""

from __future__ import annotations

import shutil
import subprocess  # nosec B404
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest
from mutagen.apev2 import APEv2
from mutagen.asf import ASF
from mutagen.flac import FLAC
from mutagen.id3 import (
    APIC,
    ID3,
    IPLS,
    TALB,
    TCOM,
    TIPL,
    TIT2,
    TMCL,
    TPE1,
    TPUB,
)
from mutagen.mp4 import MP4
from mutagen.oggvorbis import OggVorbis

import beatneat.audio.id3_writer as id3_writer_module
from beatneat.audio.credit_values import (
    credit_entries,
    credit_unchanged,
    other_role_entries,
    replace_role_entries,
)
from beatneat.audio.id3_reader import read_id3_metadata
from beatneat.audio.id3_writer import (
    EmbeddedArtwork,
    ID3WriteError,
    ManagedID3Values,
    stage_artwork_copy,
    stage_id3_copy,
)
from beatneat.audio.media import inspect_media, media_audio_payload_digest
from beatneat.audio.synthetic_media import (
    write_ape,
    write_flac,
    write_mp2,
    write_ogg_vorbis,
    write_wma,
)

ROLES = [
    ["engineer", "Ronnie S. Champagne"],
    ["engineer", "Dave Jerden"],
    ["mix", "Perry Farrell"],
    ["producer", "Perry Farrell"],
    ["producer", "Dave Jerden"],
    ["DJ-mix", "Rawle James"],
    ["arranger", "Paul Buckmaster"],
]
MUSICIANS = [["guitar", "Dave Navarro"], ["vocals", "Perry Farrell"]]
_JPEG = b"\xff\xd8\xff\xe0" + b"synthetic-jpeg"


# --- the pure rules -------------------------------------------------------------------------


def test_credit_entries_invert_the_readers_join_only_for_distinct_names() -> None:
    assert credit_entries("Perry Farrell; Dave Jerden") == ("Perry Farrell", "Dave Jerden")
    assert credit_entries("Perry Farrell") == ("Perry Farrell",)
    # Not the readers' join: written as given, so it reads back exactly.
    assert credit_entries("Perry Farrell;Dave Jerden") == ("Perry Farrell;Dave Jerden",)
    assert credit_entries("Perry Farrell; Perry Farrell") == ("Perry Farrell; Perry Farrell",)
    assert credit_entries("A ; B") == ("A ; B",)


def test_replace_role_entries_keeps_every_other_pair_in_place() -> None:
    replaced = replace_role_entries(ROLES, "producer", ("Rick Rubin",))

    assert replaced == [
        ["engineer", "Ronnie S. Champagne"],
        ["engineer", "Dave Jerden"],
        ["mix", "Perry Farrell"],
        ["producer", "Rick Rubin"],
        ["DJ-mix", "Rawle James"],
        ["arranger", "Paul Buckmaster"],
    ]
    assert other_role_entries(replaced, "producer") == other_role_entries(ROLES, "producer")
    # The file's spelling of the role is kept; a list without the role gains it at the end.
    assert replace_role_entries([["Producer", "A"], ["mix", "B"]], "producer", ("C",)) == [
        ["Producer", "C"],
        ["mix", "B"],
    ]
    assert replace_role_entries([["mix", "B"]], "producer", ("C",)) == [
        ["mix", "B"],
        ["producer", "C"],
    ]
    # Removal removes only the role.
    assert replace_role_entries(ROLES, "producer", ()) == other_role_entries(ROLES, "producer")
    assert replace_role_entries([[" producer ", "A"]], "producer", ()) == []


def test_credit_unchanged_compares_with_the_value_the_reader_reports() -> None:
    assert credit_unchanged("A; B", "A; B")
    assert not credit_unchanged("A; B", "A")
    assert not credit_unchanged(None, "A")
    assert not credit_unchanged("A", None)


# --- ID3 -------------------------------------------------------------------------------------


def _mp3(tmp_path: Path, *, version: int = 4, frames: tuple[Any, ...] = ()) -> Path:
    path = write_mp2(tmp_path / "source.mp3", layer=3, tags={"title": "Song"})
    tags = ID3(path)
    tags.add(cast(Any, TIT2)(encoding=3, text=["Song"]))
    tags.add(cast(Any, TPE1)(encoding=3, text=["Jane's Addiction"]))
    tags.add(cast(Any, TALB)(encoding=3, text=["Nothing's Shocking"]))
    for frame in frames:
        tags.add(frame)
    tags.save(path, v2_version=version)
    return path


def _id3_values(path: Path, **changes: Any) -> ManagedID3Values:
    metadata = read_id3_metadata(path)
    fields: dict[str, Any] = {
        "title": metadata.title,
        "artist": "; ".join(metadata.artists) or None,
        "album_artist": metadata.album_artist,
        "album": metadata.album,
        "track_number": metadata.track_number,
        "track_total": metadata.track_total,
        "disc_number": metadata.disc_number,
        "disc_total": metadata.disc_total,
        "date": metadata.date,
        "genre": metadata.genre,
        "composer": metadata.composer,
        "producer": metadata.producer,
        "publisher": metadata.publisher,
    }
    fields.update(changes)
    return ManagedID3Values(**fields)


def _raw_people(path: Path) -> dict[str, list[list[str]]]:
    tags = ID3(path, translate=False)
    return {
        frame_id: [
            [str(role), str(person)]
            for frame in tags.getall(frame_id)
            for role, person in frame.people
        ]
        for frame_id in ("TIPL", "IPLS", "TMCL")
        if tags.getall(frame_id)
    }


def _tipl(people: list[list[str]], encoding: int = 3) -> Any:
    return cast(Any, TIPL)(encoding=encoding, people=people)


def test_a_new_producer_replaces_only_the_producer_entries(tmp_path: Path) -> None:
    source = _mp3(tmp_path, frames=(_tipl(ROLES), cast(Any, TMCL)(encoding=3, people=MUSICIANS)))
    staged = tmp_path / ".song.stage.mp3"
    payload = media_audio_payload_digest(source)
    original = source.read_bytes()

    stage_id3_copy(
        source, staged, _id3_values(source, title="Thank You Boys", producer="Rick Rubin")
    )

    assert _raw_people(staged) == {
        "TIPL": [
            ["engineer", "Ronnie S. Champagne"],
            ["engineer", "Dave Jerden"],
            ["mix", "Perry Farrell"],
            ["producer", "Rick Rubin"],
            ["DJ-mix", "Rawle James"],
            ["arranger", "Paul Buckmaster"],
        ],
        "TMCL": MUSICIANS,
    }
    assert read_id3_metadata(staged).producer == "Rick Rubin"
    assert media_audio_payload_digest(staged) == payload
    assert source.read_bytes() == original


def test_an_unchanged_producer_leaves_the_list_exactly_as_it_is(tmp_path: Path) -> None:
    """The approval routes write the file's own producer when research proposes none."""

    source = _mp3(tmp_path, frames=(_tipl(ROLES),))
    staged = tmp_path / ".song.stage.mp3"
    values = _id3_values(source, title="Thank You Boys")
    assert values.producer == "Perry Farrell; Dave Jerden"

    stage_id3_copy(source, staged, values)

    assert _raw_people(staged) == {"TIPL": ROLES}
    assert read_id3_metadata(staged).title == "Thank You Boys"


def test_several_new_producers_are_one_entry_each(tmp_path: Path) -> None:
    source = _mp3(tmp_path, frames=(_tipl([["mix", "Chris Lord-Alge"], ["producer", "Old"]]),))
    staged = tmp_path / ".song.stage.mp3"

    stage_id3_copy(source, staged, _id3_values(source, producer="Rob Cavallo; Green Day"))

    assert _raw_people(staged) == {
        "TIPL": [["mix", "Chris Lord-Alge"], ["producer", "Rob Cavallo"], ["producer", "Green Day"]]
    }
    assert read_id3_metadata(staged).producer == "Rob Cavallo; Green Day"


def test_a_producer_value_that_is_no_join_is_one_entry(tmp_path: Path) -> None:
    source = _mp3(tmp_path, frames=(_tipl([["engineer", "E"]]),))
    staged = tmp_path / ".song.stage.mp3"

    stage_id3_copy(source, staged, _id3_values(source, producer="A;B"))

    assert _raw_people(staged) == {"TIPL": [["engineer", "E"], ["producer", "A;B"]]}
    assert read_id3_metadata(staged).producer == "A;B"


def test_a_file_without_involved_people_gains_a_producer_list(tmp_path: Path) -> None:
    source = _mp3(tmp_path)
    staged = tmp_path / ".song.stage.mp3"

    stage_id3_copy(source, staged, _id3_values(source, producer="Ted Templeman"))

    assert _raw_people(staged) == {"TIPL": [["producer", "Ted Templeman"]]}


def test_an_id3v23_ipls_list_stays_ipls_with_its_other_roles(tmp_path: Path) -> None:
    ipls = cast(Any, IPLS)(encoding=1, people=ROLES)
    source = _mp3(tmp_path, version=3, frames=(ipls,))
    assert _raw_people(source) == {"IPLS": ROLES}
    unchanged = tmp_path / ".unchanged.stage.mp3"
    changed = tmp_path / ".changed.stage.mp3"

    stage_id3_copy(source, unchanged, _id3_values(source, title="Thank You Boys"))
    stage_id3_copy(source, changed, _id3_values(source, producer="Rick Rubin"))

    assert ID3(unchanged).version == (2, 3, 0)
    assert _raw_people(unchanged) == {"IPLS": ROLES}
    assert _raw_people(changed) == {
        "IPLS": replace_role_entries(ROLES, "producer", ("Rick Rubin",))
    }
    assert read_id3_metadata(changed).producer == "Rick Rubin"


def test_an_ipls_list_beside_a_tipl_list_is_no_longer_dropped(tmp_path: Path) -> None:
    """Mutagen's translation drops IPLS when TIPL exists; every rewrite used to lose it."""

    source = _mp3(tmp_path, version=3, frames=(_tipl([["producer", "Old"], ["mix", "M"]], 1),))
    tags = ID3(source, translate=False)
    tags.add(cast(Any, IPLS)(encoding=1, people=[["engineer", "E"], ["producer", "Old"]]))
    tags.save(source, v2_version=3)
    assert _raw_people(source) == {
        "TIPL": [["producer", "Old"], ["mix", "M"]],
        "IPLS": [["engineer", "E"], ["producer", "Old"]],
    }
    kept = tmp_path / ".kept.stage.mp3"
    changed = tmp_path / ".changed.stage.mp3"

    stage_id3_copy(source, kept, _id3_values(source, title="New"))
    stage_id3_copy(source, changed, _id3_values(source, producer="New Producer"))

    assert _raw_people(kept) == _raw_people(source)
    assert _raw_people(changed) == {
        "TIPL": [["producer", "New Producer"], ["mix", "M"]],
        "IPLS": [["engineer", "E"], ["producer", "New Producer"]],
    }


def test_a_latin1_list_gains_unicode_for_a_name_it_cannot_hold(tmp_path: Path) -> None:
    source = _mp3(tmp_path, version=3, frames=(_tipl([["engineer", "E"]], 0),))
    staged = tmp_path / ".song.stage.mp3"

    stage_id3_copy(source, staged, _id3_values(source, producer="Tré Cool"))

    assert _raw_people(staged) == {"TIPL": [["engineer", "E"], ["producer", "Tré Cool"]]}


def test_removing_a_role_keeps_the_others_and_drops_an_empty_frame() -> None:
    tags = ID3()
    tags.add(_tipl([["engineer", "E"], ["producer", "P"]]))
    id3_writer_module._replace_involved_role(tags, "producer", ())
    assert [list(pair) for pair in tags.getall("TIPL")[0].people] == [["engineer", "E"]]

    only = ID3()
    only.add(_tipl([["producer", "P"], ["Producer", "Q"]]))
    id3_writer_module._replace_involved_role(only, "producer", ())
    assert only.getall("TIPL") == []


def test_an_unchanged_composer_or_publisher_frame_is_kept_as_it_is(tmp_path: Path) -> None:
    source = _mp3(
        tmp_path,
        version=3,
        frames=(
            cast(Any, TCOM)(encoding=0, text=["Robert Clivillés/Freedom Williams"]),
            cast(Any, TPUB)(encoding=0, text=["Columbia"]),
        ),
    )
    kept = tmp_path / ".kept.stage.mp3"
    changed = tmp_path / ".changed.stage.mp3"
    assert read_id3_metadata(source).composer == "Robert Clivillés/Freedom Williams"

    stage_id3_copy(source, kept, _id3_values(source, title="Gonna Make You Sweat"))
    stage_id3_copy(source, changed, _id3_values(source, composer="David Cole", publisher="Sony"))

    # Kept frames keep their own (Latin-1) encoding; set frames are written as before.
    assert (ID3(kept)["TCOM"].text, ID3(kept)["TCOM"].encoding) == (
        ["Robert Clivillés/Freedom Williams"],
        0,
    )
    assert (ID3(kept)["TPUB"].text, ID3(kept)["TPUB"].encoding) == (["Columbia"], 0)
    assert ID3(changed)["TCOM"].text == ["David Cole"]
    assert ID3(changed)["TPUB"].text == ["Sony"]


def test_a_multi_valued_id3_composer_set_to_its_first_value_keeps_every_value(
    tmp_path: Path,
) -> None:
    """0.7.54: an ID3v2.3 save keeps several values separate (it no longer joins them with
    "/"), so a composer frame whose reader value is unchanged is kept with every value (until
    0.7.54 it was replaced by its first value, losing "Freedom Williams")."""

    source = _mp3(
        tmp_path,
        frames=(cast(Any, TCOM)(encoding=3, text=["Robert Clivillés", "Freedom Williams"]),),
    )
    staged = tmp_path / ".song.stage.mp3"
    assert read_id3_metadata(source).composer == "Robert Clivillés"

    stage_id3_copy(source, staged, _id3_values(source, title="Gonna Make You Sweat"))

    assert ID3(staged).version == (2, 3, 0)
    assert ID3(staged)["TCOM"].text == ["Robert Clivillés", "Freedom Williams"]
    assert read_id3_metadata(staged).composer == "Robert Clivillés"


def test_a_writer_that_drops_a_kept_role_fails_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _mp3(tmp_path, frames=(_tipl(ROLES),))
    staged = tmp_path / ".song.stage.mp3"
    original = source.read_bytes()

    def the_old_writer(tags: Any, role: str, persons: tuple[str, ...]) -> None:
        tags.delall("TIPL")
        tags.add(_tipl([[role, person] for person in persons]))

    monkeypatch.setattr(id3_writer_module, "_replace_involved_role", the_old_writer)

    with pytest.raises(ID3WriteError, match="involved-people verification"):
        stage_id3_copy(source, staged, _id3_values(source, producer="Rick Rubin"))

    assert not staged.exists()
    assert source.read_bytes() == original


def test_a_cover_rewrite_keeps_an_id3v23_ipls_list(tmp_path: Path) -> None:
    source = _mp3(tmp_path, version=3, frames=(cast(Any, IPLS)(encoding=1, people=ROLES),))
    staged = tmp_path / ".song.stage"

    stage_artwork_copy(
        source,
        staged,
        EmbeddedArtwork(data=_JPEG, mime_type="image/jpeg", description="Front cover"),
    )

    assert _raw_people(staged) == {"IPLS": ROLES}
    assert len(ID3(staged).getall("APIC")) == 1
    assert isinstance(ID3(staged).getall("APIC")[0], APIC)


# --- the other containers -------------------------------------------------------------------


def _vorbis(path: Path) -> dict[str, list[str]]:
    tags = (FLAC(path) if path.name.endswith(".flac") else OggVorbis(path)).tags
    assert tags is not None
    return {key.lower(): list(tags[key]) for key in tags.keys()}  # noqa: SIM118 - a VComment


_VORBIS_COMMENTS = {
    "title": ["Song"],
    "artist": ["Artist"],
    "producer": ["Perry Farrell", "Dave Jerden"],
    "composer": ["Robert Clivillés", "Freedom Williams"],
    "label": ["Columbia"],
    "organization": ["Sony"],
    "unrelated": ["kept"],
}


def _flac(tmp_path: Path) -> Path:
    return write_flac(tmp_path / "source.flac", comments=_VORBIS_COMMENTS)


def _ogg(tmp_path: Path) -> Path:
    return write_ogg_vorbis(tmp_path / "source.ogg", comments=_VORBIS_COMMENTS)


@pytest.mark.parametrize("fixture", [_flac, _ogg], ids=["flac", "ogg"])
def test_vorbis_credits_stay_multi_valued(tmp_path: Path, fixture: Callable[[Path], Path]) -> None:
    source = fixture(tmp_path)
    kept = tmp_path / f".kept.stage{source.suffix}"
    changed = tmp_path / f".changed.stage{source.suffix}"
    payload = media_audio_payload_digest(source)
    values = _media_values(source, title="New Title")
    assert (values.producer, values.composer, values.publisher) == (
        "Perry Farrell; Dave Jerden",
        "Robert Clivillés",
        "Columbia",
    )

    stage_id3_copy(source, kept, values)
    stage_id3_copy(source, changed, _media_values(source, producer="Rob Cavallo; Green Day"))

    written = _vorbis(kept)
    assert written["producer"] == ["Perry Farrell", "Dave Jerden"]
    assert written["composer"] == ["Robert Clivillés", "Freedom Williams"]
    assert (written["label"], written["organization"]) == (["Columbia"], ["Sony"])
    assert _vorbis(changed)["producer"] == ["Rob Cavallo", "Green Day"]
    assert _vorbis(changed)["unrelated"] == ["kept"]
    assert inspect_media(changed).metadata.producer == "Rob Cavallo; Green Day"
    assert media_audio_payload_digest(kept) == payload


def test_ape_credits_stay_multi_valued(tmp_path: Path) -> None:
    source = write_ape(
        tmp_path / "source.ape",
        tags={
            "Title": "Song",
            "Artist": "Artist",
            "Producer": "Perry Farrell\x00Dave Jerden",
            "Composer": "Robert Clivillés\x00Freedom Williams",
        },
    )
    kept = tmp_path / ".kept.stage.ape"
    changed = tmp_path / ".changed.stage.ape"

    stage_id3_copy(source, kept, _media_values(source, title="New Title"))
    stage_id3_copy(source, changed, _media_values(source, producer="Rob Cavallo; Green Day"))

    assert list(APEv2(kept)["Producer"]) == ["Perry Farrell", "Dave Jerden"]
    assert list(APEv2(kept)["Composer"]) == ["Robert Clivillés", "Freedom Williams"]
    assert list(APEv2(changed)["Producer"]) == ["Rob Cavallo", "Green Day"]
    assert inspect_media(changed).metadata.producer == "Rob Cavallo; Green Day"


def test_wma_credits_stay_multi_valued(tmp_path: Path) -> None:
    source = write_wma(tmp_path / "source.wma", tags={"Title": "Song", "Author": "Artist"})
    audio = ASF(source)
    audio.tags["WM/Producer"] = ["Perry Farrell", "Dave Jerden"]
    audio.tags["WM/Composer"] = ["Robert Clivillés", "Freedom Williams"]
    audio.save()
    kept = tmp_path / ".kept.stage.wma"
    changed = tmp_path / ".changed.stage.wma"

    stage_id3_copy(source, kept, _media_values(source, title="New Title"))
    stage_id3_copy(source, changed, _media_values(source, producer="Rob Cavallo; Green Day"))

    def values(path: Path, key: str) -> list[str]:
        return [str(item.value) for item in ASF(path).tags[key]]

    assert values(kept, "WM/Producer") == ["Perry Farrell", "Dave Jerden"]
    assert values(kept, "WM/Composer") == ["Robert Clivillés", "Freedom Williams"]
    assert values(changed, "WM/Producer") == ["Rob Cavallo", "Green Day"]
    assert inspect_media(changed).metadata.producer == "Rob Cavallo; Green Day"


def test_m4a_credits_stay_multi_valued(tmp_path: Path) -> None:
    executable = shutil.which("ffmpeg")
    if executable is None:
        pytest.skip("ffmpeg is required for the synthetic M4A fixture")
    source = tmp_path / "source.m4a"
    subprocess.run(  # nosec B603
        [
            executable,
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-c:a",
            "aac",
            "-metadata",
            "title=Song",
            "-metadata",
            "artist=Artist",
            str(source),
        ],
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    audio = MP4(source)
    assert audio.tags is not None
    audio.tags["----:com.apple.iTunes:PRODUCER"] = [b"Paul Thomas Anderson", b"Karyn Rachtman"]
    audio.tags["\N{COPYRIGHT SIGN}wrt"] = ["Robert Clivillés", "Freedom Williams"]
    audio.save()
    kept = tmp_path / ".kept.stage.m4a"
    changed = tmp_path / ".changed.stage.m4a"
    values = _media_values(source, title="New Title")
    assert values.producer == "Paul Thomas Anderson; Karyn Rachtman"

    stage_id3_copy(source, kept, values)
    stage_id3_copy(source, changed, _media_values(source, producer="Rob Cavallo; Green Day"))

    def freeform(path: Path) -> list[bytes]:
        tags = MP4(path).tags
        assert tags is not None
        return [bytes(value) for value in tags["----:com.apple.iTunes:PRODUCER"]]

    assert freeform(kept) == [b"Paul Thomas Anderson", b"Karyn Rachtman"]
    kept_tags = MP4(kept).tags
    assert kept_tags is not None
    assert list(kept_tags["\N{COPYRIGHT SIGN}wrt"]) == ["Robert Clivillés", "Freedom Williams"]
    assert freeform(changed) == [b"Rob Cavallo", b"Green Day"]
    assert inspect_media(changed).metadata.producer == "Rob Cavallo; Green Day"


def _media_values(path: Path, **changes: Any) -> ManagedID3Values:
    metadata = inspect_media(path).metadata
    fields: dict[str, Any] = {
        "title": metadata.title,
        "artist": "; ".join(metadata.artists) or None,
        "album_artist": metadata.album_artist,
        "album": metadata.album,
        "track_number": metadata.track_number,
        "track_total": metadata.track_total,
        "disc_number": metadata.disc_number,
        "disc_total": metadata.disc_total,
        "date": metadata.date,
        "genre": metadata.genre,
        "composer": metadata.composer,
        "producer": metadata.producer,
        "publisher": metadata.publisher,
    }
    fields.update(changes)
    return ManagedID3Values(**fields)
