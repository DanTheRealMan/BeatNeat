"""The rename journal stores a large Rename in a short form and loses nothing (0.9.2)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from beatneat.application import filename_rename as renames
from beatneat.application.mutation_plan import CompanionMove, PathIdentity, SourceIdentity
from beatneat.db import filename_evidence as evidence
from beatneat.db.filename_rename_repository import validate_filename_playlist_evidence

ROOT = Path.cwd().anchor + "Media Server Share/Multimedia/Music Library With A Long Folder Name"
OPERATION = "0123456789abcdef" * 2


def _identity[T: PathIdentity](kind: type[T], path: str, number: int) -> T:
    digest = hashlib.sha256(str(number).encode()).hexdigest()
    return kind(Path(path), 9_000_000 + number, 1_700_000_000_123_456_789 + number, digest)


def _payload(
    songs: int, name_length: int = 60, *, albums: int = 1, lyrics: bool = False
) -> tuple[renames.FilenameRenamePlan, dict[str, object]]:
    members = []
    for number in range(songs):
        old = f"{number:03d} {'Harbour Song ' * 20}"[:name_length].strip()
        new = f"01-{number:03d} - {'Harbour Song ' * 20}"[:name_length].strip()
        if number % 7 == 3:
            new = old  # some songs keep their names
        source = f"{ROOT}/The Alders/Coastlines Number {number % albums}"
        companions = []
        if lyrics:
            words = _identity(PathIdentity, f"{source}/{old}.lrc", number + 1000)
            companions.append(CompanionMove(words, Path(f"{source} (1969)/{new}.lrc")))
        if number == songs - 1:
            cover = _identity(PathIdentity, f"{source}/cover.jpg", 5000)
            companions.append(CompanionMove(cover, Path(f"{source} (1969)/cover.jpg"), True, True))
        members.append(
            renames.FilenameRenameMember(
                _identity(SourceIdentity, f"{source}/{old}.mp3", number),
                Path(f"{source} (1969)/{new}.mp3"),
                Path(ROOT),
                tuple(companions),
            )
        )
    backup = Path(Path.cwd().anchor + "Backups/BeatNeat")
    template = "{album_artist}/{album}< ({year})>/{disc_track} - {title}.mp3"
    plan = renames.FilenameRenamePlan(
        renames._calculate_plan_id(
            naming_template=template,
            include_disc_when_single=True,
            backup_root=backup,
            members=tuple(members),
            playlist_edits=(),
        ),
        template,
        True,
        backup,
        tuple(members),
    )
    return plan, renames._event_payload(
        plan, *renames._backup_paths(plan, OPERATION), fields_set=True
    )


def test_a_usual_rename_is_stored_as_before() -> None:
    _plan, payload = _payload(40)
    expected = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    assert evidence.stored(payload) == expected
    assert evidence.unpacked(payload) is payload


@pytest.mark.parametrize(
    ("name_length", "albums", "lyrics"),
    ((60, 1, False), (100, 1, False), (170, 1, False), (60, 64, False), (60, 256, False),
     (60, 1, True)),
)  # fmt: skip
def test_256_songs_fit_and_nothing_is_lost(name_length: int, albums: int, lyrics: bool) -> None:
    plan, payload = _payload(256, name_length, albums=albums, lyrics=lyrics)
    document = evidence.stored(payload)
    assert len(document) <= evidence.EVIDENCE_LIMIT
    stored = json.loads(document)
    # What the database checks itself.
    assert stored["plan_id"] == plan.plan_id
    short = json.loads(stored["plan_document"])
    assert len(short["members"]) == stored["member_count"] == 256
    # Every path, size, time, checksum and backup comes back as it was.
    assert evidence.unpacked(stored) == payload
    assert renames._deserialize_plan(evidence.unpacked_plan(stored["plan_document"])) == plan
    # Each event of the transaction, and its Undo, has the very same text.
    assert evidence.stored(dict(payload)) == document
    later = json.loads(evidence.stored({**payload, "member_index": 255}))
    assert later.pop("member_index") == 255
    assert later == stored


def test_too_much_is_refused_and_never_cut() -> None:
    _plan, payload = _payload(256, 170, lyrics=True)
    with pytest.raises(evidence.EvidenceTooLargeError):
        evidence.stored(payload)


def test_a_playlist_checkpoint_counts_the_form_that_the_event_stores() -> None:
    """The Rename gives the check the usual form, and the database the stored one."""

    _plan, payload = _payload(256)
    document = str(payload["plan_document"])
    assert len(document) > evidence.EVIDENCE_LIMIT and evidence.plan_fits(document)
    short = json.loads(evidence.stored(payload))["plan_document"]
    assert short != document and evidence.plan_fits(short)
    _plan, payload = _payload(256, 170, lyrics=True)
    document = str(payload["plan_document"])
    assert not evidence.plan_fits(document)
    with pytest.raises(ValueError, match="bounded plan"):
        validate_filename_playlist_evidence(OPERATION, "filename_apply", "READY", document, "{}")


def test_evidence_that_the_short_form_would_change_is_not_stored() -> None:
    _plan, payload = _payload(256)
    document = json.loads(str(payload["plan_document"]))
    document["members"][7]["note"] = "a fact the short form does not know"
    payload["plan_document"] = json.dumps(
        document, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    )
    with pytest.raises(ValueError, match="no short form"):
        evidence.stored(payload)
