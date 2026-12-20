"""v0.7.36: a byte-identical copy follows the reviewed values written to its twin.

Example: in a review of 1,000 copies byte-identical to a file whose reviewed metadata was
written, on fresh research 93 proposed something else (Sarah Vaughan "They Can't Take That Away
From Me" for *Images* where *Swingin' Easy* was written to the twin) and 19 got no candidate at
all (Green Day "Holiday" -> *American Idiot*). These tests exercise the twin lookup over a
synthetic transaction history: which writes count, which twin wins, which values are carried.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from beatneat.application.written_twin import (
    WRITTEN_TWIN_MARKER,
    WrittenTwinValues,
    candidate_follows_twin,
    decision_blocks_written_twin,
    research_policy_matches,
    written_twin_in_history,
    written_twin_proposal,
)
from beatneat.db.written_twin_repository import (
    ByteEvent,
    ByteState,
    CandidateFacts,
    DecisionFacts,
)
from beatneat.domain.identification import (
    WRITTEN_TWIN_COVER_EVIDENCE_KIND,
    WRITTEN_TWIN_EVIDENCE_KIND,
    WRITTEN_TWIN_PROVIDER,
    CandidateRecord,
    carries_exact_values,
)

_T0 = datetime(2026, 9, 30, 12, 0, tzinfo=UTC)
_COPY_SHA = "a" * 64
_COPY_SIZE = 4_000_000
_COPY_ID = 7
_TWIN_ID = 3

# The copy's current tags: the original bytes the twin had before its write.
_ORIGINAL = {
    "title": "They Can't Take That Away From Me",
    "artist": "Sarah Vaughan",
    "album": "Jazz Ballads",
    "album_artist": "Various Artists",
    "date": "1998",
    "genre": "Jazz",
    "composer": None,
    "producer": None,
    "publisher": None,
    "track_number": 4,
    "track_total": 18,
    "disc_number": 1,
    "disc_total": 1,
}
_WRITTEN = {
    **_ORIGINAL,
    "album": "Swingin' Easy",
    "album_artist": "Sarah Vaughan",
    "date": "1957",
    "track_number": 3,
    "track_total": 12,
    "composer": "George Gershwin",
}


@dataclass
class _Copy:
    id: int = _COPY_ID
    path: Path = Path("M:/Music/Copies/Sarah Vaughan - They Can't Take That Away From Me.mp3")
    size_bytes: int = _COPY_SIZE
    modified_time_ns: int = 1
    title: str | None = _ORIGINAL["title"]  # type: ignore[assignment]
    artist: str | None = _ORIGINAL["artist"]  # type: ignore[assignment]
    album: str | None = _ORIGINAL["album"]  # type: ignore[assignment]
    album_artist: str | None = _ORIGINAL["album_artist"]  # type: ignore[assignment]
    date: str | None = _ORIGINAL["date"]  # type: ignore[assignment]
    genre: str | None = _ORIGINAL["genre"]  # type: ignore[assignment]
    composer: str | None = None
    producer: str | None = None
    publisher: str | None = None
    track_number: int | None = 4
    track_total: int | None = 18
    disc_number: int | None = 1
    disc_total: int | None = 1


@dataclass
class _History:
    events: list[ByteEvent] = field(default_factory=list)
    decision_facts: dict[str, DecisionFacts] = field(default_factory=dict)
    candidates: dict[str, CandidateFacts] = field(default_factory=dict)
    paths: dict[int, str] = field(default_factory=dict)

    def events_from(self, size_bytes: int, sha256: str) -> tuple[ByteEvent, ...]:
        return tuple(
            sorted(
                (event for event in self.events if event.before.key == (size_bytes, sha256)),
                key=lambda event: (event.occurred_at, event.kind, event.order),
            )
        )

    def decisions(self, decision_ids: Iterable[str]) -> dict[str, DecisionFacts]:
        return {key: self.decision_facts[key] for key in decision_ids if key in self.decision_facts}

    def candidate(self, candidate_id: str) -> CandidateFacts | None:
        return self.candidates.get(candidate_id)

    def inventory_path(self, inventory_record_id: int) -> str | None:
        return self.paths.get(inventory_record_id)


def _state(sha: str, path: str = "M:/Music/Twin/twin.mp3", size: int = _COPY_SIZE) -> ByteState:
    return ByteState(size, sha, path)


def _decision(
    history: _History,
    decision_id: str,
    *,
    record: int = _TWIN_ID,
    origin: str = "manual",
    decision: str = "approved",
    candidate_id: str = "candidate-1",
    album: str | None = "Swingin' Easy",
    stamp: str | None = "deep-v12-earliest_album-primary_only-feat",
) -> None:
    history.decision_facts[decision_id] = DecisionFacts(
        id=decision_id,
        inventory_record_id=record,
        candidate_id=candidate_id,
        decision=decision,
        origin=origin,
        decided_at=_T0,
        reason=None,
    )
    history.candidates[candidate_id] = CandidateFacts(
        id=candidate_id,
        inventory_record_id=record,
        provider="musicbrainz-deep-research",
        provider_recording_id="recording-id",
        provider_release_id="release-id",
        release_group_id="release-group-id",
        album=album,
        edition=None,
        source_url="https://musicbrainz.org/release/release-id",
        scoring_policy_version=stamp,
    )


def _write(
    history: _History,
    *,
    before: str,
    after: str,
    when: datetime,
    record: int = _TWIN_ID,
    values: Mapping[str, Any] = _WRITTEN,
    decision_id: str = "decision-1",
    operation_id: str = "op-write",
    cover: Mapping[str, Any] | None = None,
    after_path: str = "M:/Music/Twin/Sarah Vaughan - They Can't Take That Away From Me.mp3",
) -> None:
    history.events.append(
        ByteEvent(
            kind="metadata",
            operation_id=operation_id,
            occurred_at=when,
            order=len(history.events),
            inventory_record_id=record,
            before=_state(before),
            after=_state(after, after_path),
            decision_id=decision_id,
            candidate_id=None,
            managed_values=dict(values),
            cover=cover,
        )
    )


def _artwork(
    history: _History,
    *,
    before: str,
    after: str,
    when: datetime,
    cover: Mapping[str, Any],
    record: int = _TWIN_ID,
) -> None:
    history.events.append(
        ByteEvent(
            kind="artwork",
            operation_id=f"art-{len(history.events)}",
            occurred_at=when,
            order=len(history.events),
            inventory_record_id=record,
            before=_state(before),
            after=_state(after),
            decision_id=None,
            candidate_id=None,
            cover=cover,
        )
    )


def _repair(history: _History, *, before: str, after: str, when: datetime) -> None:
    history.events.append(
        ByteEvent(
            kind="repair",
            operation_id=f"repair-{len(history.events)}",
            occurred_at=when,
            order=0,
            inventory_record_id=_TWIN_ID,
            before=_state(before),
            after=_state(after),
            decision_id=None,
            candidate_id=None,
        )
    )


_CAA_COVER = {
    "provider_key": "coverartarchive",
    "provider_name": "Cover Art Archive",
    "candidate_id": "8094800915",
    "final_url": (
        "https://coverartarchive.org/release/f953e75a-83b2-3e70-8454-40f546b04a52/8094800915.jpg"
    ),
    "payload_sha256": "c" * 64,
}


def _find(history: _History, copy: _Copy | None = None) -> Any:
    return written_twin_in_history(history, copy or _Copy(), (_COPY_SIZE, _COPY_SHA))


def test_a_copy_follows_the_values_written_to_its_twin() -> None:
    history = _History(paths={_TWIN_ID: "M:/Music/Twin/Sarah Vaughan - Swingin.mp3"})
    _decision(history, "decision-1")
    _write(history, before=_COPY_SHA, after="b" * 64, when=_T0)

    twin = _find(history)

    assert twin is not None
    assert twin.path == "M:/Music/Twin/Sarah Vaughan - Swingin.mp3"
    assert twin.inventory_record_id == _TWIN_ID
    assert twin.operation_id == "op-write"
    assert twin.decision_origin == "manual"
    assert twin.values.album == "Swingin' Easy"
    assert twin.values.date == "1957"
    assert (twin.values.track_number, twin.values.track_total) == (3, 12)
    assert twin.values.composer == "George Gershwin"
    assert twin.cover is None and twin.cover_replaced is False
    assert twin.release is not None and twin.release.provider_release_id == "release-id"
    assert "Byte-identical to" in twin.summary
    assert "written on 2026-09-30 (approved in Review)" in twin.summary
    assert WRITTEN_TWIN_MARKER in twin.summary


def test_no_twin_without_a_write_from_the_copys_bytes() -> None:
    history = _History()
    _decision(history, "decision-1")
    _write(history, before="d" * 64, after="b" * 64, when=_T0)

    assert _find(history) is None


def test_the_copys_own_writes_are_not_a_twin() -> None:
    history = _History()
    _decision(history, "decision-1", record=_COPY_ID)
    _write(history, before=_COPY_SHA, after="b" * 64, when=_T0, record=_COPY_ID)

    assert _find(history) is None


def test_a_twin_without_a_metadata_write_is_no_twin() -> None:
    history = _History()
    _artwork(history, before=_COPY_SHA, after="b" * 64, when=_T0, cover=_CAA_COVER)

    assert _find(history) is None


def test_a_twin_whose_write_kept_every_value_is_ignored() -> None:
    history = _History()
    _decision(history, "decision-1")
    # "Keep Current" for every field with only a rename: nothing to carry.
    _write(history, before=_COPY_SHA, after="b" * 64, when=_T0, values=_ORIGINAL)

    assert _find(history) is None


def test_a_capitalisation_alone_is_no_change_but_a_spelling_is() -> None:
    # Case alone is no change anywhere in the tool (Review shows "No Changes").
    history = _History()
    _decision(history, "decision-1")
    _write(
        history,
        before=_COPY_SHA,
        after="b" * 64,
        when=_T0,
        values={**_ORIGINAL, "title": "They Can't Take That Away from Me"},
    )
    assert _find(history) is None

    history = _History()
    _decision(history, "decision-1")
    _write(
        history,
        before=_COPY_SHA,
        after="b" * 64,
        when=_T0,
        values={**_ORIGINAL, "title": "They Cant Take That Away From Me"},
    )
    twin = _find(history)
    assert twin is not None and twin.values.title == "They Cant Take That Away From Me"


@pytest.mark.parametrize(
    ("decision", "record"),
    [("kept_unresolved", _TWIN_ID), ("approved", 99)],
)
def test_a_write_without_an_approval_of_the_twin_is_ignored(decision: str, record: int) -> None:
    history = _History()
    _decision(history, "decision-1", decision=decision, record=record)
    _write(history, before=_COPY_SHA, after="b" * 64, when=_T0)

    assert _find(history) is None


def test_the_latest_write_of_the_twin_is_carried() -> None:
    history = _History()
    _decision(history, "decision-1", album="Images")
    _decision(history, "decision-2", candidate_id="candidate-2")
    _write(
        history,
        before=_COPY_SHA,
        after="b" * 64,
        when=_T0,
        values={**_WRITTEN, "album": "Images", "date": "1954"},
    )
    # The reviewer later rewrote the twin: the copy follows what the twin carries now.
    _write(
        history,
        before="b" * 64,
        after="e" * 64,
        when=_T0 + timedelta(hours=2),
        decision_id="decision-2",
        operation_id="op-rewrite",
    )

    twin = _find(history)

    assert twin is not None
    assert twin.operation_id == "op-rewrite"
    assert twin.values.album == "Swingin' Easy"


def test_a_write_from_the_twins_cover_and_repair_bytes_is_followed() -> None:
    # The twin's truncated final frame was trimmed and its cover replaced before its tags were
    # written; the copy still has the original bytes of the twin.
    history = _History()
    _decision(history, "decision-1")
    _repair(history, before=_COPY_SHA, after="1" * 64, when=_T0)
    _artwork(history, before="1" * 64, after="2" * 64, when=_T0, cover=_CAA_COVER)
    _write(history, before="2" * 64, after="3" * 64, when=_T0 + timedelta(seconds=5))

    twin = _find(history)

    assert twin is not None
    assert twin.values.album == "Swingin' Easy"
    assert twin.cover_replaced is True
    assert twin.cover is not None
    assert twin.cover.choice() == {
        "provider_key": "coverartarchive",
        "image_id": 8094800915,
        "image_url": _CAA_COVER["final_url"],
        "sha256": "c" * 64,
    }


def test_a_cover_written_with_the_tags_or_after_them_is_carried() -> None:
    history = _History()
    _decision(history, "decision-1")
    _write(history, before=_COPY_SHA, after="b" * 64, when=_T0, cover=_CAA_COVER)
    deezer = {
        "provider_key": "deezer",
        "provider_name": "Deezer album",
        "candidate_id": "332309",
        "final_url": "https://cdn-images.dzcdn.net/images/cover/f28749141f4636/1000x1000.jpg",
        "payload_sha256": "d" * 64,
    }
    _artwork(
        history, before="b" * 64, after="f" * 64, when=_T0 + timedelta(minutes=1), cover=deezer
    )

    twin = _find(history)

    assert twin is not None and twin.cover is not None
    assert twin.cover.provider_key == "deezer"
    assert twin.cover.image_id == 332309


def test_a_plex_cover_of_the_twin_is_not_carried_and_says_why() -> None:
    history = _History()
    _decision(history, "decision-1")
    plex = {
        "provider_key": "plex",
        "provider_name": "Plex",
        "candidate_id": "35913737806177649",
        "final_url": "plexart:///L2xpYnJhcnkv",
        "payload_sha256": "e" * 64,
    }
    _write(history, before=_COPY_SHA, after="b" * 64, when=_T0, cover=plex)

    twin = _find(history)

    assert twin is not None
    assert twin.cover is None and twin.cover_replaced is True
    assert twin.cover_note is not None and "never embeds unattended" in twin.cover_note


def test_the_most_recently_written_twin_wins() -> None:
    history = _History(paths={_TWIN_ID: "M:/twin-a.mp3", 4: "M:/twin-b.mp3"})
    _decision(history, "decision-a")
    _decision(history, "decision-b", record=4, candidate_id="candidate-b")
    _write(
        history,
        before=_COPY_SHA,
        after="b" * 64,
        when=_T0,
        decision_id="decision-a",
        operation_id="op-a",
        values={**_WRITTEN, "album": "Images"},
    )
    _write(
        history,
        before=_COPY_SHA,
        after="c" * 64,
        when=_T0 + timedelta(days=1),
        record=4,
        decision_id="decision-b",
        operation_id="op-b",
    )

    twin = _find(history)

    assert twin is not None
    assert twin.path == "M:/twin-b.mp3"
    assert twin.values.album == "Swingin' Easy"


def test_an_identity_only_write_keeps_no_release_identity() -> None:
    # Full Auto's identity route wrote the title and kept the file's album: the researched
    # release is not the written one, so its identifiers are not carried.
    history = _History()
    _decision(history, "decision-1", origin="full_auto", album="Swingin' Easy")
    _write(
        history,
        before=_COPY_SHA,
        after="b" * 64,
        when=_T0,
        values={**_ORIGINAL, "artist": "Sarah Vaughan and Her Trio"},
    )

    twin = _find(history)

    assert twin is not None
    assert twin.release is None
    assert twin.decision_origin == "full_auto"
    assert "approved by Full Auto" in twin.summary


def test_a_looping_history_terminates() -> None:
    history = _History()
    _decision(history, "decision-1")
    _write(history, before=_COPY_SHA, after="b" * 64, when=_T0)
    _artwork(history, before="b" * 64, after=_COPY_SHA, when=_T0 + timedelta(1), cover=_CAA_COVER)

    assert _find(history) is not None


def test_the_proposal_is_exactly_the_written_values_with_its_evidence() -> None:
    history = _History(paths={_TWIN_ID: "M:/twin.mp3"})
    _decision(history, "decision-1")
    _write(history, before=_COPY_SHA, after="b" * 64, when=_T0, cover=_CAA_COVER)
    twin = _find(history)
    assert twin is not None

    proposal = written_twin_proposal(twin, retrieved_at=_T0)

    assert proposal.provider == WRITTEN_TWIN_PROVIDER
    assert (proposal.title, proposal.artist, proposal.album) == (
        _WRITTEN["title"],
        _WRITTEN["artist"],
        "Swingin' Easy",
    )
    assert proposal.album_artist == "Sarah Vaughan"
    assert proposal.release_date == proposal.original_release_date == "1957"
    assert (proposal.release_track_number, proposal.release_track_total) == (3, 12)
    assert (proposal.release_disc_number, proposal.release_disc_total) == (1, 1)
    assert proposal.composer == "George Gershwin"
    assert proposal.confidence_score == proposal.release_confidence_score == 1.0
    assert proposal.provider_release_id == "release-id"
    assert proposal.query_summary == twin.summary
    kinds = [item.kind for item in proposal.evidence]
    assert kinds == [WRITTEN_TWIN_EVIDENCE_KIND, WRITTEN_TWIN_COVER_EVIDENCE_KIND]
    assert 'Byte-identical to "M:/twin.mp3"' in proposal.evidence[0].summary
    assert "op-write" in proposal.evidence[0].summary
    assert proposal.evidence[1].supports is True
    assert proposal.evidence[1].source_url == _CAA_COVER["final_url"]

    record = CandidateRecord(
        id="candidate",
        inventory_record_id=_COPY_ID,
        provider=proposal.provider,
        provider_recording_id=None,
        provider_release_id=None,
        title=proposal.title,
        artist=proposal.artist,
        album=proposal.album,
        release_group_id=None,
        release_date=proposal.release_date,
        original_release_date=proposal.original_release_date,
        edition=None,
        source_url=None,
        confidence_score=1.0,
        recording_confidence_score=1.0,
        release_confidence_score=1.0,
        rank=1,
        status="proposed",
        query_summary=proposal.query_summary,
        retrieved_at=_T0,
        genre=proposal.genre,
        composer=proposal.composer,
        producer=proposal.producer,
        publisher=proposal.publisher,
        release_track_number=proposal.release_track_number,
        release_track_total=proposal.release_track_total,
        release_disc_number=proposal.release_disc_number,
        release_disc_total=proposal.release_disc_total,
        album_artist=proposal.album_artist,
    )
    assert candidate_follows_twin(record, twin) is True
    from dataclasses import replace

    assert candidate_follows_twin(replace(record, album="Images"), twin) is False
    assert candidate_follows_twin(replace(record, provider="manual-values"), twin) is False


def test_the_twin_values_compare_visibly_and_ignore_unwritten_credits() -> None:
    values = WrittenTwinValues.from_managed({**_ORIGINAL, "composer": None})
    assert values is not None
    assert values.changes(_Copy()) is False
    assert values.changes(_Copy(composer="Somebody")) is False  # composer None keeps the frame
    assert values.changes(_Copy(title="they can't take that away from me")) is False
    assert values.changes(_Copy(title="They Cant Take That Away From Me")) is True
    assert values.changes(_Copy(track_number=5)) is True
    assert WrittenTwinValues.from_managed({**_ORIGINAL, "title": None}) is None


@pytest.mark.parametrize(
    ("stamp", "album", "featured", "join", "expected"),
    [
        (
            "deep-v12-earliest_album-primary_only-feat",
            "earliest_album",
            "primary_only",
            "feat.",
            True,
        ),
        (
            "conservative-v4-earliest_album-primary_only-feat",
            "earliest_album",
            "primary_only",
            "feat.",
            True,
        ),
        (
            "deep-v12-earliest_album-primary_only-feat",
            "prefer_user_edition",
            "primary_only",
            "feat.",
            True,
        ),
        (
            "deep-v12-earliest_album-primary_only-feat",
            "earliest_album",
            "include_featured",
            "feat.",
            False,
        ),
        (
            "deep-v12-earliest_album-primary_only-feat",
            "earliest_release",
            "primary_only",
            "feat.",
            False,
        ),
        (
            "deep-v12-earliest_album-primary_only-feat",
            "earliest_album",
            "primary_only",
            "ft.",
            False,
        ),
        ("conservative-v2-earliest_album", "earliest_album", "primary_only", "feat.", False),
        (None, "earliest_album", "primary_only", "feat.", False),
    ],
)
def test_research_policy_stamps_name_the_album_and_credit_policies(
    stamp: str | None, album: str, featured: str, join: str, expected: bool
) -> None:
    assert (
        research_policy_matches(
            stamp,
            original_album_policy=album,
            featured_artist_policy=featured,
            featured_artist_join_style=join,
        )
        is expected
    )


@dataclass
class _Decision:
    origin: str
    decision: str


@pytest.mark.parametrize(
    ("decision", "blocks"),
    [
        (None, False),
        (_Decision("full_auto", "approved"), False),
        (_Decision("manual", "approved"), True),
        (_Decision("manual", "kept_unresolved"), True),
        (_Decision("full_auto", "kept_unresolved"), True),
    ],
)
def test_the_copys_own_manual_decision_or_keep_wins(
    decision: _Decision | None, blocks: bool
) -> None:
    assert decision_blocks_written_twin(decision) is blocks


def test_written_twin_values_are_exact_values() -> None:
    assert carries_exact_values(WRITTEN_TWIN_PROVIDER) is True
    assert carries_exact_values("manual-values") is True
    assert carries_exact_values("musicbrainz-deep-research") is False
