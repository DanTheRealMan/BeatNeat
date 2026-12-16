"""0.7.93: approved copies (findings on 0.7.92).

* Fix 1: the year "1970" is a real date, not a placeholder; only the full epoch date
  "1970-01-01" (and the zero dates) is. ``library.approved_placeholders.audit`` had flagged 261
  approved copies of 1970 songs (Clarence Carter "Patches", Five Stairsteps "O-o-h Child"), and
  matching and the contradictions audit dropped their dates as evidence.
* Fix 2: ``library.approved_contradictions.audit`` took the copy decided last as the authority,
  and 76 of its 685 proposals moved an approved artist-album copy onto a later Various Artists
  hits compilation. The audit now follows the album-choice rules: a compilation never decides,
  a copy on an artist album is never moved onto a compilation, the first artist album wins over
  a later decision, undecidable conflicts are listed for review with both candidates, spelling
  resolves to the Library's majority, and each item names ``decided_by_path``.

Synthetic database rows only.
"""

from __future__ import annotations

import random
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

from beatneat.application.library_copies import approved_copies
from beatneat.application.release_policy import VA_ORIGINAL_MARKER
from beatneat.automation.approved_contradiction_operations import (
    ApprovedContradictionOperations,
)
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import (
    IdentificationCandidateModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.chromaprint import compress_fingerprint
from beatneat.domain.curation_rules_0792 import is_placeholder_date, without_placeholder_date

_NOW = datetime(2026, 10, 31, tzinfo=UTC)
_EARLY = datetime(2026, 9, 1, tzinfo=UTC)
_LATE = datetime(2026, 10, 30, tzinfo=UTC)


# ---- fix 1: the year 1970 ---


@pytest.mark.parametrize(
    ("date", "placeholder"),
    [
        ("1970", False),  # a real release year: "Patches", "O-o-h Child"
        ("1970-01", False),
        ("1970-05-04", False),
        ("1970-01-01", True),  # the Unix epoch
        ("1970-01-01T00:00:00Z", True),
        ("1970-01-01 00:00:00", True),
        ("0000", True),
        ("0000-00-00", True),
        ("1969", False),
        ("", False),
        (None, False),
    ],
)
def test_only_the_full_epoch_date_is_a_placeholder(date: str | None, placeholder: bool) -> None:
    assert is_placeholder_date(date) is placeholder


def test_the_year_1970_is_kept_as_a_value() -> None:
    assert without_placeholder_date("1970") == "1970"
    assert without_placeholder_date("1970-01") == "1970-01"
    assert without_placeholder_date("1970-01-01") is None
    assert without_placeholder_date("") is None


class _Service:
    """What the approved-copy operations read of the automation service."""

    def __init__(self, factory: Any, settings: UserSettings | None = None) -> None:
        self.session_factory = factory
        self.settings = settings or UserSettings()

    def _settings(self) -> UserSettings:
        return self.settings


@pytest.fixture
def factory(tmp_path: Path) -> Iterator[Any]:
    yield create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _copy(
    factory: Any,
    tmp_path: Path,
    name: str,
    *,
    title: str,
    artist: str,
    album: str | None,
    album_artist: str | None,
    date: str | None,
    decided_at: datetime,
    recording: str | None = "11111111-0000-4000-8793-000000000001",
    summary: str = "Deep Research.",
    verified: bool = False,
    fingerprint: str | None = None,
) -> str:
    """One approved copy: an applied candidate (or a "Verified correct as is" decision)."""

    path = tmp_path / f"{name}.mp3"
    with factory() as session:
        record = InventoryRecordModel(
            path=str(path),
            normalized_path=str(path).casefold().replace("\\", "/"),
            filename=path.name,
            size_bytes=1,
            modified_time_ns=1,
            status="ok",
            discovered_at=_NOW,
            title=title,
            artist=artist,
            album=album,
            album_artist=album_artist,
            date=date,
            duration_seconds=200.0,
            artwork_count=0,
        )
        session.add(record)
        session.flush()
        if fingerprint is not None:
            IdentificationWorkRepository(session).attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload=fingerprint,
                duration_seconds=200.0,
                generated_at=_NOW,
            )
        candidate_id = str(uuid.uuid4())
        if verified:
            session.add(
                ReviewDecisionModel(
                    id=str(uuid.uuid4()),
                    batch_id=str(uuid.uuid4()),
                    inventory_record_id=record.id,
                    candidate_id=None,
                    path=str(path),
                    decision="kept_unresolved",
                    reason="Verified correct as is",
                    provider=None,
                    provider_recording_id=None,
                    proposed_title=title,
                    proposed_artist=artist,
                    proposed_album=album,
                    confidence_score=None,
                    decided_at=decided_at,
                    origin="manual",
                )
            )
        else:
            session.add(
                IdentificationCandidateModel(
                    id=candidate_id,
                    inventory_record_id=record.id,
                    provider="musicbrainz-deep-research",
                    provider_recording_id=recording,
                    title=title,
                    artist=artist,
                    album=album,
                    album_artist=album_artist,
                    original_release_date=date,
                    confidence_score=0.95,
                    rank=1,
                    status="applied",
                    query_summary=summary,
                    retrieved_at=decided_at,
                )
            )
        session.commit()
    return str(path)


def _audit(factory: Any, settings: UserSettings | None = None) -> dict[str, Any]:
    # 0.7.96 part A: these copies share a MusicBrainz recording and carry no fingerprints; the
    # role and album rules of 0.7.93 are read with 0.7.94's linked identity.
    chosen = (settings or UserSettings()).model_copy(
        update={"approved_contradictions_identity": "linked"}
    )
    return ApprovedContradictionOperations(_Service(factory, chosen)).audit()  # type: ignore[arg-type]


def test_the_placeholder_audit_keeps_1970_and_lists_the_epoch(factory: Any, tmp_path: Path) -> None:
    patches = _copy(
        factory, tmp_path, "patches", title="Patches", artist="Clarence Carter",
        album="Patches", album_artist="Clarence Carter", date="1970", decided_at=_EARLY,
    )  # fmt: skip
    ooh_child = _copy(
        factory, tmp_path, "ooh-child", title="O-o-h Child", artist="The Five Stairsteps",
        album="Stairsteps", album_artist="The Five Stairsteps", date="1970-01",
        decided_at=_EARLY, recording=None,
    )  # fmt: skip
    epoch = _copy(
        factory, tmp_path, "epoch", title="Somebody", artist="An Act", album="An Album",
        album_artist="An Act", date="1970-01-01", decided_at=_EARLY, recording=None,
    )  # fmt: skip

    result = ApprovedContradictionOperations(_Service(factory)).placeholder_audit()  # type: ignore[arg-type]

    listed = {item["path"]: item["reasons"] for item in result["items"]}
    assert listed == {epoch: ["placeholder_date"]}
    assert patches not in listed and ooh_child not in listed
    assert result["counts"]["placeholder_date"] == 1


def _print(seed: int) -> str:
    generator = random.Random(seed)
    return compress_fingerprint([generator.getrandbits(32) for _index in range(600)], algorithm=1)


def test_matching_keeps_an_approved_copys_1970_date(factory: Any, tmp_path: Path) -> None:
    with factory() as session:
        repository = InventoryRepository(session)
        path = tmp_path / "file.mp3"
        record = repository.upsert_discovered_file(
            path=path, size_bytes=1, modified_time_ns=1, status="ok"
        )
        repository.mark_inspected(
            path=path, status="ok", error_message=None, title="Patches", artist="Clarence Carter",
            album="Patches", album_artist=None, track_number=1, track_total=10, disc_number=None,
            disc_total=None, year=None, date=None, genre=None, artwork_count=1,
            duration_seconds=200.0, bitrate=192000, sample_rate=44100, channels=2,
        )  # fmt: skip
        session.commit()
        file_id = record.id
    for name, date in (("year", "1970"), ("month", "1970-01"), ("epoch", "1970-01-01")):
        _copy(
            factory, tmp_path, name, title="Patches", artist="Clarence Carter", album="Patches",
            album_artist="Clarence Carter", date=date, decided_at=_EARLY, recording=None,
            fingerprint=_print(1),
        )  # fmt: skip

    copies = approved_copies(
        factory, inventory_id=file_id, title="Patches", duration_seconds=200.0,
        fingerprint=_print(1),
    )  # fmt: skip

    dates = {Path(copy.path).stem: copy.date for copy in copies}
    assert dates == {"year": "1970", "month": "1970-01", "epoch": None}


def test_the_contradictions_audit_compares_1970_editions(factory: Any, tmp_path: Path) -> None:
    """Two copies of "Patches": 1970 (decided early) and a 1999 reissue date decided later. The
    year 1970 is evidence now: the original album's year wins."""

    first = _copy(
        factory, tmp_path, "patches-1970", title="Patches", artist="Clarence Carter",
        album="Patches", album_artist="Clarence Carter", date="1970", decided_at=_EARLY,
    )  # fmt: skip
    reissue = _copy(
        factory, tmp_path, "patches-1999", title="Patches", artist="Clarence Carter",
        album="Patches", album_artist="Clarence Carter", date="1999", decided_at=_LATE,
    )  # fmt: skip

    result = _audit(factory)

    (item,) = result["items"]
    assert item["path"] == reissue
    assert item["reasons"] == ["edition"]
    assert item["proposed"]["date"] == "1970"
    assert item["decided_by_path"] == first


# ---- fix 2: the authority of the contradictions audit ---


_EXAMPLES = [
    # (title, act, artist album, its year, compilation, its year, compilation album artist)
    ("Tell Me Something Good", "Rufus", "Rags to Rufus", "1974", "Pure Funk", "1998"),
    ("I Want You Back", "*NSYNC", "*NSYNC", "1997", "Hit Explosion '97 Volume 2", "1997"),
    ("Pass the Courvoisier", "Busta Rhymes", "Genesis", "2001", "Best Of Black '02", "2002"),
    ("It's Tricky", "Run-D.M.C.", "Raising Hell", "1986", "Can't Hardly Wait", "1998"),
    ("Just What I Needed", "The Cars", "The Cars", "1978", "Classic Rock: 1978-1979", "1999"),
]


@pytest.mark.parametrize(
    ("title", "act", "album", "album_year", "compilation", "compilation_year"), _EXAMPLES
)
def test_a_later_compilation_decision_never_moves_the_artist_album_copy(
    factory: Any,
    tmp_path: Path,
    title: str,
    act: str,
    album: str,
    album_year: str,
    compilation: str,
    compilation_year: str,
) -> None:
    """Example: the copy "decided last" was kept or written on the compilation."""

    artist_copy = _copy(
        factory, tmp_path, "artist", title=title, artist=act, album=album, album_artist=act,
        date=album_year, decided_at=_EARLY,
    )  # fmt: skip
    compilation_copy = _copy(
        factory, tmp_path, "compilation", title=title, artist=act, album=compilation,
        album_artist="Various Artists", date=compilation_year, decided_at=_LATE,
    )  # fmt: skip

    result = _audit(factory)

    by_path = {item["path"]: item for item in result["items"]}
    assert artist_copy not in by_path  # never proposed onto the compilation
    # The compilation copy is the one the rules move: onto the act's first album.
    item = by_path[compilation_copy]
    assert item["needs_review"] is False
    assert item["proposed"]["album"] == album
    assert item["proposed"]["album_artist"] == act
    assert item["decided_by_path"] == artist_copy
    assert item["decided_by"]["role"] in {"artist_album", "single"}
    assert item["role"] == "compilation"
    assert result["proposed_count"] == 1


def test_a_compilation_preview_never_binds_the_artist_album_copy(
    factory: Any, tmp_path: Path
) -> None:
    artist_copy = _copy(
        factory, tmp_path, "rags", title="Tell Me Something Good", artist="Rufus",
        album="Rags to Rufus", album_artist="Rufus", date="1974", decided_at=_EARLY,
    )  # fmt: skip
    _copy(
        factory, tmp_path, "pure-funk", title="Tell Me Something Good", artist="Rufus",
        album="Pure Funk", album_artist="Various Artists", date="1998", decided_at=_LATE,
    )  # fmt: skip
    operations = ApprovedContradictionOperations(_Service(factory))  # type: ignore[arg-type]

    preview = operations.preview_rewrite(paths=[Path(artist_copy)])

    assert preview["items"] == [] and preview["confirmation_id"] is None


def test_the_first_artist_album_wins_over_a_later_decision(factory: Any, tmp_path: Path) -> None:
    """Two decisions on two artist albums: the first album is the rules' choice, not the copy
    decided last (a later album of the act decided later)."""

    first = _copy(
        factory, tmp_path, "debut", title="Just What I Needed", artist="The Cars",
        album="The Cars", album_artist="The Cars", date="1978", decided_at=_EARLY,
    )  # fmt: skip
    later = _copy(
        factory, tmp_path, "live", title="Just What I Needed", artist="The Cars",
        album="Move Like This", album_artist="The Cars", date="2011", decided_at=_LATE,
    )  # fmt: skip

    result = _audit(factory)

    (item,) = result["items"]
    assert item["path"] == later
    assert item["proposed"]["album"] == "The Cars"
    assert item["authority"] == "first_artist_album"
    assert item["decided_by_path"] == first


def test_two_albums_of_one_year_need_review_with_both_candidates(
    factory: Any, tmp_path: Path
) -> None:
    one = _copy(
        factory, tmp_path, "one", title="Song", artist="Act", album="First Album",
        album_artist="Act", date="1980", decided_at=_EARLY,
    )  # fmt: skip
    two = _copy(
        factory, tmp_path, "two", title="Song", artist="Act", album="Second Album",
        album_artist="Act", date="1980", decided_at=_LATE,
    )  # fmt: skip

    result = _audit(factory)

    (item,) = result["items"]
    assert item["path"] == one  # off the latest decision
    assert item["needs_review"] is True and item["proposed"] is None
    assert item["review_reason"] == "conflicting_decisions"
    assert {candidate["path"] for candidate in item["candidates"]} == {one, two}
    assert item["decided_by_path"] == two
    assert result["needs_review_count"] == 1 and result["proposed_count"] == 0
    assert result["next_step"] is None


def test_an_undated_decision_needs_review(factory: Any, tmp_path: Path) -> None:
    _copy(
        factory, tmp_path, "one", title="Song", artist="Act", album="First Album",
        album_artist="Act", date="1980", decided_at=_EARLY,
    )  # fmt: skip
    _copy(
        factory, tmp_path, "two", title="Song", artist="Act", album="Other Album",
        album_artist="Act", date=None, decided_at=_LATE,
    )  # fmt: skip

    (item,) = _audit(factory)["items"]
    assert item["needs_review"] is True and item["proposed"] is None


def test_an_artist_album_copy_never_moves_onto_a_va_original(factory: Any, tmp_path: Path) -> None:
    """A Various Artists soundtrack that first released the song may decide for other copies,
    but an artist-album copy is never moved onto it: it is listed for review."""

    settings = UserSettings(album_choice_va_original_later_album="keep_va_original")
    soundtrack = _copy(
        factory, tmp_path, "soundtrack", title="Song", artist="Act", album="A Film",
        album_artist="Various Artists", date="1984", decided_at=_EARLY,
        summary=f"Deep Research; {VA_ORIGINAL_MARKER}.",
    )  # fmt: skip
    album_copy = _copy(
        factory, tmp_path, "album", title="Song", artist="Act", album="Act's Album",
        album_artist="Act", date="1985", decided_at=_EARLY - timedelta(days=1),
    )  # fmt: skip
    hits_copy = _copy(
        factory, tmp_path, "hits", title="Song", artist="Act", album="Smash Hits 1990",
        album_artist="Various Artists", date="1990", decided_at=_LATE,
    )  # fmt: skip

    result = _audit(factory, settings)

    by_path = {item["path"]: item for item in result["items"]}
    assert by_path[album_copy]["needs_review"] is True
    assert by_path[album_copy]["review_reason"] == "artist_album_to_compilation"
    assert by_path[hits_copy]["proposed"]["album"] == "A Film"
    assert by_path[hits_copy]["decided_by_path"] == soundtrack
    assert soundtrack not in by_path


def test_under_the_default_the_first_artist_album_takes_a_va_original(
    factory: Any, tmp_path: Path
) -> None:
    soundtrack = _copy(
        factory, tmp_path, "soundtrack", title="Song", artist="Act", album="A Film",
        album_artist="Various Artists", date="1984", decided_at=_LATE,
        summary=f"Deep Research; {VA_ORIGINAL_MARKER}.",
    )  # fmt: skip
    album_copy = _copy(
        factory, tmp_path, "album", title="Song", artist="Act", album="Act's Album",
        album_artist="Act", date="1985", decided_at=_EARLY,
    )  # fmt: skip

    (item,) = _audit(factory)["items"]
    assert item["path"] == soundtrack
    assert item["proposed"]["album"] == "Act's Album"
    assert item["decided_by_path"] == album_copy


def test_only_compilations_decide_nothing(factory: Any, tmp_path: Path) -> None:
    _copy(
        factory, tmp_path, "one", title="Song", artist="Act", album="Pure Funk",
        album_artist="Various Artists", date="1998", decided_at=_EARLY,
    )  # fmt: skip
    _copy(
        factory, tmp_path, "two", title="Song", artist="Act", album="Now 40",
        album_artist="Various Artists", date="1999", decided_at=_LATE,
    )  # fmt: skip

    assert _audit(factory)["items"] == []


def _library_rows(factory: Any, tmp_path: Path, rows: list[tuple[str, str]]) -> None:
    """Other Library files of the album (not approved): the Library's spellings."""

    with factory() as session:
        for index, (album, album_artist) in enumerate(rows):
            # 0.7.96 part A: in a folder of their own, so the copies are no album rip (ruling cy).
            path = tmp_path / "library" / f"library-{index}.mp3"
            session.add(
                InventoryRecordModel(
                    path=str(path),
                    normalized_path=str(path).casefold().replace("\\", "/"),
                    filename=path.name,
                    size_bytes=1,
                    modified_time_ns=1,
                    status="ok",
                    discovered_at=_NOW,
                    title=f"Track {index}",
                    artist=album_artist,
                    album=album,
                    album_artist=album_artist,
                    artwork_count=0,
                )
            )
        session.commit()


def test_spelling_resolves_to_the_library_majority(factory: Any, tmp_path: Path) -> None:
    """The copy decided last spells the album "The Chicago Transit Authority"; the Library's
    majority is "Chicago Transit Authority": the decision itself is listed, never the
    majority. (0.7.94 part B: the Library's majority is ``approved_contradictions_spelling``
    = ``library_majority``; the default asks the release's title.)"""

    majority = _copy(
        factory, tmp_path, "majority", title="Beginnings", artist="Chicago Transit Authority",
        album="Chicago Transit Authority", album_artist="Chicago Transit Authority",
        date="1969", decided_at=_EARLY,
    )  # fmt: skip
    minority = _copy(
        factory, tmp_path, "minority", title="Beginnings", artist="Chicago Transit Authority",
        album="The Chicago Transit Authority", album_artist="Chicago Transit Authority",
        date="1969", decided_at=_LATE,
    )  # fmt: skip
    _library_rows(
        factory, tmp_path, [("Chicago Transit Authority", "Chicago Transit Authority")] * 4
    )

    result = _audit(factory, UserSettings(approved_contradictions_spelling="library_majority"))

    (item,) = result["items"]
    assert item["path"] == minority
    assert item["reasons"] == ["album_spelling"]
    assert item["proposed"]["album"] == "Chicago Transit Authority"
    assert item["basis"] == "library_spelling"
    assert majority not in {entry["path"] for entry in result["items"]}


def test_album_artist_spelling_takes_the_artist_name_authority(
    factory: Any, tmp_path: Path
) -> None:
    _copy(
        factory, tmp_path, "one", title="Mas Que Nada", artist="Sergio Mendes",
        album="Herb Alpert Presents Sergio Mendes & Brasil '66", album_artist="Sergio Mendes",
        date="1966", decided_at=_EARLY,
    )  # fmt: skip
    _copy(
        factory, tmp_path, "two", title="Mas Que Nada", artist="Sergio Mendes",
        album="Herb Alpert Presents Sergio Mendes & Brasil '66", album_artist="sergio mendes",
        date="1966", decided_at=_LATE,
    )  # fmt: skip
    with factory() as session:
        session.execute(
            text(
                "INSERT INTO artist_name_authority (spelling_key, canonical_name, source, "
                "updated_at) VALUES ('sergiomendes', 'Sergio Mendes', 'plex', :now)"
            ),
            {"now": _NOW.isoformat()},
        )
        session.commit()

    (item,) = _audit(factory)["items"]
    assert item["path"].endswith("two.mp3")
    assert item["reasons"] == ["album_artist_spelling"]
    assert item["proposed"]["album_artist"] == "Sergio Mendes"


def test_a_spelling_tie_proposes_nothing(factory: Any, tmp_path: Path) -> None:
    _copy(
        factory, tmp_path, "one", title="Song", artist="Act", album="Album: Part One",
        album_artist="Act", date="1990", decided_at=_EARLY,
    )  # fmt: skip
    _copy(
        factory, tmp_path, "two", title="Song", artist="Act", album="Album \N{RATIO} Part One",
        album_artist="Act", date="1990", decided_at=_LATE,
    )  # fmt: skip

    assert _audit(factory)["items"] == []


def test_every_item_names_decided_by_path(factory: Any, tmp_path: Path) -> None:
    _copy(
        factory, tmp_path, "rags", title="Tell Me Something Good", artist="Rufus",
        album="Rags to Rufus", album_artist="Rufus", date="1974", decided_at=_EARLY,
    )  # fmt: skip
    _copy(
        factory, tmp_path, "pure-funk", title="Tell Me Something Good", artist="Rufus",
        album="Pure Funk", album_artist="Various Artists", date="1998", decided_at=_LATE,
    )  # fmt: skip
    _copy(
        factory, tmp_path, "one", title="Song", artist="Act", album="First Album",
        album_artist="Act", date="1980", decided_at=_EARLY, recording="r2",
    )  # fmt: skip
    _copy(
        factory, tmp_path, "two", title="Song", artist="Act", album="Second Album",
        album_artist="Act", date="1980", decided_at=_LATE, recording="r2",
    )  # fmt: skip

    items = _audit(factory)["items"]
    assert len(items) == 2
    assert all(item["decided_by_path"] for item in items)
    assert all(item["decided_by_path"] == item["decided_by"]["path"] for item in items)
