"""0.7.96 part A: the approved_contradictions audit's remaining errors.

The manual review of all 724 items of the 0.7.94 audit found: spelling proposals
against the release group's title from the Library's majority ("The Duke Of Earl") or one
release's title ("Born To Do It"); precise dates cut to a year and promotional, placeholder or
misdated entries followed (the Romantics' 1979-01-01 worldwide entry, Van Halen 1984 -> 1983);
deciding copies whose role came from the tags (Maximum Joy, Saturday Night Fever with Yvonne
Elliman, McCartney II's bonus tracks, Aaliyah's "Try Again", Let's Stay Together's single date);
different recordings paired through a third copy or a merged MusicBrainz recording id; copies
inside complete album rips proposed for a rewrite. And rules cy (rips left intact),
cz (longer tape rips), dd (regional twins) and de (the printed original edition's title).

Synthetic database rows only (stored MusicBrainz recording payloads, fingerprints, folders).
"""

from __future__ import annotations

import json
import random
import uuid
import zlib
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from beatneat.application.contradiction_evidence import (
    facts_from_payload,
    group_dates,
    pair_identity,
)
from beatneat.application.release_policy import BONUS_EDITION_TRACK_MARKER
from beatneat.automation.approved_contradiction_operations import (
    ApprovedContradictionOperations,
)
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import (
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
    ProviderCacheEntryModel,
    ProviderResultModel,
    ReviewDecisionModel,
)
from beatneat.domain.chromaprint import compress_fingerprint, decompress_fingerprint
from beatneat.domain.curation_rules_0796 import (
    implausible_date_reason,
    is_other_script_stylization,
    printed_title,
)

_NOW = datetime(2026, 11, 1, tzinfo=UTC)
_EARLY = datetime(2026, 9, 1, tzinfo=UTC)
_MIDDLE = datetime(2026, 10, 1, tzinfo=UTC)
_LATE = datetime(2026, 10, 30, tzinfo=UTC)
_TAGS = UserSettings(approved_contradictions_evidence="tags")


class _Service:
    def __init__(self, factory: Any, settings: UserSettings | None = None) -> None:
        self.session_factory = factory
        self.settings = settings or UserSettings()

    def _settings(self) -> UserSettings:
        return self.settings


@pytest.fixture
def factory(tmp_path: Path) -> Iterator[Any]:
    yield create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _items(seed: str, count: int = 600) -> list[int]:
    generator = random.Random(zlib.crc32(seed.encode()))
    return [generator.getrandbits(32) for _index in range(count)]


def _flipped(items: Sequence[int], bits: int, seed: str, *, keep: int = 32) -> list[int]:
    """``items`` with ``bits`` of each sub-fingerprint's first ``keep`` bit positions flipped."""

    generator = random.Random(zlib.crc32(seed.encode()))
    flipped: list[int] = []
    for item in items:
        mask = 0
        for position in generator.sample(range(keep), bits):
            mask |= 1 << position
        flipped.append(item ^ mask)
    return flipped


def _print(items: Sequence[int]) -> str:
    return compress_fingerprint(list(items), algorithm=1)


def _release(
    release_id: str,
    title: str,
    date: str | None,
    *,
    group: str,
    group_title: str | None = None,
    group_date: str | None = None,
    primary: str = "Album",
    secondary: Sequence[str] = (),
    credit: str | None = None,
    status: str = "Official",
    country: str | None = "US",
) -> dict[str, Any]:
    return {
        "release_id": release_id,
        "title": title,
        "date": date,
        "country": country,
        "status": status,
        "release_group_id": group,
        "release_group_title": group_title or title,
        "release_group_first_release_date": group_date or date,
        "primary_type": primary,
        "secondary_types": list(secondary),
        **({} if credit is None else {"artist_credit": credit}),
    }


def _copy(
    factory: Any,
    folder: Path,
    name: str,
    *,
    title: str,
    artist: str,
    album: str,
    album_artist: str,
    date: str | None,
    decided_at: datetime,
    items: Sequence[int] | None = None,
    duration: float = 200.0,
    recording: str | None = None,
    release: str | None = None,
    releases: Sequence[dict[str, Any]] = (),
    summary: str = "Deep Research.",
    verified: bool = False,
    candidate_album: str | None = None,
) -> str:
    """One approved copy (a written MusicBrainz candidate, or "Verified correct as is") with its
    fingerprint, identification run and, with ``releases``, the stored recording payload."""

    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.mp3"
    path.write_bytes(b"ID3 synthetic " + name.encode())
    recording = recording or f"0000{zlib.crc32(name.encode()):08x}-0000-4000-8796-000000000001"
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
            duration_seconds=duration,
            artwork_count=0,
        )
        session.add(record)
        session.flush()
        stored = IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=record.id,
            fingerprint_payload=_print(items or _items(name)),
            duration_seconds=duration,
            generated_at=_NOW,
        )
        run_id = str(uuid.uuid4())
        session.add(
            IdentificationRunModel(
                id=run_id,
                inventory_record_id=record.id,
                fingerprint_id=stored.id,
                source_size_bytes=1,
                source_modified_time_ns=1,
                resolver_version="40",
                scoring_policy_version="test",
                status="completed",
                created_at=decided_at,
            )
        )
        session.flush()
        if releases:
            session.add(
                ProviderResultModel(
                    id=str(uuid.uuid4()),
                    identification_run_id=run_id,
                    provider_lookup_job_id=None,
                    provider="musicbrainz",
                    result_kind="recording",
                    external_id=recording,
                    payload=json.dumps(
                        {
                            "recording_id": recording,
                            "title": title,
                            "artist_credit": artist,
                            "artist_identities": [],
                            "releases": list(releases),
                        }
                    ),
                    from_cache=False,
                    retrieved_at=decided_at,
                )
            )
        candidate_id = str(uuid.uuid4())
        session.add(
            IdentificationCandidateModel(
                id=candidate_id,
                inventory_record_id=record.id,
                identification_run_id=run_id,
                provider="musicbrainz-deep-research",
                provider_recording_id=recording,
                provider_release_id=release,
                title=title,
                artist=artist,
                album=candidate_album or album,
                album_artist=album_artist,
                original_release_date=date,
                confidence_score=0.95,
                rank=1,
                status="rejected" if verified else "applied",
                query_summary=summary,
                retrieved_at=decided_at,
            )
        )
        session.flush()
        if verified:
            session.add(
                ReviewDecisionModel(
                    id=str(uuid.uuid4()),
                    batch_id=str(uuid.uuid4()),
                    inventory_record_id=record.id,
                    candidate_id=candidate_id,
                    path=str(path),
                    decision="kept_unresolved",
                    reason="Verified correct as is",
                    provider="musicbrainz-deep-research",
                    provider_recording_id=recording,
                    proposed_title=title,
                    proposed_artist=artist,
                    proposed_album=album,
                    confidence_score=0.5,
                    decided_at=decided_at,
                    origin="manual",
                )
            )
        session.commit()
    return str(path)


def _editions(factory: Any, group: str, editions: Sequence[dict[str, Any]]) -> None:
    with factory() as session:
        session.add(
            ProviderCacheEntryModel(
                provider="musicbrainz",
                cache_key=f"release-group-editions:v2:{group}",
                payload=json.dumps({"editions": list(editions)}),
                retrieved_at=_NOW,
            )
        )
        session.commit()


def _audit(factory: Any, settings: UserSettings | None = None) -> dict[str, Any]:
    operations = ApprovedContradictionOperations(_Service(factory, settings))  # type: ignore[arg-type]
    return operations.audit()


def _by_path(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["path"]: item for item in result["items"]}


# ---- pure helpers ------------------------------------------------------------------------------


def test_implausible_dates() -> None:
    # A promotional pressing never dates an album (ruling x).
    assert implausible_date_reason("2001", status="Promotion", country="GB") == "promotion"
    # This Is Me...Then's no-country 2001-01-01 before the 2002-11-19 US release.
    assert (
        implausible_date_reason(
            "2001-01-01", status="Official", country=None, other_official_dates=["2002-11-19"]
        )
        == "placeholder"
    )
    # The Romantics' worldwide 1979-01-01 digital entry, the LP of 1980.
    assert (
        implausible_date_reason(
            "1979-01-01", status="Official", country="XW", other_official_dates=["1980-01"]
        )
        == "placeholder"
    )
    # Breakaway's lone "2003" edition, every other one 2004-11-30 or later.
    assert (
        implausible_date_reason(
            "2003", status="Official", country="US", other_official_dates=["2004-11-30"]
        )
        == "lone_outlier"
    )
    # Another source supporting MusicBrainz's date keeps it; so does a same-year edition.
    assert (
        implausible_date_reason(
            "2003", status="Official", country="US", other_official_dates=["2004-11-30"],
            supported=True,
        )
        is None
    )  # fmt: skip
    assert (
        implausible_date_reason(
            "1994-03-15", status="Official", country="US", other_official_dates=["1994-04-01"]
        )
        is None
    )


def test_printed_titles() -> None:
    # Ruling de: look-alikes normalized; another script's stylization reads the group title.
    assert printed_title("Your Hit Parade\N{RATIO} The Early '60s") == (
        "Your Hit Parade: The Early '60s"
    )
    assert is_other_script_stylization("ΚΕΦΑΛΗΞΘ", "Psalm 69")
    assert printed_title("ΚΕΦΑΛΗΞΘ", group_title="Psalm 69") == "Psalm 69"
    group = "Bridge of Spies / T\N{RIGHT SINGLE QUOTATION MARK}Pau"
    assert printed_title("Bridge of Spies", group_title=group) == "Bridge of Spies"


def test_group_dates_set_aside_a_placeholder_group_date() -> None:
    dates = group_dates(
        [
            _release("r1", "This Is Me... Then", "2001-01-01", group="g", country=None),
            _release("r2", "This Is Me... Then", "2002-11-19", group="g"),
        ],
        "2001-01-01",
    )
    assert dates.first == "2002-11-19" and dates.set_aside == "2001-01-01"
    assert dates.reason == "placeholder"


def test_facts_name_the_original_edition_title_and_a_bonus_track() -> None:
    payload = {
        "recording_id": "rec",
        "title": "Wonderful Song",
        "releases": [
            _release(
                "r-1993", "McCartney II (Remastered)", "1993-06-01", group="g-mc2",
                group_title="McCartney II", group_date="1980-05-16", country="GB",
            ),
        ],
    }  # fmt: skip
    facts = facts_from_payload(payload, "r-1993")
    assert facts is not None
    assert facts.bonus_edition is True and facts.bonus_basis == "dates"
    assert facts.first_date == "1980-05-16"
    assert facts.recording_first_date == "1993-06-01"
    # A research mark says so too; a cached tracklist of the first year says the opposite.
    marked = facts_from_payload(payload, "r-1993", summary=BONUS_EDITION_TRACK_MARKER)
    assert marked is not None and marked.bonus_basis == "research"
    on_original = facts_from_payload(
        payload,
        "r-1993",
        title="Wonderful Song",
        editions=[
            {"release_id": "r-1980", "date": "1980-05-16", "tracks": [[1, 9, 3, "Wonderful Song",
                                                                       "other", None]]},
        ],
    )  # fmt: skip
    assert on_original is not None and on_original.bonus_edition is False


def test_pair_identity_finds_a_tape_rip_and_no_chain() -> None:
    base = _items("base", 900)
    lead_in = _items("lead", 40) + base[:860]
    drifted = [value for index, value in enumerate(lead_in) if index % 200 != 100]
    tape = decompress_fingerprint(_print(drifted))
    original = decompress_fingerprint(_print(base))
    pair = pair_identity(original, tape, left_seconds=200.0, right_seconds=205.0)
    assert pair.kind in {"match", "tape_rip"}
    other = decompress_fingerprint(_print(_items("another recording", 900)))
    assert pair_identity(original, other, left_seconds=200.0, right_seconds=200.0).kind == (
        "different"
    )


# ---- spelling: the release group's title, never the Library's majority -------------------------


def test_the_duke_of_earl_takes_the_release_group_title(factory: Any, tmp_path: Path) -> None:
    """56 of the 77 wrong spelling proposals were case-only toward the Library's raw majority.
    The release group's original edition is spelled "The Duke of Earl"; one copy was written
    from a release spelled "The Duke Of Earl" and the Library's majority agrees with it."""

    shared = _items("duke of earl")
    group = [
        _release("r-us", "The Duke of Earl", "1962-03", group="g-duke"),
        _release(
            "r-cd", "The Duke Of Earl", "1990", group="g-duke", group_title="The Duke of Earl"
        ),
    ]  # fmt: skip
    good = _copy(
        factory, tmp_path / "a", "good", title="Duke of Earl", artist="Gene Chandler",
        album="The Duke of Earl", album_artist="Gene Chandler", date="1962-03",
        decided_at=_EARLY, items=shared, release="r-us", releases=group,
    )  # fmt: skip
    cased = _copy(
        factory, tmp_path / "b", "cased", title="Duke of Earl", artist="Gene Chandler",
        album="The Duke Of Earl", album_artist="Gene Chandler", date="1962-03",
        decided_at=_LATE, items=shared, release="r-cd", releases=group,
    )  # fmt: skip

    result = _audit(factory)

    items = _by_path(result)
    assert good not in items
    item = items[cased]
    assert item["reasons"] == ["album_spelling"]
    assert item["proposed"]["album"] == "The Duke of Earl"
    assert item["spelling_basis"] == {"album": "original_edition_title"}
    # 0.7.94 (tags) proposed the deciding copy's own release title.
    old = _by_path(_audit(factory, _TAGS))
    assert all(
        (entry["proposed"] or {}).get("album") != "The Duke of Earl" or entry["path"] != cased
        for entry in old.values()
    )


def test_born_to_do_it_takes_the_original_edition_not_one_release(
    factory: Any, tmp_path: Path
) -> None:
    shared = _items("born to do it")
    group = [
        _release("r-uk", "Born to Do It", "2000-08-14", group="g-btdi", country="GB"),
        _release("r-us", "Born To Do It", "2001-07-17", group="g-btdi",
                 group_title="Born to Do It"),
    ]  # fmt: skip
    first = _copy(
        factory, tmp_path / "a", "first", title="Fill Me In", artist="Craig David",
        album="Born to Do It", album_artist="Craig David", date="2000-08-14",
        decided_at=_EARLY, items=shared, release="r-uk", releases=group,
    )  # fmt: skip
    latest = _copy(
        factory, tmp_path / "b", "latest", title="Fill Me In", artist="Craig David",
        album="Born To Do It", album_artist="Craig David", date="2000-08-14",
        decided_at=_LATE, items=shared, release="r-us", releases=group,
    )  # fmt: skip

    items = _by_path(_audit(factory))

    assert first not in items
    assert items[latest]["proposed"]["album"] == "Born to Do It"


def test_a_ratio_colon_in_a_release_title_is_normalized(factory: Any, tmp_path: Path) -> None:
    shared = _items("crow city of angels")
    group = [
        _release(
            "r-1", "The Crow\N{RATIO} City of Angels", "1996-07-23", group="g-crow",
            primary="Album", secondary=("Soundtrack",), credit="Various Artists",
        ),
    ]  # fmt: skip
    _copy(
        factory, tmp_path / "a", "va", title="Paper Dress", artist="Toadies",
        album="The Crow: City of Angels", album_artist="Various Artists", date="1996-07-23",
        decided_at=_EARLY, items=shared, release="r-1", releases=group,
        summary="Deep Research. original soundtrack",
    )  # fmt: skip
    looked = _copy(
        factory, tmp_path / "b", "lookalike", title="Paper Dress", artist="Toadies",
        album="The Crow\N{RATIO} City of Angels", album_artist="Various Artists",
        date="1996-07-23", decided_at=_LATE, items=shared, release="r-1", releases=group,
    )  # fmt: skip

    result = _audit(factory)

    proposals = [item["proposed"]["album"] for item in result["items"] if item["proposed"]]
    assert all("\N{RATIO}" not in album for album in proposals)
    if looked in _by_path(result):
        assert _by_path(result)[looked]["proposed"]["album"] == "The Crow: City of Angels"


# ---- dates: never cut to a year, never a promotional or placeholder date -----------------------


def test_a_precise_date_is_never_cut_to_a_year(factory: Any, tmp_path: Path) -> None:
    shared = _items("precise")
    album = [_release("r-a", "The Album", "1994-09-13", group="g-album", group_date="1994")]
    precise = _copy(
        factory, tmp_path / "a", "precise", title="Song", artist="Act", album="The Album",
        album_artist="Act", date="1994-09-13", decided_at=_EARLY, items=shared,
        release="r-a", releases=album,
    )  # fmt: skip
    _copy(
        factory, tmp_path / "b", "year", title="Song", artist="Act", album="The Album",
        album_artist="Act", date="1994", decided_at=_LATE, items=shared, release="r-a",
        releases=album,
    )  # fmt: skip
    moved = _copy(
        factory, tmp_path / "c", "hits", title="Song", artist="Act", album="Greatest Hits",
        album_artist="Act", date="1994-09-13", decided_at=_MIDDLE, items=shared,
    )  # fmt: skip

    items = _by_path(_audit(factory))

    assert precise not in items  # 1994-09-13 is never "corrected" to 1994
    assert items[moved]["proposed"] == {
        "album": "The Album",
        "album_artist": "Act",
        "date": "1994-09-13",
    }


def test_van_halen_1984_is_not_1983(factory: Any, tmp_path: Path) -> None:
    """An edition proposal followed a copy dated 1983 (a misdated entry); the release group's
    first plausible date is 1984-01-09."""

    shared = _items("jump")
    group = [
        _release("r-84", "1984", "1984-01-09", group="g-1984"),
        _release("r-83", "1984", "1983-01-01", group="g-1984", country="XW",
                 group_date="1983-01-01"),
    ]  # fmt: skip
    right = _copy(
        factory, tmp_path / "a", "right", title="Jump", artist="Van Halen", album="1984",
        album_artist="Van Halen", date="1984-01-09", decided_at=_LATE, items=shared,
        release="r-84", releases=group,
    )  # fmt: skip
    wrong = _copy(
        factory, tmp_path / "b", "wrong", title="Jump", artist="Van Halen", album="1984",
        album_artist="Van Halen", date="1983", decided_at=_EARLY, items=shared,
        release="r-83", releases=group,
    )  # fmt: skip

    items = _by_path(_audit(factory))

    assert right not in items
    assert items[wrong]["reasons"] == ["edition"]
    assert items[wrong]["proposed"]["date"] == "1984-01-09"


# ---- roles from MusicBrainz's release group, not the tags --------------------------------------


def test_maximum_joy_is_a_compilation_although_tagged_with_the_act(
    factory: Any, tmp_path: Path
) -> None:
    shared = _items("relax")
    single = _copy(
        factory, tmp_path / "a", "single", title="Relax", artist="Frankie Goes to Hollywood",
        album="Relax", album_artist="Frankie Goes to Hollywood", date="1983-10-24",
        decided_at=_EARLY, items=shared, release="r-single",
        releases=[_release("r-single", "Relax", "1983-10-24", group="g-relax",
                           primary="Single", country="GB")],
    )  # fmt: skip
    joy = _copy(
        factory, tmp_path / "b", "joy", title="Relax", artist="Frankie Goes to Hollywood",
        album="Maximum Joy", album_artist="Frankie Goes to Hollywood", date="2000",
        decided_at=_LATE, items=shared, release="r-joy",
        releases=[_release("r-joy", "Maximum Joy", "2000", group="g-joy",
                           secondary=("Compilation",), country="GB")],
    )  # fmt: skip

    items = _by_path(_audit(factory))

    assert single not in items
    assert items[joy]["proposed"]["album"] == "Relax"
    assert items[joy]["role"] == "compilation"
    # By the tags (0.7.94) Maximum Joy looked like the act's album.
    old = _by_path(_audit(factory, _TAGS))
    assert old[joy]["role"] == "artist_album"


def test_saturday_night_fever_tagged_with_the_act_is_various_artists(
    factory: Any, tmp_path: Path
) -> None:
    shared = _items("if i can't have you")
    snf = _copy(
        factory, tmp_path / "a", "snf", title="If I Can't Have You", artist="Yvonne Elliman",
        album="Saturday Night Fever", album_artist="Yvonne Elliman", date="1977-11-15",
        decided_at=_LATE, items=shared, release="r-snf",
        releases=[_release("r-snf", "Saturday Night Fever", "1977-11-15", group="g-snf",
                           secondary=("Soundtrack",), credit="Various Artists")],
    )  # fmt: skip
    night = _copy(
        factory, tmp_path / "b", "night", title="If I Can't Have You", artist="Yvonne Elliman",
        album="Night Flight", album_artist="Yvonne Elliman", date="1978",
        decided_at=_EARLY, items=shared, release="r-night",
        releases=[_release("r-night", "Night Flight", "1978", group="g-night")],
    )  # fmt: skip

    items = _by_path(_audit(factory))

    assert night not in items  # the first artist album decides (the VA-originals rule)
    assert items[snf]["proposed"]["album"] == "Night Flight"
    old = _by_path(_audit(factory, _TAGS))
    assert old[night]["proposed"]["album"] == "Saturday Night Fever"


def test_aaliyah_try_again_bonus_edition_does_not_count(factory: Any, tmp_path: Path) -> None:
    """Ruling a's own example: the album carries "Try Again" only on some editions."""

    shared = _items("try again")
    romeo = _copy(
        factory, tmp_path / "a", "romeo", title="Try Again", artist="Aaliyah",
        album="Romeo Must Die", album_artist="Various Artists", date="2000-03-21",
        decided_at=_EARLY, items=shared, release="r-romeo",
        releases=[_release("r-romeo", "Romeo Must Die", "2000-03-21", group="g-romeo",
                           secondary=("Soundtrack",), credit="Various Artists")],
    )  # fmt: skip
    album = _copy(
        factory, tmp_path / "b", "aaliyah", title="Try Again", artist="Aaliyah",
        album="Aaliyah", album_artist="Aaliyah", date="2001-07-17", decided_at=_LATE,
        items=shared, release="r-intl", summary="Deep Research. " + BONUS_EDITION_TRACK_MARKER,
        releases=[_release("r-intl", "Aaliyah", "2001-07-17", group="g-aaliyah",
                           group_date="2001-07-07", country="GB")],
    )  # fmt: skip

    items = _by_path(_audit(factory))

    assert romeo not in items
    assert items[album]["role"] == "bonus_edition"
    assert items[album]["proposed"]["album"] == "Romeo Must Die"


def test_a_later_edition_bonus_track_does_not_beat_the_single(factory: Any, tmp_path: Path) -> None:
    """McCartney II's bonus tracks: the recording joined the album only on the 1993 reissue."""

    shared = _items("wonderful christmastime")
    single = _copy(
        factory, tmp_path / "a", "single", title="Wonderful Christmastime",
        artist="Paul McCartney", album="Wonderful Christmastime", album_artist="Paul McCartney",
        date="1979-11-16", decided_at=_EARLY, items=shared, release="r-single",
        releases=[_release("r-single", "Wonderful Christmastime", "1979-11-16",
                           group="g-wc", primary="Single", country="GB")],
    )  # fmt: skip
    reissue = _copy(
        factory, tmp_path / "b", "reissue", title="Wonderful Christmastime",
        artist="Paul McCartney", album="McCartney II", album_artist="Paul McCartney",
        date="1980", decided_at=_LATE, items=shared, release="r-1993",
        releases=[_release("r-1993", "McCartney II", "1993-06-01", group="g-mc2",
                           group_date="1980-05-16", country="GB")],
    )  # fmt: skip

    items = _by_path(_audit(factory))

    assert single not in items
    assert items[reissue]["proposed"]["album"] == "Wonderful Christmastime"
    old = _by_path(_audit(factory, _TAGS))
    assert old[single]["proposed"]["album"] == "McCartney II"


def test_lets_stay_together_album_is_an_album_and_its_date_the_albums(
    factory: Any, tmp_path: Path
) -> None:
    shared = _items("let's stay together")
    album = _copy(
        factory, tmp_path / "a", "album", title="Let's Stay Together", artist="Al Green",
        album="Let's Stay Together", album_artist="Al Green", date="1971", decided_at=_EARLY,
        items=shared, release="r-lp",
        releases=[_release("r-lp", "Let's Stay Together", "1972-01", group="g-lp")],
    )  # fmt: skip
    hits = _copy(
        factory, tmp_path / "b", "hits", title="Let's Stay Together", artist="Al Green",
        album="Greatest Hits", album_artist="Al Green", date="1975", decided_at=_LATE,
        items=shared, release="r-hits",
        releases=[_release("r-hits", "Greatest Hits", "1975", group="g-hits",
                           secondary=("Compilation",))],
    )  # fmt: skip

    items = _by_path(_audit(factory))

    assert items[hits]["proposed"] == {
        "album": "Let's Stay Together",
        "album_artist": "Al Green",
        "date": "1972-01",
    }
    # The album copy itself carried the single's 1971: the album's date replaces it.
    assert items[album]["reasons"] == ["edition"]
    assert items[album]["proposed"]["date"] == "1972-01"


# ---- recordings: a direct aligned match for every pair ------------------------------------------


def test_no_chain_through_a_third_copy(factory: Any, tmp_path: Path) -> None:
    """A matches B and B matches C, but A and C are different recordings (CSN's 9:02 and 7:28
    "Woodstock"): A is never proposed onto C's album or C onto A's."""

    base = _items("woodstock")
    generator = random.Random(7)
    middle: list[int] = []
    far: list[int] = []
    for item in base:
        positions = generator.sample(range(32), 8)
        half = sum(1 << position for position in positions[:4])
        whole = sum(1 << position for position in positions)
        middle.append(item ^ half)  # 4 bits from A and 4 from C: a match with both
        far.append(item ^ whole)  # 8 bits from A: not the same recording
    first = _copy(
        factory, tmp_path / "a", "first", title="Woodstock", artist="Crosby, Stills & Nash",
        album="Four Way Street", album_artist="Crosby, Stills & Nash", date="1971",
        decided_at=_EARLY, items=base,
    )  # fmt: skip
    _copy(
        factory, tmp_path / "b", "middle", title="Woodstock", artist="Crosby, Stills & Nash",
        album="Greatest Hits", album_artist="Crosby, Stills & Nash", date="2005",
        decided_at=_MIDDLE, items=middle,
    )  # fmt: skip
    third = _copy(
        factory, tmp_path / "c", "third", title="Woodstock", artist="Crosby, Stills & Nash",
        album="Deja Vu", album_artist="Crosby, Stills & Nash", date="1970",
        decided_at=_LATE, items=far,
    )  # fmt: skip

    result = _audit(factory)
    items = _by_path(result)

    for path in (first, third):
        item = items.get(path)
        assert (
            item is None
            or item["proposed"] is None
            or item["decided_by_path"]
            not in {
                first,
                third,
            }
        )
    linked = _by_path(_audit(factory, UserSettings(approved_contradictions_identity="linked")))
    assert linked[first]["proposed"]["album"] == "Deja Vu"


def test_a_merged_recording_id_alone_pairs_nothing(factory: Any, tmp_path: Path) -> None:
    recording = "11111111-0000-4000-8796-00000000beef"
    one = _copy(
        factory, tmp_path / "a", "one", title="Silent Night", artist="Bing Crosby",
        album="Merry Christmas", album_artist="Bing Crosby", date="1945", decided_at=_EARLY,
        recording=recording, items=_items("1942 take"),
    )  # fmt: skip
    _copy(
        factory, tmp_path / "b", "two", title="Silent Night", artist="Bing Crosby",
        album="White Christmas", album_artist="Bing Crosby", date="1995", decided_at=_LATE,
        recording=recording, items=_items("1947 take"),
    )  # fmt: skip

    result = _audit(factory)

    assert one not in _by_path(result)
    assert result["different_recordings"] >= 1


# ---- ruling cy: copies inside complete album rips ----------------------------------------------


def _rip(factory: Any, folder: Path, album: str, album_artist: str, count: int = 6) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    with factory() as session:
        for index in range(count):
            path = folder / f"track-{index}.mp3"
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


def test_a_copy_inside_a_complete_album_rip_is_left_intact(factory: Any, tmp_path: Path) -> None:
    shared = _items("heavy metal")
    rip_folder = tmp_path / "Heavy Metal"
    _rip(factory, rip_folder, "Heavy Metal", "Various Artists")
    inside = _copy(
        factory, rip_folder, "inside", title="Heavy Metal", artist="Sammy Hagar",
        album="Heavy Metal", album_artist="Various Artists", date="1981", decided_at=_EARLY,
        items=shared,
    )  # fmt: skip
    _copy(
        factory, tmp_path / "album", "album", title="Heavy Metal", artist="Sammy Hagar",
        album="Standing Hampton", album_artist="Sammy Hagar", date="1981", decided_at=_LATE,
        items=shared,
    )  # fmt: skip

    result = _audit(factory)
    item = _by_path(result)[inside]
    assert item["album_rip"] is True
    assert item["proposed"] is None and item["review_reason"] == "album_rip"
    assert result["album_rips"] == 1

    rewritten = _by_path(_audit(factory, UserSettings(approved_copy_album_rips="rewrite")))
    assert rewritten[inside]["album_rip"] is True
    assert rewritten[inside]["proposed"]["album"] == "Standing Hampton"


# ---- ruling cz: copies 4-6 s longer without a fingerprint match --------------------------------


def test_a_longer_tape_rip_is_writeable_or_held(factory: Any, tmp_path: Path) -> None:
    album = _copy(
        factory, tmp_path / "a", "album", title="A Whiter Shade of Pale", artist="Procol Harum",
        album="Procol Harum", album_artist="Procol Harum", date="1967", decided_at=_LATE,
        items=_items("studio master"), duration=244.0,
    )  # fmt: skip
    tape = _copy(
        factory, tmp_path / "b", "tape", title="A Whiter Shade of Pale", artist="Procol Harum",
        album="Radio Hits", album_artist="Various Artists", date="1990", decided_at=_EARLY,
        items=_items("radio tape"), duration=249.0,
    )  # fmt: skip

    items = _by_path(_audit(factory))
    assert album not in items
    assert items[tape]["basis"] == "tape_rip_length"
    assert items[tape]["proposed"]["album"] == "Procol Harum"

    held = _by_path(_audit(factory, UserSettings(approved_longer_copy_no_fingerprint="hold")))
    assert held[tape]["proposed"] is None
    assert held[tape]["review_reason"] == "longer_copy_unconfirmed"


# ---- ruling dd: approved regional twins ---------------------------------------------------------


def _twins(factory: Any, tmp_path: Path) -> tuple[str, str]:
    shared = _items("hocus pocus")
    group = [
        _release("r-nl", "Moving Waves", "1971-10", group="g-focus", country="NL"),
        _release("r-us", "Focus II", "1972", group="g-focus", group_title="Moving Waves"),
    ]  # fmt: skip
    waves = _copy(
        factory, tmp_path / "a", "waves", title="Hocus Pocus", artist="Focus",
        album="Moving Waves", album_artist="Focus", date="1971-10", decided_at=_LATE,
        items=shared, release="r-nl", releases=group,
    )  # fmt: skip
    focus = _copy(
        factory, tmp_path / "b", "focus", title="Hocus Pocus", artist="Focus",
        album="Focus II", album_artist="Focus", date="1971-10", decided_at=_EARLY,
        items=shared, release="r-us", releases=group,
    )  # fmt: skip
    return waves, focus


def test_regional_twins_whose_editions_may_differ_are_both_kept(
    factory: Any, tmp_path: Path
) -> None:
    waves, focus = _twins(factory, tmp_path)

    result = _audit(factory)

    assert result["items"] == []
    assert result["regional_twins_kept"] == 1
    original = _by_path(_audit(factory, UserSettings(approved_regional_twins="original_edition")))
    assert original[focus]["proposed"]["album"] == "Moving Waves"
    assert waves not in original


def test_regional_twins_of_one_edition_follow_the_original(factory: Any, tmp_path: Path) -> None:
    waves, focus = _twins(factory, tmp_path)
    tracks = [[1, 6, 1, "Hocus Pocus", "x", None], [1, 6, 2, "Le Clochard", "y", None]]
    _editions(
        factory,
        "g-focus",
        [
            {"release_id": "r-nl", "date": "1971-10", "tracks": tracks},
            {"release_id": "r-us", "date": "1972", "tracks": tracks},
        ],
    )

    items = _by_path(_audit(factory))

    assert waves not in items
    assert items[focus]["proposed"]["album"] == "Moving Waves"
    assert items[focus]["spelling_basis"] == {"album": "original_edition_title"}

    kept = _audit(factory, UserSettings(approved_regional_twins="keep_written"))
    assert kept["items"] == []


def test_regional_twins_of_two_release_groups_are_kept(factory: Any, tmp_path: Path) -> None:
    """Soul II Soul: Club Classics Vol. One (GB, 1989) and Keep On Movin' (US, 1989)."""

    shared = _items("back to life")
    _copy(
        factory, tmp_path / "a", "uk", title="Back to Life", artist="Soul II Soul",
        album="Club Classics Vol. One", album_artist="Soul II Soul", date="1989-04-10",
        decided_at=_LATE, items=shared, release="r-uk",
        releases=[_release("r-uk", "Club Classics Vol. One", "1989-04-10", group="g-uk",
                           country="GB")],
    )  # fmt: skip
    _copy(
        factory, tmp_path / "b", "us", title="Back to Life", artist="Soul II Soul",
        album="Keep On Movin'", album_artist="Soul II Soul", date="1989-06",
        decided_at=_EARLY, items=shared, release="r-us",
        releases=[_release("r-us", "Keep On Movin'", "1989-06", group="g-us", country="US")],
    )  # fmt: skip

    result = _audit(factory)

    assert result["items"] == []
    assert result["regional_twins_kept"] == 1


# ---- ruling de: another script's stylization ----------------------------------------------------


def test_psalm_69_reads_the_release_group_title(factory: Any, tmp_path: Path) -> None:
    shared = _items("jesus built my hotrod")
    group = [
        _release("r-psalm", "ΚΕΦΑΛΗΞΘ", "1992-07-14", group="g-psalm", group_title="Psalm 69"),
    ]
    _copy(
        factory, tmp_path / "a", "greek", title="Jesus Built My Hotrod", artist="Ministry",
        album="Psalm 69", album_artist="Ministry", date="1992-07-14", decided_at=_LATE,
        items=shared, release="r-psalm", releases=group,
    )  # fmt: skip
    cased = _copy(
        factory, tmp_path / "b", "cased", title="Jesus Built My Hotrod", artist="Ministry",
        album="PSALM 69", album_artist="Ministry", date="1992-07-14", decided_at=_EARLY,
        items=shared, release="r-psalm", releases=group,
    )  # fmt: skip

    items = _by_path(_audit(factory))

    assert items[cased]["proposed"]["album"] == "Psalm 69"
    assert all("ΚΕΦΑΛ" not in (item["proposed"] or {}).get("album", "") for item in items.values())
