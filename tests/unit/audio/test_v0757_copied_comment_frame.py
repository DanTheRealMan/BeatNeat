"""0.7.57: the writer removes a comment frame an earlier write copied from the ID3v1 trailer.

Until 0.7.56 every write loaded the tag with Mutagen's ``load_v1`` merge, which adds the trailer's
comment as a frame ``COMM:ID3v1 Comment:eng``, and saved it. ``ManagedID3Values
.remove_copied_v1_comment`` removes exactly that frame, only with exactly its planned value and
only while the trailer the written file keeps holds the same comment; the preservation invariant
allows exactly that removal and nothing else. Synthetic fixtures only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest
from mutagen.id3 import COMM, ID3, TXXX

from beatneat.application import uat_seed
from beatneat.application.mutation_plan import (
    SourceIdentity as Identity,
)
from beatneat.application.mutation_plan import (
    build_mutation_manifest,
    deserialize_mutation_manifest,
    serialize_mutation_manifest,
)
from beatneat.audio import tag_preservation
from beatneat.audio.id3_reader import read_id3_metadata
from beatneat.audio.id3_writer import (
    COPIED_V1_COMMENT_FIELD,
    COPIED_V1_COMMENT_KEY,
    ExactCredits,
    ExactValueError,
    ManagedID3Values,
    copied_v1_comment_refusal,
    merged_v1_comment,
    rehearse_id3_write,
    stage_id3_copy,
)
from beatneat.audio.tag_preservation import TagItem, TagSnapshot, WriteScope

COMMENT = "Ripped by EAC 0.99 pb5"


def _set_v1_comment(path: Path, comment: bytes) -> None:
    ID3(path).save(path, v1=2)
    data = bytearray(path.read_bytes())
    start = len(data) - 128 + 97
    data[start : start + 28] = comment.ljust(28, b"\x00")
    path.write_bytes(bytes(data))


def _copied_frame(path: Path, value: str = COMMENT) -> None:
    """Store ``value`` as the frame an old write saved (Mutagen's merge, then a save)."""

    tags = ID3(path, translate=False, load_v1=False)
    tags.add(cast(Any, COMM)(encoding=0, lang="eng", desc="ID3v1 Comment", text=[value]))
    tags.add(cast(Any, COMM)(encoding=3, lang="eng", desc="Other", text=["kept"]))
    tags.add(cast(Any, TXXX)(encoding=3, desc="KEEP", text=["kept"]))
    tags.save(path, v1=1, v2_version=3)


def _mp3(tmp_path: Path, *, trailer: bytes | None = COMMENT.encode(), frame: bool = True) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "song.mp3"
    uat_seed._SYNTHETIC_WRITERS["mp3"](path)
    if frame:
        _copied_frame(path)
    if trailer is not None:
        # After the frame: a save rebuilds the trailer from the ID3v2 tag (comment empty).
        _set_v1_comment(path, trailer)
    return path


def _values(path: Path, *, remove: str | None = COMMENT, restore: str | None = None) -> Any:
    metadata = read_id3_metadata(path)
    return ManagedID3Values(
        title=metadata.title,
        artist="; ".join(metadata.artists) or None,
        album_artist=metadata.album_artist,
        album=metadata.album,
        track_number=metadata.track_number,
        track_total=metadata.track_total,
        disc_number=metadata.disc_number,
        disc_total=metadata.disc_total,
        date=metadata.date,
        genre=metadata.genre,
        exact_credits=None if restore is None else ExactCredits(id3v1_comment=restore),
        remove_copied_v1_comment=remove,
    )


def _frames(path: Path) -> dict[str, list[str]]:
    tags = ID3(path, translate=False, load_v1=False)
    return {
        str(key): [str(text) for text in frame.text]
        for key, frame in tags.items()
        if str(key).startswith(("COMM", "TXXX"))
    }


def _trailer(path: Path) -> str | None:
    return merged_v1_comment(tag_preservation.id3v1_comment(path))


def test_mutagens_reading_of_a_trailer_comment() -> None:
    assert merged_v1_comment(COMMENT.encode().ljust(28, b"\x00")) == COMMENT
    assert merged_v1_comment(b"  padded  \x00\x00junk") == "padded"
    assert merged_v1_comment(b"\x00" * 30) is None
    assert merged_v1_comment(None) is None
    assert copied_v1_comment_refusal(COMMENT) is None
    assert copied_v1_comment_refusal(" padded") == "copied_comment_not_a_trailer_comment"
    assert copied_v1_comment_refusal("x" * 31) == "copied_comment_not_a_trailer_comment"
    assert copied_v1_comment_refusal("snow ☃") == "copied_comment_not_a_trailer_comment"
    with pytest.raises(ValueError, match="copied ID3v1 comment"):
        ManagedID3Values(
            title="t",
            artist="a",
            album_artist=None,
            album=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            date=None,
            genre=None,
            remove_copied_v1_comment="",
        )


def test_the_staged_copy_loses_only_the_copied_frame(tmp_path: Path) -> None:
    source = _mp3(tmp_path)
    before = _frames(source)
    assert before[COPIED_V1_COMMENT_KEY] == [COMMENT]
    staged = tmp_path / ".song.stage.mp3"

    assert rehearse_id3_write(source, _values(source)) is True
    stage_id3_copy(source, staged, _values(source))

    after = _frames(staged)
    assert COPIED_V1_COMMENT_KEY not in after
    assert {key: value for key, value in before.items() if key != COPIED_V1_COMMENT_KEY} == after
    assert _trailer(staged) == COMMENT


def test_a_changed_frame_or_a_trailer_without_the_comment_refuses(tmp_path: Path) -> None:
    source = _mp3(tmp_path)
    for values, reason in (
        (_values(source, remove="Another comment"), "copied_comment_frame_changed"),
    ):
        with pytest.raises(ExactValueError) as refused:
            stage_id3_copy(source, tmp_path / ".a.mp3", values)
        assert (refused.value.field, refused.value.reason) == (COPIED_V1_COMMENT_FIELD, reason)
        with pytest.raises(ExactValueError):
            rehearse_id3_write(source, values)
    emptied = _mp3(tmp_path / "emptied", trailer=b"")
    with pytest.raises(ExactValueError) as refused:
        stage_id3_copy(emptied, tmp_path / ".b.mp3", _values(emptied))
    assert refused.value.reason == "copied_comment_not_in_trailer"
    assert not (tmp_path / ".b.mp3").exists()
    no_trailer = _mp3(tmp_path / "none", trailer=None)
    with pytest.raises(ExactValueError) as refused:
        rehearse_id3_write(no_trailer, _values(no_trailer))
    assert refused.value.reason == "copied_comment_not_in_trailer"


def test_an_emptied_trailer_comment_is_restored_by_the_same_write(tmp_path: Path) -> None:
    source = _mp3(tmp_path, trailer=b"")
    assert _trailer(source) is None
    staged = tmp_path / ".song.stage.mp3"
    values = _values(source, restore=COMMENT)

    assert rehearse_id3_write(source, values) is True
    stage_id3_copy(source, staged, values)

    assert COPIED_V1_COMMENT_KEY not in _frames(staged)
    assert _trailer(staged) == COMMENT


def test_the_invariant_allows_exactly_the_planned_removal() -> None:
    key, value = tag_preservation.copied_v1_comment_item(COMMENT)
    assert key == f"ID3:{COPIED_V1_COMMENT_KEY}"
    scope = WriteScope(frozenset(), removals=frozenset({(key, value)}))
    other = TagItem("ID3:COMM:Other:eng", '{"text":["kept"]}')
    before = TagSnapshot("id3", (TagItem(key, value), other))

    assert tag_preservation.compare(before, TagSnapshot("id3", (other,)), scope) == ()
    # Another value removed, the frame kept, or another frame dropped: still a difference.
    changed = TagSnapshot("id3", (TagItem(key, value.replace("pb5", "pb6")), other))
    assert tag_preservation.compare(changed, TagSnapshot("id3", (other,)), scope)
    assert tag_preservation.compare(before, before, scope) == ()
    assert tag_preservation.compare(before, TagSnapshot("id3", ()), scope)
    unplanned = WriteScope(frozenset())
    assert tag_preservation.compare(before, TagSnapshot("id3", (other,)), unplanned)


def test_manifests_carry_the_removal_and_others_keep_their_documents(tmp_path: Path) -> None:
    source = tmp_path / "library" / "song.mp3"
    source.parent.mkdir()
    source.write_bytes(b"x")
    identity = Identity(
        path=source.resolve(), size_bytes=1, modified_time_ns=1, sha256_hex="0" * 64
    )
    plain = _values_for_manifest(remove=None)
    removal = _values_for_manifest(remove=COMMENT)
    manifests = [
        build_mutation_manifest(
            decision_id=f"decision-{index}",
            source=identity,
            managed_values=values,
            library_root=source.parent.resolve(),
            target_relative_path=__import__("pathlib").PureWindowsPath("song.mp3"),
            backup_root=(tmp_path / "backups").resolve(),
        )
        for index, values in enumerate((plain, removal))
    ]
    plain_document = serialize_mutation_manifest(manifests[0])
    assert "remove_copied_v1_comment" not in plain_document
    document = serialize_mutation_manifest(manifests[1])
    assert '"remove_copied_v1_comment":"Ripped by EAC 0.99 pb5"' in document
    assert deserialize_mutation_manifest(document) == manifests[1]
    assert deserialize_mutation_manifest(plain_document) == manifests[0]


def _values_for_manifest(*, remove: str | None) -> ManagedID3Values:
    return ManagedID3Values(
        title="t",
        artist="a",
        album_artist=None,
        album=None,
        track_number=None,
        track_total=None,
        disc_number=None,
        disc_total=None,
        date=None,
        genre=None,
        remove_copied_v1_comment=remove,
    )
