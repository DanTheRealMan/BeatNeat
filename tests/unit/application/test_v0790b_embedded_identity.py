"""0.7.90 (part B): research no longer repeats a tagger's identity the file's names contradict.

Example: five files carried tags Windows Media Center's
AcoustID tagging wrote with AcoustID and MusicBrainz ids ("01 Heel", a Sediment House song,
tagged as the Pimsleur lesson "French 2A Reading Lesson 16"; two "A' The Best" folk tracks
tagged Casual and Aimee Mann; "Sesame Street-Big Bird-Kermit Stoned" tagged The House of
Commons). Deep Research searched those tags and proposed the same identities at high recording
confidence (0.95 for the lesson). Now a proposal that only repeats such tags gets a recording
confidence of at most 0.70 and the marker "embedded tagger identity conflicts with the file and
folder names v1" (a Review hold on every Full Auto route), with evidence naming the conflict;
``research_embedded_identity_conflict=off`` keeps 0.7.89. Synthetic files only.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from mutagen.id3 import ID3, TALB, TIT2, TPE1, TXXX, UFID
from tests.unit.application.test_v0779_accuracy_engine import _proposal

from beatneat.application.deep_research_service import DeepResearchService
from beatneat.audio.release_identity import embedded_tagger_ids
from beatneat.audio.synthetic_media import write_mp2
from beatneat.automation import service as service_module
from beatneat.config import UserSettings
from beatneat.domain.embedded_identity import (
    CONFLICT_RECORDING_CONFIDENCE,
    EMBEDDED_IDENTITY_CONFLICT_MARKER,
    FileNameEvidence,
    identity_conflict,
    specific_folders,
)

IDS = ("AcoustID id", "MusicBrainz release id")


def test_the_production_files_conflict_with_their_tags() -> None:
    heel = identity_conflict(
        tag_title="French 2A Reading Lesson 16",
        tag_artist="Pimsleur",
        tag_album="French 2A",
        filename="01 Heel.mp3",
        folders=["Sediment House - Life, Love and the Pursuit of Poverty", "Unfiled"],
        ids=IDS,
    )
    assert heel is not None and heel.file_title == "Heel" and heel.file_act is None
    assert "Pimsleur - French 2A Reading Lesson 16" in heel.sentence(
        title="French 2A Reading Lesson 16", artist="Pimsleur"
    )
    sesame = identity_conflict(
        tag_title="Sally Put the Whammy",
        tag_artist="The House of Commons",
        tag_album=None,
        filename="Sesame Street-Big Bird-Kermit Stoned.mp3",
        folders=["Comedy"],
        ids=IDS,
    )
    assert sesame is not None and sesame.file_act == "Sesame Street"
    folk = identity_conflict(
        tag_title="Ghost World",
        tag_artist="Aimee Mann",
        tag_album="Bachelor No. 2",
        filename="06 Makfolk - Music of Spey.mp3",
        folders=["A' The Best"],
        ids=("AcoustID id",),
    )
    assert folk is not None and folk.file_act == "Makfolk"


def test_agreeing_names_generic_names_and_untagged_files_are_no_conflict() -> None:
    common = {"tag_title": "Real Title", "tag_artist": "The Act", "tag_album": "Album", "ids": IDS}
    assert identity_conflict(filename="03 Real Title.mp3", folders=["Album"], **common) is None
    assert identity_conflict(filename="The Act - Other.mp3", folders=[], **common) is None
    assert identity_conflict(filename="Track 03.mp3", folders=["Elsewhere"], **common) is None
    assert identity_conflict(filename="07.mp3", folders=["Elsewhere"], **common) is None
    # The act's folder (Artist/Album) agrees.
    assert identity_conflict(filename="01 Intro.mp3", folders=["Hits", "The Act"], **common) is None
    # Only generic folders: no evidence of another act.
    assert identity_conflict(filename="01 Intro.mp3", folders=["CD1", "Music"], **common) is None
    # No tagger's ids: the tags are not an automatic tagger's.
    assert (
        identity_conflict(
            filename="01 Heel.mp3", folders=["Sediment House"], **{**common, "ids": ()}
        )
        is None
    )
    assert specific_folders(["Music", "M-P", "_Blues", "CD 2", "1999", "Sediment House"]) == (
        "_Blues",
        "Sediment House",
    )
    assert FileNameEvidence.of("1-02 Artist - Song.mp3") == FileNameEvidence("Artist", "Song")


def _tagged(path: Path) -> Path:
    write_mp2(path, layer=3, tags={"title": "x"})
    tags: Any = ID3(path)
    tags.add(TIT2(encoding=3, text=["French 2A Reading Lesson 16"]))
    tags.add(TPE1(encoding=3, text=["Pimsleur"]))
    tags.add(TALB(encoding=3, text=["French 2A"]))
    tags.add(TXXX(encoding=3, desc="Acoustid Id", text=["0f3d3b3e-1111-4222-8333-444455556666"]))
    tags.add(
        TXXX(encoding=3, desc="MusicBrainz Album Id", text=["777546ec-0000-4000-8000-000000000001"])
    )
    tags.add(UFID(owner="http://musicbrainz.org", data=b"11111111-0000-4000-8000-000000000002"))
    tags.save(path, v2_version=3)
    return path


def test_the_tagger_ids_are_read_from_the_file(tmp_path: Path) -> None:
    source = _tagged(tmp_path / "Sediment House - Life" / "01 Heel.mp3")
    assert embedded_tagger_ids(source) == (
        "AcoustID id",
        "MusicBrainz recording id",
        "MusicBrainz release id",
    )
    plain = write_mp2(tmp_path / "plain.mp3", layer=3, tags={"title": "Plain"})
    assert embedded_tagger_ids(plain) == ()
    assert embedded_tagger_ids(tmp_path / "missing.mp3") == ()


def _service(setting: str = "review") -> DeepResearchService:
    service = DeepResearchService.__new__(DeepResearchService)
    service._embedded_identity_conflict = setting  # type: ignore[attr-defined]
    service._now = lambda: datetime(2026, 10, 30, tzinfo=UTC)  # type: ignore[attr-defined]
    service._progress_callback = None  # type: ignore[attr-defined]
    return service


def test_research_caps_and_marks_the_proposals_that_repeat_the_tags(tmp_path: Path) -> None:
    source = _tagged(
        tmp_path / "Unfiled" / "Sediment House - Life, Love and the Pursuit" / "01 Heel.mp3"
    )
    inventory = SimpleNamespace(
        path=source,
        filename=source.name,
        title="French 2A Reading Lesson 16",
        artist="Pimsleur",
        album="French 2A",
    )
    lesson = _proposal(
        "French 2A",
        "2004",
        artist="Pimsleur",
        title="French 2A Reading Lesson 16",
        confidence=0.95,
    )
    heel = _proposal("Life, Love and the Pursuit", "2002", artist="Sediment House", title="Heel")
    proposals, note = _service()._with_embedded_identity_conflict(
        cast(Any, inventory), (lesson, heel)
    )
    assert note is not None and "1 proposal repeats tags" in note
    capped, untouched = proposals
    assert capped.recording_confidence_score == CONFLICT_RECORDING_CONFIDENCE
    assert capped.confidence_score == CONFLICT_RECORDING_CONFIDENCE
    assert EMBEDDED_IDENTITY_CONFLICT_MARKER in capped.query_summary
    assert capped.evidence[-1].kind == "embedded_identity_conflict"
    assert capped.evidence[-1].supports is False
    assert untouched == heel
    off, off_note = _service("off")._with_embedded_identity_conflict(
        cast(Any, inventory), (lesson, heel)
    )
    assert off == (lesson, heel) and off_note is None
    # A file named like its tags has no conflict.
    named = replace_name(inventory, "01 French 2A Reading Lesson 16.mp3")
    assert _service()._with_embedded_identity_conflict(cast(Any, named), (lesson,)) == (
        (lesson,),
        None,
    )


def replace_name(inventory: Any, filename: str) -> Any:
    return SimpleNamespace(**{**vars(inventory), "filename": filename})


def test_the_marker_holds_full_auto_and_the_setting_defaults_to_review() -> None:
    assert UserSettings().research_embedded_identity_conflict == "review"
    assert EMBEDDED_IDENTITY_CONFLICT_MARKER in service_module._ALBUM_CHOICE_REVIEW_MARKERS
