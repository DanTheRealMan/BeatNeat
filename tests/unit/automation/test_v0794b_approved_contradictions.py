"""0.7.94 part B: the approved_contradictions audit, second fix.

Measured on 0.7.93: ``library.approved_contradictions.audit`` returned
1,169 items whose spellings followed the Library's raw majority (The Go-Go's -> "Go-Go's",
"Beauty and the Beat" -> "Beauty And The Beat") and ignored ruling bn ("Billy Vaughn" -> "Billy
Vaughn and His Orchestra"); 26 items were still proposed onto Various Artists ("Relax" onto
"Maximum Joy": a Various Artists album without any dated artist copy counted as the original).

Under ``approved_contradictions_spelling`` = ``authority`` artist spellings follow the artist-name
authority, the preferred spellings and ruling bn, album titles the release's own title (the
Library's majority only breaking ties); a spelling without an authority is not proposed and never
rides along with an album change. Under ``approved_contradictions_va_authority`` =
``proven_original`` a Various Artists copy decides only as a proven original. The alternatives
(``library_majority``, ``dated_original``) reproduce 0.7.93.

Synthetic database rows only.
"""

from __future__ import annotations

import random
import uuid
import zlib
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

from beatneat.application.album_spelling import LibraryAlbumSpellings
from beatneat.application.credit_spelling import LibraryArtistSpellings
from beatneat.application.release_policy import VA_ORIGINAL_MARKER
from beatneat.automation.approved_contradiction_operations import (
    SPELLING_BASES,
    ApprovedContradictionOperations,
    ArtistSpellingAuthority,
    ReleaseTitles,
    _Copy,
    _roles,
    album_role,
    authoritative_title,
    ruled_album,
)
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import (
    IdentificationCandidateModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)
from beatneat.domain.artist_names import PreferredSpellings
from beatneat.domain.chromaprint import compress_fingerprint

_NOW = datetime(2026, 11, 1, tzinfo=UTC)
_EARLY = datetime(2026, 9, 1, tzinfo=UTC)
_LATE = datetime(2026, 10, 30, tzinfo=UTC)
_SAME = object()
_OLD = UserSettings(
    approved_contradictions_spelling="library_majority",
    approved_contradictions_va_authority="dated_original",
)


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


def _print(recording: str | None) -> str:
    """The stored fingerprint of a recording's copies (verified copies carry no recording id:
    their fingerprints link them)."""

    generator = random.Random(zlib.crc32((recording or "none").encode()))
    return compress_fingerprint([generator.getrandbits(32) for _index in range(600)], algorithm=1)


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
    recording: str | None = "11111111-0000-4000-8794-000000000001",
    summary: str = "Deep Research.",
    verified: bool = False,
    release_album: object = _SAME,
    provider: str = "musicbrainz-deep-research",
) -> str:
    """One approved copy: an applied candidate (``release_album``: the candidate's album, the
    file's own by default) or a "Verified correct as is" decision (no release title)."""

    path = tmp_path / f"{name}.mp3"
    path.write_bytes(b"ID3 synthetic " + name.encode())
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
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=record.id,
            fingerprint_payload=_print(recording),
            duration_seconds=200.0,
            generated_at=_NOW,
        )
        if verified:
            # The kept candidate is never applied: a verified copy names no release title.
            kept = str(uuid.uuid4())
            session.add(
                IdentificationCandidateModel(
                    id=kept,
                    inventory_record_id=record.id,
                    provider=provider,
                    provider_recording_id=recording,
                    title=title,
                    artist=artist,
                    album="A Researched Album",
                    album_artist=album_artist,
                    original_release_date=date,
                    confidence_score=0.5,
                    rank=1,
                    status="rejected",
                    query_summary=summary,
                    retrieved_at=decided_at,
                )
            )
            session.flush()
            session.add(
                ReviewDecisionModel(
                    id=str(uuid.uuid4()),
                    batch_id=str(uuid.uuid4()),
                    inventory_record_id=record.id,
                    candidate_id=kept,
                    path=str(path),
                    decision="kept_unresolved",
                    reason="Verified correct as is",
                    provider=provider,
                    provider_recording_id=recording,
                    proposed_title=title,
                    proposed_artist=artist,
                    proposed_album=album,
                    confidence_score=0.5,
                    decided_at=decided_at,
                    origin="manual",
                )
            )
        else:
            session.add(
                IdentificationCandidateModel(
                    id=str(uuid.uuid4()),
                    inventory_record_id=record.id,
                    provider=provider,
                    provider_recording_id=recording,
                    title=title,
                    artist=artist,
                    album=album if release_album is _SAME else release_album,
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


def _library_rows(factory: Any, tmp_path: Path, rows: list[tuple[str, str]]) -> None:
    """Other Library files of the album (not approved): the Library's raw spellings."""

    with factory() as session:
        for index, (album, album_artist) in enumerate(rows):
            # 0.7.96: in a folder of their own, so the approved copies are no album rip (ruling
            # cy leaves a copy inside a complete rip intact).
            path = tmp_path / "library" / f"library-{uuid.uuid4().hex[:8]}-{index}.mp3"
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


def _authority(factory: Any, key: str, name: str, source: str = "plex") -> None:
    with factory() as session:
        session.execute(
            text(
                "INSERT INTO artist_name_authority (spelling_key, canonical_name, source, "
                "updated_at) VALUES (:key, :name, :source, :now)"
            ),
            {"key": key, "name": name, "source": source, "now": _NOW.isoformat()},
        )
        session.commit()


def _operations(factory: Any, settings: UserSettings | None = None) -> Any:
    return ApprovedContradictionOperations(_Service(factory, settings))  # type: ignore[arg-type]


def _audit(factory: Any, settings: UserSettings | None = None) -> dict[str, Any]:
    return _operations(factory, settings).audit()  # type: ignore[no-any-return]


def _by_path(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["path"]: item for item in result["items"]}


# ---- artist spellings: the name authority, preferred spellings, ruling bn ---


def _go_gos(factory: Any, tmp_path: Path) -> tuple[str, str]:
    """Approved copies of "We Got the Beat": Plex's spelling and the Library's raw majority."""

    plex = _copy(
        factory, tmp_path, "plex-spelling", title="We Got the Beat", artist="The Go-Go's",
        album="Beauty and the Beat", album_artist="The Go-Go's", date="1981",
        decided_at=_EARLY,
    )  # fmt: skip
    raw = _copy(
        factory, tmp_path, "raw-spelling", title="We Got the Beat", artist="Go-Go's",
        album="Beauty and the Beat", album_artist="Go-Go's", date="1981", decided_at=_LATE,
        verified=True,
    )  # fmt: skip
    _library_rows(factory, tmp_path, [("Beauty and the Beat", "Go-Go's")] * 5)
    return plex, raw


def test_the_go_gos_name_authority_beats_the_library_majority(factory: Any, tmp_path: Path) -> None:
    plex, raw = _go_gos(factory, tmp_path)
    _authority(factory, "gogos", "The Go-Go's")

    result = _audit(factory)

    (item,) = result["items"]
    assert item["path"] == raw  # never the authority's spelling
    assert item["reasons"] == ["album_artist_spelling"]
    assert item["proposed"]["album_artist"] == "The Go-Go's"
    assert item["spelling_basis"] == {"album_artist": "name_authority"}
    assert item["basis"] == "spelling_authority"  # the deciding copy itself
    assert plex not in _by_path(result)
    assert result["spelling_authority"] == "authority"


def test_without_an_authority_the_majority_is_not_proposed(factory: Any, tmp_path: Path) -> None:
    """The case: no authority spells the act, so 0.7.93 proposed the Library's raw
    majority "Go-Go's" for Plex's "The Go-Go's"; now nothing is proposed."""

    plex, _raw = _go_gos(factory, tmp_path)

    result = _audit(factory)
    assert result["items"] == []
    assert result["spelling_without_authority"] == 1

    old = _audit(factory, _OLD)
    (item,) = old["items"]
    assert item["path"] == plex
    assert item["proposed"]["album_artist"] == "Go-Go's"
    assert item["spelling_basis"] == {"album_artist": "library_majority"}


def test_billy_vaughn_keeps_the_plain_name(factory: Any, tmp_path: Path) -> None:
    """Ruling bn: the act's plain name, never "Billy Vaughn and His Orchestra"."""

    plain = _copy(
        factory, tmp_path, "plain", title="Sail Along Silvery Moon", artist="Billy Vaughn",
        album="Sail Along Silvery Moon", album_artist="Billy Vaughn", date="1958",
        decided_at=_EARLY,
    )  # fmt: skip
    credited = _copy(
        factory, tmp_path, "credited", title="Sail Along Silvery Moon",
        artist="Billy Vaughn and His Orchestra", album="Sail Along Silvery Moon",
        album_artist="Billy Vaughn and His Orchestra", date="1958", decided_at=_LATE,
        verified=True,
    )  # fmt: skip
    _library_rows(
        factory, tmp_path, [("Sail Along Silvery Moon", "Billy Vaughn and His Orchestra")] * 4
    )

    result = _audit(factory)

    assert all(
        (item["proposed"] or {}).get("album_artist") != "Billy Vaughn and His Orchestra"
        for item in result["items"]
    )
    (item,) = result["items"]
    assert item["path"] == credited
    assert item["proposed"]["album_artist"] == "Billy Vaughn"
    assert item["spelling_basis"] == {"album_artist": "plain_name"}
    assert plain not in _by_path(result)
    # 0.7.93 followed the majority's orchestra credit.
    (old,) = _audit(factory, _OLD)["items"]
    assert old["path"] == plain
    assert old["proposed"]["album_artist"] == "Billy Vaughn and His Orchestra"


def test_a_preferred_spelling_names_the_act(factory: Any, tmp_path: Path) -> None:
    """``artist_name_preferred_spellings`` "98 Degrees = 98°" (the default)."""

    preferred = _copy(
        factory, tmp_path, "preferred", title="I Do (Cherish You)", artist="98 Degrees",
        album="98 Degrees and Rising", album_artist="98\N{DEGREE SIGN}", date="1998",
        decided_at=_EARLY,
    )  # fmt: skip
    variant = _copy(
        factory, tmp_path, "variant", title="I Do (Cherish You)", artist="98 Degrees",
        album="98 Degrees and Rising", album_artist="98 Degrees", date="1998", decided_at=_LATE,
    )  # fmt: skip
    _library_rows(factory, tmp_path, [("98 Degrees and Rising", "98 Degrees")] * 4)

    result = _audit(factory)

    (item,) = result["items"]
    assert item["path"] == variant
    assert item["proposed"]["album_artist"] == "98\N{DEGREE SIGN}"
    assert item["spelling_basis"] == {"album_artist": "preferred_spelling"}
    assert preferred not in _by_path(result)


def test_the_artist_authority_order() -> None:
    """The preferred spelling (ruling af), then a user override, then the recorded canonical
    spelling, then ruling bn's plain name; the majority is no authority. 0.7.95: the preferred
    spelling comes first, as in the artist-name authority (one precedence,
    application/rule_conflicts); 0.7.94 asked the override first."""

    authority = ArtistSpellingAuthority(
        overrides={"beatles": "The Beatles"},
        recorded={
            "beatles": "Plex Beatles",
            "98degrees": "98 Degrees (Plex)",
            "gogos": "The Go-Go's",
            "billyvaughn": "Billy Vaughn",
        },
        preferred=PreferredSpellings.of(
            [("98 Degrees", "98\N{DEGREE SIGN}"), ("The Beatles", "Beatles")]
        ),
        known=LibraryArtistSpellings.of(album_artists=["Count Basie", "Billy Vaughn"]),
        plain_name=True,
    )

    # 0.7.95: ruling af's preferred spelling wins over the user override.
    assert authority.spelling("beatles") == ("Beatles", "preferred_spelling")
    assert authority.spelling("98 Degrees") == ("98\N{DEGREE SIGN}", "preferred_spelling")
    assert authority.spelling("go-go's") == ("The Go-Go's", "name_authority")
    # bn names the act first, then the authority spells it.
    assert authority.spelling("Billy Vaughn and His Orchestra") == (
        "Billy Vaughn",
        "name_authority",
    )
    assert authority.spelling("Count Basie and His Orchestra") == ("Count Basie", "plain_name")
    # An own-ensemble name the Library does not know in its plain form keeps its credit.
    assert authority.spelling("Lawrence Welk and His Orchestra") == (None, None)
    # bn applies to album artists only.
    assert authority.spelling("Count Basie and His Orchestra", album_artist=False) == (None, None)
    assert authority.spelling("Unknown Act") == (None, None)
    assert authority.spelling("") == (None, None)
    as_credited = ArtistSpellingAuthority(plain_name=False)
    assert as_credited.spelling("Neil Sedaka with Stan Applebaum and His Orchestra") == (
        None,
        None,
    )


# ---- album titles: the release's own title ---


def test_beauty_and_the_beat_release_title_beats_the_case_only_majority(
    factory: Any, tmp_path: Path
) -> None:
    """The release's title "Beauty and the Beat" (research's MusicBrainz candidates) beats the
    Library's case-only majority "Beauty And The Beat", also on a copy written in the majority's
    spelling (the 0.7.91 approval-time convergence)."""

    release = _copy(
        factory, tmp_path, "release", title="We Got the Beat", artist="The Go-Go's",
        album="Beauty and the Beat", album_artist="The Go-Go's", date="1981", decided_at=_EARLY,
    )  # fmt: skip
    converged = _copy(
        factory, tmp_path, "converged", title="We Got the Beat", artist="The Go-Go's",
        album="Beauty And The Beat", album_artist="The Go-Go's", date="1981", decided_at=_LATE,
        release_album="Beauty and the Beat",
    )  # fmt: skip
    _library_rows(factory, tmp_path, [("Beauty And The Beat", "The Go-Go's")] * 6)

    result = _audit(factory)

    (item,) = result["items"]
    assert item["path"] == converged
    assert item["reasons"] == ["album_spelling"]
    assert item["proposed"]["album"] == "Beauty and the Beat"
    assert item["spelling_basis"] == {"album": "release_title"}
    assert release not in _by_path(result)
    # 0.7.93: the Library's majority.
    (old,) = _audit(factory, _OLD)["items"]
    assert old["path"] == release
    assert old["proposed"]["album"] == "Beauty And The Beat"
    assert old["spelling_basis"] == {"album": "library_majority"}


def test_a_tie_of_release_titles_takes_the_library_majority(factory: Any, tmp_path: Path) -> None:
    one = _copy(
        factory, tmp_path, "one", title="Song", artist="Act", album="Album: Part One",
        album_artist="Act", date="1990", decided_at=_EARLY,
    )  # fmt: skip
    two = _copy(
        factory, tmp_path, "two", title="Song", artist="Act", album="Album \N{RATIO} Part One",
        album_artist="Act", date="1990", decided_at=_LATE,
    )  # fmt: skip
    _library_rows(factory, tmp_path, [("Album: Part One", "Act")] * 3)

    # 0.7.96 (approved_contradictions_evidence = release_facts, the default): two release titles
    # without the release group's to decide leave no authority; the Library's majority never
    # breaks the tie (as the contradiction review found).
    assert _audit(factory)["items"] == []

    result = _audit(factory, UserSettings(approved_contradictions_evidence="tags"))

    (item,) = result["items"]
    assert item["path"] == two
    assert item["proposed"]["album"] == "Album: Part One"
    assert item["spelling_basis"] == {"album": "library_majority_tie_break"}
    assert one not in _by_path(result)


def test_without_a_release_title_no_album_spelling_is_proposed(
    factory: Any, tmp_path: Path
) -> None:
    """Verified copies and a reviewer's values (``manual-values``) name no release: the
    Library's majority alone is no authority."""

    _copy(
        factory, tmp_path, "verified", title="Dreams", artist="Fleetwood Mac", album="Rumours",
        album_artist="Fleetwood Mac", date="1977", decided_at=_EARLY, verified=True,
    )  # fmt: skip
    _copy(
        factory, tmp_path, "manual", title="Dreams", artist="Fleetwood Mac", album="RUMOURS",
        album_artist="Fleetwood Mac", date="1977", decided_at=_LATE, provider="manual-values",
    )  # fmt: skip
    _library_rows(factory, tmp_path, [("Rumours", "Fleetwood Mac")] * 4)

    result = _audit(factory)
    assert result["items"] == []
    assert result["spelling_without_authority"] == 1
    assert result["next_step"] is None
    (old,) = _audit(factory, _OLD)["items"]
    assert old["proposed"]["album"] == "Rumours"


def test_authoritative_title_and_release_titles() -> None:
    library = LibraryAlbumSpellings.of(
        ("Album: Part One", "Act"), ("Album: Part One", "Act"), ("Album \N{RATIO} Part One", "Act")
    )
    assert authoritative_title(["Beauty and the Beat"], library, "The Go-Go's") == (
        "Beauty and the Beat",
        "release_title",
    )
    assert authoritative_title(["Album: Part One", "Album \N{RATIO} Part One"], library, "Act") == (
        "Album: Part One",
        "library_majority_tie_break",
    )
    assert authoritative_title(["X: Y", "X \N{RATIO} Y"], library, "Act") == (
        None,
        "release_title_tie",
    )
    titles = ReleaseTitles(
        rows=(("Beauty and the Beat", "The Go-Go's", 3), ("Beauty and the Beat", "Someone", 1))
    )
    assert titles.titles(["Beauty And The Beat"], "Go-Go's") == {"Beauty and the Beat"}
    assert titles.titles(["Beauty And The Beat"], "Another Act") == set()
    assert titles.titles(["Beauty And The Beat"], None) == set()
    assert set(SPELLING_BASES) >= {"name_authority", "release_title", "plain_name"}


# ---- spelling never rides along with an album change ---


def test_an_album_change_keeps_the_copys_own_album_artist_spelling(
    factory: Any, tmp_path: Path
) -> None:
    first = _copy(
        factory, tmp_path, "first", title="Vacation", artist="The Go-Go's",
        album="Vacation", album_artist="The Go-Go's", date="1982", decided_at=_EARLY,
    )  # fmt: skip
    later = _copy(
        factory, tmp_path, "later", title="Vacation", artist="Go-Go's",
        album="Return to the Valley of the Go-Go's", album_artist="Go-Go's", date="1994",
        decided_at=_LATE, verified=True,
    )  # fmt: skip

    result = _audit(factory)

    (item,) = result["items"]
    assert item["path"] == later and item["decided_by_path"] == first
    assert item["reasons"] == ["album"]  # no album_artist_spelling ride-along
    assert item["proposed"]["album"] == "Vacation"
    assert item["proposed"]["album_artist"] == "Go-Go's"  # its own spelling
    assert item["spelling_basis"] == {"album": "release_title"}
    # 0.7.93 let the spelling ride along.
    (old,) = _audit(factory, _OLD)["items"]
    assert old["reasons"] == ["album", "album_artist_spelling"]
    assert old["proposed"]["album_artist"] == "The Go-Go's"


def test_an_album_change_carries_the_authoritative_spellings(factory: Any, tmp_path: Path) -> None:
    _copy(
        factory, tmp_path, "first", title="Vacation", artist="The Go-Go's", album="VACATION",
        album_artist="The Go-Go's", date="1982", decided_at=_EARLY, release_album="Vacation",
    )  # fmt: skip
    later = _copy(
        factory, tmp_path, "later", title="Vacation", artist="Go-Go's",
        album="Return to the Valley of the Go-Go's", album_artist="Go-Go's", date="1994",
        decided_at=_LATE, verified=True,
    )  # fmt: skip
    _authority(factory, "gogos", "The Go-Go's")

    by_path = _by_path(_audit(factory))

    item = by_path[later]
    assert item["reasons"] == ["album", "album_artist_spelling"]
    assert item["proposed"]["album"] == "Vacation"
    assert item["proposed"]["album_artist"] == "The Go-Go's"
    assert item["spelling_basis"] == {"album": "release_title", "album_artist": "name_authority"}


# ---- the Various Artists authority ---


def test_relax_on_two_va_compilations_proposes_nothing(factory: Any, tmp_path: Path) -> None:
    """Frankie Goes to Hollywood "Relax" on "Maximum Joy" and a later Various Artists
    compilation, no copy on the band's own album: neither proves an original."""

    maximum_joy = _copy(
        factory, tmp_path, "maximum-joy", title="Relax", artist="Frankie Goes to Hollywood",
        album="Maximum Joy", album_artist="Various Artists", date="1984", decided_at=_EARLY,
    )  # fmt: skip
    later = _copy(
        factory, tmp_path, "disco-fever", title="Relax", artist="Frankie Goes to Hollywood",
        album="Disco Fever 2", album_artist="Various Artists", date="1990", decided_at=_LATE,
    )  # fmt: skip

    result = _audit(factory)
    assert result["items"] == []
    assert result["va_authority"] == "proven_original"

    # 0.7.93 took "Maximum Joy" as the original.
    old = _by_path(_audit(factory, _OLD))
    assert old[later]["proposed"]["album"] == "Maximum Joy"
    assert old[later]["decided_by_path"] == maximum_joy


def test_no_item_is_proposed_onto_an_unproven_va_album(factory: Any, tmp_path: Path) -> None:
    """A Various Artists album with an undated artist copy, or only a copy of the same album
    under the act's name, proves nothing."""

    _copy(
        factory, tmp_path, "va", title="Song", artist="Act", album="Party Mix",
        album_artist="Various Artists", date="1984", decided_at=_EARLY,
    )  # fmt: skip
    _copy(
        factory, tmp_path, "undated", title="Song", artist="Act", album="Act's Album",
        album_artist="Act", date=None, decided_at=_EARLY - timedelta(days=1),
    )  # fmt: skip
    _copy(
        factory, tmp_path, "hits", title="Song", artist="Act", album="Smash Hits 1990",
        album_artist="Various Artists", date="1990", decided_at=_LATE,
    )  # fmt: skip
    _copy(
        factory, tmp_path, "va-two", title="Other", artist="Act", album="Party Mix",
        album_artist="Various Artists", date="1985", decided_at=_EARLY,
        recording="11111111-0000-4000-8794-000000000002",
    )  # fmt: skip
    _copy(
        factory, tmp_path, "same-album", title="Other", artist="Act", album="Party Mix",
        album_artist="Act", date="1985", decided_at=_EARLY,
        recording="11111111-0000-4000-8794-000000000002",
    )  # fmt: skip
    _copy(
        factory, tmp_path, "later-va", title="Other", artist="Act", album="Disco Fever 2",
        album_artist="Various Artists", date="1990", decided_at=_LATE,
        recording="11111111-0000-4000-8794-000000000002",
    )  # fmt: skip

    result = _audit(factory)

    for item in result["items"]:
        proposed = item["proposed"] or {}
        assert proposed.get("album_artist") != "Various Artists", item
        assert item["decided_by"]["role"] != "va_original", item


def test_a_va_copy_dated_before_the_acts_album_is_a_proven_original(
    factory: Any, tmp_path: Path
) -> None:
    settings = UserSettings(album_choice_va_original_later_album="keep_va_original")
    soundtrack = _copy(
        factory, tmp_path, "soundtrack", title="Song", artist="Act", album="A Film",
        album_artist="Various Artists", date="1984", decided_at=_EARLY,
    )  # fmt: skip
    album_copy = _copy(
        factory, tmp_path, "album", title="Song", artist="Act", album="Act's Album",
        album_artist="Act", date="1985", decided_at=_EARLY - timedelta(days=1),
    )  # fmt: skip
    hits = _copy(
        factory, tmp_path, "hits", title="Song", artist="Act", album="Smash Hits 1990",
        album_artist="Various Artists", date="1990", decided_at=_LATE,
    )  # fmt: skip

    by_path = _by_path(_audit(factory, settings))

    assert by_path[hits]["proposed"]["album"] == "A Film"
    assert by_path[hits]["decided_by"]["role"] == "va_original"
    assert by_path[album_copy]["needs_review"] is True
    assert soundtrack not in by_path


def _role_copy(index: int, album: str, album_artist: str, date: str | None, **extra: Any) -> _Copy:
    return _Copy(
        inventory_id=index, path=f"C:/music/{index}.mp3", title=extra.pop("title", "Relax"),
        artist="Frankie Goes to Hollywood", album=album, album_artist=album_artist, date=date,
        duration=200.0, fingerprint=None, recording_id=None, decided_at=_EARLY, kind="written",
        **extra,
    )  # fmt: skip


class _LeadSettings:
    """The lightweight settings object research's approved-twins lead (A2) passes."""

    album_choice_single_later_album = "later_album"
    album_choice_much_later_album_years = 5
    album_choice_single_much_later_album = "later_album"
    album_choice_album_before_single = "album"
    album_choice_va_original_later_album = "first_artist_album"


def test_the_roles_keep_their_signatures_and_read_the_va_authority() -> None:
    """``album_role(copy, artist_years=())``, ``_roles(component)`` and ``ruled_album(eligible,
    roles, settings)`` stay callable as before; the VA authority comes from a keyword or the
    settings object, ``proven_original`` when it has none."""

    maximum_joy = _role_copy(1, "Maximum Joy", "Various Artists", "1984")
    same_album = _role_copy(2, "Maximum Joy", "Frankie Goes to Hollywood", "1984")
    assert album_role(maximum_joy) == "compilation"
    assert album_role(maximum_joy, va_authority="dated_original") == "va_original"
    assert album_role(maximum_joy, [1985]) == "va_original"
    assert _roles([maximum_joy, same_album])[1] == "compilation"  # proves nothing about itself
    assert _roles([maximum_joy, same_album], "dated_original")[1] == "va_original"
    old = _LeadSettings()
    old.approved_contradictions_va_authority = "dated_original"  # type: ignore[attr-defined]
    assert _roles([maximum_joy], settings=old)[1] == "va_original"
    assert _roles([maximum_joy], settings=_LeadSettings())[1] == "compilation"
    # The act's single titled as the song still proves a soundtrack named for it.
    soundtrack = _role_copy(3, "Footloose", "Various Artists", "1984", title="Footloose")
    single = _role_copy(4, "Footloose", "Kenny Loggins", "1984", title="Footloose")
    assert _roles([soundtrack, single])[3] == "va_original"
    marked = _role_copy(5, "Police Academy", "Various Artists", None, summary=VA_ORIGINAL_MARKER)
    album = _role_copy(6, "Welcome to the Pleasuredome", "Frankie Goes to Hollywood", "1984")
    roles = _roles([marked, album])
    assert roles == {5: "va_original", 6: "artist_album"}
    assert ruled_album([album], roles, _LeadSettings()) == (
        "welcometothepleasuredome",
        "only_album",
    )


def test_a_va_copy_with_the_va_original_marker_still_decides(factory: Any, tmp_path: Path) -> None:
    soundtrack = _copy(
        factory, tmp_path, "soundtrack", title="Relax", artist="Frankie Goes to Hollywood",
        album="Police Academy", album_artist="Various Artists", date="1984", decided_at=_EARLY,
        summary=f"Deep Research; {VA_ORIGINAL_MARKER}.",
    )  # fmt: skip
    hits = _copy(
        factory, tmp_path, "hits", title="Relax", artist="Frankie Goes to Hollywood",
        album="Smash Hits 1990", album_artist="Various Artists", date="1990", decided_at=_LATE,
    )  # fmt: skip

    (item,) = _audit(factory)["items"]

    assert item["path"] == hits
    assert item["proposed"]["album"] == "Police Academy"
    assert item["proposed"]["album_artist"] == "Various Artists"
    assert item["decided_by_path"] == soundtrack
    assert item["decided_by"]["role"] == "va_original"


# ---- the old settings reproduce 0.7.93; the rewrite preview ---


@pytest.mark.parametrize(
    ("spelling", "va_authority"),
    [
        ("library_majority", "dated_original"),
        ("library_majority", "proven_original"),
        ("authority", "dated_original"),
    ],
)
def test_each_setting_restores_its_own_part_of_0793(
    factory: Any, tmp_path: Path, spelling: str, va_authority: str
) -> None:
    plex, _raw = _go_gos(factory, tmp_path)
    _copy(
        factory, tmp_path, "maximum-joy", title="Relax", artist="Frankie Goes to Hollywood",
        album="Maximum Joy", album_artist="Various Artists", date="1984", decided_at=_EARLY,
        recording="11111111-0000-4000-8794-000000000003",
    )  # fmt: skip
    later = _copy(
        factory, tmp_path, "disco-fever", title="Relax", artist="Frankie Goes to Hollywood",
        album="Disco Fever 2", album_artist="Various Artists", date="1990", decided_at=_LATE,
        recording="11111111-0000-4000-8794-000000000003",
    )  # fmt: skip
    settings = UserSettings(
        approved_contradictions_spelling=spelling,  # type: ignore[arg-type]
        approved_contradictions_va_authority=va_authority,  # type: ignore[arg-type]
    )

    by_path = _by_path(_audit(factory, settings))

    assert (plex in by_path) is (spelling == "library_majority")
    assert (later in by_path) is (va_authority == "dated_original")


def test_the_rewrite_preview_binds_only_proposed_items(factory: Any, tmp_path: Path) -> None:
    _plex, raw = _go_gos(factory, tmp_path)
    _authority(factory, "gogos", "The Go-Go's")
    # A spelling-only difference without an authority (not listed).
    unresolved = _copy(
        factory, tmp_path, "unresolved", title="Dreams", artist="Fleetwood Mac",
        album="RUMOURS", album_artist="Fleetwood Mac", date="1977", decided_at=_LATE,
        verified=True, recording="11111111-0000-4000-8794-000000000004",
    )  # fmt: skip
    _copy(
        factory, tmp_path, "rumours", title="Dreams", artist="Fleetwood Mac", album="Rumours",
        album_artist="Fleetwood Mac", date="1977", decided_at=_EARLY, verified=True,
        recording="11111111-0000-4000-8794-000000000004",
    )  # fmt: skip
    # A conflict the rules cannot order (listed for review, never bound).
    review = _copy(
        factory, tmp_path, "one", title="Song", artist="Act", album="First Album",
        album_artist="Act", date="1980", decided_at=_EARLY,
        recording="11111111-0000-4000-8794-000000000005",
    )  # fmt: skip
    _copy(
        factory, tmp_path, "two", title="Song", artist="Act", album="Second Album",
        album_artist="Act", date="1980", decided_at=_LATE,
        recording="11111111-0000-4000-8794-000000000005",
    )  # fmt: skip
    operations = _operations(factory)

    audit = operations.audit()
    assert _by_path(audit)[review]["needs_review"] is True
    assert unresolved not in _by_path(audit)
    assert audit["next_step"]["arguments"]["paths"] == [raw]

    preview = operations.preview_rewrite()
    assert [item["path"] for item in preview["items"]] == [raw]
    assert preview["items"][0]["proposed"]["album_artist"] == "The Go-Go's"
    assert preview["items"][0]["spelling_basis"] == {"album_artist": "name_authority"}
    assert preview["confirmation_id"]
    for path in (unresolved, review):
        nothing = operations.preview_rewrite(paths=[Path(path)])
        assert nothing["items"] == [] and nothing["confirmation_id"] is None
