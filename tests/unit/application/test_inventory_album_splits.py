"""Compare supplied Library evidence without opening a file, database or server."""

from dataclasses import replace
from pathlib import Path

import pytest

from beatneat.application.inventory_album_splits import inventory_album_split
from beatneat.db.repositories import InventoryRecord
from beatneat.domain.album_details import MAX_ALBUM_DETAIL_SONGS
from beatneat.domain.library import CURRENT_METADATA_INSPECTION_VERSION
from beatneat.domain.pipeline import (
    FingerprintState,
    IdentificationState,
    MetadataState,
    ProviderLookupState,
    ReviewState,
)
from beatneat.domain.track_list import TrackReference


def _record(number: int) -> InventoryRecord:
    path = Path("synthetic") / f"{number}.mp3"
    return InventoryRecord(
        id=number,
        path=path,
        filename=path.name,
        size_bytes=100,
        modified_time_ns=1,
        status="ok",
        error_message=None,
        metadata_inspection_version=CURRENT_METADATA_INSPECTION_VERSION,
        title=f"Song {number}",
        artist=f"Singer {number}",
        album="Seasons",
        album_artist="A; B",
        track_number=number,
        track_total=None,
        disc_number=None,
        disc_total=None,
        year=2001,
        date="2001-01-01",
        genre=None,
        composer=None,
        producer=None,
        publisher=None,
        artwork_count=0,
        duration_seconds=None,
        bitrate=None,
        sample_rate=None,
        channels=None,
        audio_integrity_state="not_checked",
        audio_integrity_summary=None,
        audio_integrity_findings=None,
        audio_integrity_version=None,
        audio_integrity_checked_at=None,
        metadata_state=MetadataState.READ,
        fingerprint_state=FingerprintState.NOT_STARTED,
        fingerprint=None,
        current_fingerprint_id=None,
        fingerprint_duration_seconds=None,
        fingerprinted_at=None,
        provider_lookup_state=ProviderLookupState.NOT_STARTED,
        identification_state=IdentificationState.NOT_STARTED,
        confidence_score=None,
        review_state=ReviewState.NOT_READY,
        unresolved_reason=None,
        candidate_count=0,
        identified_at=None,
    )


def _ref(number: int) -> TrackReference:
    return TrackReference(inventory_id=number, path=str(_record(number).path))


def test_only_selected_inventory_rows_can_disagree() -> None:
    records = {1: _record(1), 2: _record(2), 3: replace(_record(3), album="Other")}
    found = inventory_album_split([_ref(2), _ref(1)], records)
    assert found.agreements == ("album", "album_artist", "date")
    assert [field.name for field in found.fields] == ["album", "album_artist", "date"]
    album, credits, _ = found.fields
    assert album.groups[0].inventory_ids == (1, 2)
    assert credits.groups[0].value == ("A; B",)


def test_agreements_are_separate_from_date_conflicts() -> None:
    records = {1: _record(1), 2: replace(_record(2), date="2002")}
    refs = [_ref(1), _ref(2)]
    found = inventory_album_split(refs, records)
    assert found.agreements == ("album", "album_artist")
    assert found.fields[2].conflicting


@pytest.mark.parametrize("status", ["no_tags", "no_id3"])
def test_no_tags_is_a_read_not_a_failure_or_agreement(status: str) -> None:
    empty = replace(_record(2), status=status, album=None, album_artist=None, date=None)
    found = inventory_album_split([_ref(1), _ref(2)], {1: _record(1), 2: empty})
    assert found.agreements == ()
    # No fallback to the song artist or the separate year.
    for field in found.fields:
        assert not field.unreadable
        assert field.missing == (2,)


def test_contradictory_no_tags_row_cannot_supply_stale_values() -> None:
    records = {1: _record(1), 2: replace(_record(2), status="no_tags")}
    found = inventory_album_split([_ref(1), _ref(2)], records)
    assert not found.agreements
    for field in found.fields:
        assert field.unreadable == (2,)


def test_inspection_currency_depends_on_the_format() -> None:
    old = replace(_record(1), metadata_inspection_version=4)
    wav = replace(_record(2), metadata_inspection_version=4, path=Path("synthetic/2.wav"))
    found = inventory_album_split(
        [_ref(1), TrackReference(inventory_id=2, path=str(wav.path))], {1: old, 2: wav}
    )
    assert found.stale == (2,)
    assert found.fields[0].groups[0].inventory_ids == (1,)
    assert not found.agreements


def test_missing_failed_and_outdated_records_cannot_hide_in_an_agreement() -> None:
    records = {
        1: _record(1),
        2: replace(_record(2), metadata_state=MetadataState.FAILED),
        3: replace(_record(3), status="unavailable"),
        4: replace(_record(4), metadata_inspection_version=None),
        5: replace(_record(5), metadata_state=MetadataState.PENDING),
    }
    refs = [_ref(i) for i in range(6, 0, -1)]
    found = inventory_album_split(refs, records)
    assert found.absent == (6,)
    assert found.stale == (4,)
    assert not found.agreements
    for field in found.fields:
        assert field.unreadable == (2, 3, 5)
        assert not field.missing
        assert field.groups[0].inventory_ids == (1,)


def test_never_bind_another_song_or_path_spelling() -> None:
    records = {1: _record(1), 2: _record(3), 3: replace(_record(3), path=Path("SYNTHETIC/3.mp3"))}
    found = inventory_album_split([_ref(i) for i in records], records)
    assert found.stale == (2, 3)
    assert not found.agreements
    assert found.fields[0].groups[0].inventory_ids == (1,)


@pytest.mark.parametrize(
    "refs",
    [
        [],
        [_ref(1)],
        [_ref(1), _ref(1)],
        [_ref(1), TrackReference(inventory_id=2, path=_ref(1).path)],
        [_ref(i + 1) for i in range(MAX_ALBUM_DETAIL_SONGS + 1)],
    ],
)
def test_require_a_bounded_distinct_selection(refs: list[TrackReference]) -> None:
    with pytest.raises(ValueError):
        inventory_album_split(refs, {})
