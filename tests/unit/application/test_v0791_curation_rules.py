"""0.7.91: rules (ay)-(bn) (second set), each the default
of a setting.

The fixtures are synthetic MusicBrainz data shaped like real library examples: Kenny Rogers' "Lady"
(az), *NSYNC's US edition (ba), the machine-renamed chart files (bb), an "instrumental" file name
(bc), Bill Parsons' "All American Boy" (bd), QB's Finest (be), Foo Fighters' "Have a Cigar" (bf),
Herman's Hermits (bg), "Magic Carpet Ride" (bh), Devon'e "Energy" (bi), "Santa Baby" (bj), Kitty
Wells' Country Hit Parade (bk), James Brown's "Night Train" (bl), Christmas With Marty Robbins (bm)
and Neil Sedaka's orchestra credit (bn). No provider is contacted.
"""

from __future__ import annotations

import random
import uuid
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from tests.temporary_inventory import TemporaryInventory, temporary_inventory
from tests.unit.application.test_v0784_curation_rules import (
    _NOW,
    _Bands,
    _Catalog,
    _marked,
    _NoCatalogs,
    _proposal,
    _recording,
    _release,
    _research,
)

from beatneat.application.credit_spelling import LibraryArtistSpellings, library_credit_spelling
from beatneat.application.deep_research_service import (
    DEEP_RESEARCH_RESOLVER_VERSION,
    DeepResearchService,
    _folder_names_tags,
    _is_main_edition,
    _library_copy_settles,
    _original_edition_position,
    _with_edition_only_release,
    _within_main_edition_years,
    curation_rules_0791_may_change,
    settled_deep_research_resolver_versions,
)
from beatneat.application.library_copies import ApprovedCopy, approved_copies
from beatneat.application.provider_runtime import album_choice_policy
from beatneat.application.release_policy import (
    ALBUM_BEFORE_SINGLE_FIRST_MARKER,
    ALBUM_BEFORE_SINGLE_REVIEW_MARKER,
    ALBUM_CHOICE_RESEARCH_FIELDS,
    B_SIDE_SINGLE_MARKER,
    BONUS_EDITION_TRACK_MARKER,
    COUNTRY_EDITIONS_REVIEW_MARKER,
    CREDITED_NAME_MARKER,
    DEBUT_SINGLES_COLLECTION_MARKER,
    DEFAULT_ALBUM_CHOICE_POLICY,
    EDITION_ONLY_RELEASE_MARKER,
    HITS_COLLECTION_DEBUT_MARKER,
    INSTRUMENTAL_FILE_NAME_MARKER,
    LATER_MAIN_EDITION_ORIGINAL_DATE_MARKER,
    LIBRARY_COPIES_DISAGREE_MARKER,
    LIBRARY_COPY_SETTLED_MARKER,
    LIBRARY_COPY_UNCORROBORATED_MARKER,
    LIBRARY_FINGERPRINT_IDENTITY_MARKER,
    MACHINE_RENAMED_FILE_NAME_MARKER,
    NEW_MIX_RERELEASE_DATE_MARKER,
    ORIGINAL_COUNTRY_EDITION_MARKER,
    ORIGINAL_EDITION_POSITION_MARKER,
    ORIGINAL_LP_YEAR_KEPT_MARKER,
    ORIGINAL_SINGLE_MARKER,
    PERFORMER_NAME_MARKER,
    SHOWCASE_GROUP_ALBUM_MARKER,
    UNORDERED_SINGLE_COMPILATION_REVIEW_MARKER,
    UNORDERED_SINGLE_COMPILATION_SINGLE_MARKER,
    UNORDERED_SINGLE_HITS_COLLECTION_REVIEW_MARKER,
    UNORDERED_SINGLE_HITS_COLLECTION_SINGLE_MARKER,
    VA_LIBRARY_COPY_NOT_EVIDENCE_MARKER,
    VA_ORIGINAL_MARKER,
    AlbumChoicePolicy,
    is_showcase_group_album,
    release_date_order,
    showcase_group_name,
)
from beatneat.automation.service import _candidate_fingerprint_confirms
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import CandidateEvidenceModel, IdentificationCandidateModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.chromaprint import compress_fingerprint
from beatneat.domain.curation_rules_0791 import (
    is_extra_track,
    is_two_title_lp,
    names_extra_track_the_song_does_not,
    version_word,
    without_placeholder,
)
from beatneat.domain.identification import CandidateProposal
from beatneat.providers.musicbrainz import (
    MusicBrainzArtistIdentity,
    MusicBrainzEdition,
    MusicBrainzEditionTrack,
)
from beatneat.providers.musicbrainz_bands import parse_band_memberships

# setting: (default, alternatives) of the rulings research reads.
RULINGS: dict[str, tuple[str, tuple[str, ...]]] = {
    "album_choice_unordered_single_hits_collection": ("single", ("hits_collection", "review")),
    "album_choice_later_main_edition_date": ("original_album_date", ("edition_date",)),
    "album_choice_machine_renamed_file_name": ("tags_and_folder", ("file_name",)),
    "album_choice_instrumental_file_name": ("hold_for_listen", ("tags",)),
    "album_choice_credited_name": ("credited_name", ("performer",)),
    "album_choice_showcase_group_album": ("group_album", ("various_artists",)),
    "album_choice_debut_edition_country": ("original_country", ("earliest_date", "review")),
    "album_choice_new_mix_rerelease": ("own_date", ("original_date",)),
    "album_choice_va_library_copy_evidence": ("research_artist_original", ("keep_with_copy",)),
    "album_choice_unordered_single_compilation": ("single", ("compilation", "review")),
    "album_choice_debut_singles_collection": ("artist_album", ("collection",)),
    "album_choice_album_before_single": ("album", ("single", "review")),
    "album_choice_reissue_only_catalog_date": ("original_lp_year", ("catalog_date",)),
    "album_choice_library_fingerprint_holds": ("settle", ("report", "off")),
    "album_choice_track_position_edition": ("original_edition", ("proposed_release",)),
}


def test_the_defaults_are_the_rulings_and_keep_the_stamp() -> None:
    settings = UserSettings()
    policy = album_choice_policy(settings)
    for field, (default, alternatives) in RULINGS.items():
        assert getattr(settings, field) == default, field
        name = field.removeprefix("album_choice_")
        assert name in ALBUM_CHOICE_RESEARCH_FIELDS
        assert getattr(policy, name) == default
        for alternative in alternatives:
            changed = album_choice_policy(UserSettings(**{field: alternative}))
            assert getattr(changed, name) == alternative
            assert changed.research_stamp() not in {"", policy.research_stamp()}
    assert policy.research_stamp() == DEFAULT_ALBUM_CHOICE_POLICY.research_stamp() == ""
    assert settings.album_artist_accompaniment_credit == "plain_name"
    assert settings.approved_copy_contradictions == "rewrite_follow_up"
    assert settings.approved_album_spelling == "library_majority"


# ---- ruling az: a single and the hits collection that introduced the song, unorderable ----------


def _lady(single: str = "1980", collection: str = "1980") -> _Catalog:
    return _Catalog(
        _recording(
            1,
            "Lady",
            "Kenny Rogers",
            _release("Lady", single, primary="Single", credit="Kenny Rogers", group="group-lady"),
            _release(
                "Kenny Rogers' Greatest Hits", collection, "Compilation", credit="Kenny Rogers",
                group="group-kr-hits",
            ),
        )
    )  # fmt: skip


def _research_lady(catalog: _Catalog, policy: AlbumChoicePolicy | None = None) -> list[Any]:
    return _research(
        catalog, title="Lady", artist="Kenny Rogers", album="Love Songs of the 80s",
        policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip


def test_ruling_az_an_unorderable_single_beats_the_hits_collection() -> None:
    candidates = _research_lady(_lady())

    first = candidates[0]
    assert first.album == "Lady"
    assert ORIGINAL_SINGLE_MARKER in first.query_summary
    assert UNORDERED_SINGLE_HITS_COLLECTION_SINGLE_MARKER in first.query_summary
    assert all(item.album != "Kenny Rogers' Greatest Hits" for item in candidates)


def test_ruling_az_hits_collection_and_review() -> None:
    collection = _research_lady(
        _lady(), AlbumChoicePolicy(unordered_single_hits_collection="hits_collection")
    )
    assert collection[0].album == "Kenny Rogers' Greatest Hits"
    assert HITS_COLLECTION_DEBUT_MARKER in collection[0].query_summary
    assert all(
        UNORDERED_SINGLE_HITS_COLLECTION_SINGLE_MARKER not in item.query_summary
        for item in collection
    )

    held = _research_lady(_lady(), AlbumChoicePolicy(unordered_single_hits_collection="review"))
    assert {item.album for item in held} >= {"Lady", "Kenny Rogers' Greatest Hits"}
    for item in held:
        assert UNORDERED_SINGLE_HITS_COLLECTION_REVIEW_MARKER in item.query_summary


@pytest.mark.parametrize(
    ("single", "collection", "album"),
    [
        # The single came first by month: ruling j (the single) as before.
        ("1980-09", "1980-10", "Lady"),
        # The collection came first: ruling c (the collection) as before.
        ("1980-11", "1980-10", "Kenny Rogers' Greatest Hits"),
    ],
)
def test_ruling_az_orderable_dates_keep_rulings_j_and_c(
    single: str, collection: str, album: str
) -> None:
    candidates = _research_lady(_lady(single, collection))

    assert candidates[0].album == album
    assert all(
        UNORDERED_SINGLE_HITS_COLLECTION_SINGLE_MARKER not in item.query_summary
        for item in candidates
    )


# ---- ruling bj: a single and a Various Artists compilation the dates cannot order --------------


def _santa_baby(compilation: str = "2005") -> _Catalog:
    return _Catalog(
        _recording(
            4,
            "Santa Baby",
            "The Pussycat Dolls",
            _release(
                "Stickwitu", "2005", primary="Single", credit="The Pussycat Dolls",
                group="group-stickwitu",
            ),
            _release(
                "Sweet Tracks 2005", compilation, "Compilation", credit="Various Artists",
                group="group-sweet-tracks",
            ),
        )
    )  # fmt: skip


def _research_santa(catalog: _Catalog, policy: AlbumChoicePolicy | None = None) -> list[Any]:
    return _research(
        catalog, title="Santa Baby", artist="The Pussycat Dolls", album="Sweet Tracks 2005",
        policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip


def test_ruling_bj_the_single_beats_an_unorderable_compilation() -> None:
    candidates = _research_santa(_santa_baby())

    first = candidates[0]
    assert first.album == "Stickwitu"
    assert B_SIDE_SINGLE_MARKER in first.query_summary
    assert UNORDERED_SINGLE_COMPILATION_SINGLE_MARKER in first.query_summary
    assert all(item.album != "Sweet Tracks 2005" for item in candidates)


def test_ruling_bj_compilation_and_review() -> None:
    compilation = _research_santa(
        _santa_baby(), AlbumChoicePolicy(unordered_single_compilation="compilation")
    )
    assert compilation[0].album == "Sweet Tracks 2005"
    assert compilation[0].album_artist == "Various Artists"
    assert VA_ORIGINAL_MARKER in compilation[0].query_summary

    held = _research_santa(_santa_baby(), AlbumChoicePolicy(unordered_single_compilation="review"))
    assert {item.album for item in held} == {"Stickwitu", "Sweet Tracks 2005"}
    for item in held:
        assert UNORDERED_SINGLE_COMPILATION_REVIEW_MARKER in item.query_summary


def test_ruling_bj_an_earlier_compilation_stays_the_original() -> None:
    candidates = _research_santa(_santa_baby(compilation="2004"))

    assert candidates[0].album == "Sweet Tracks 2005"
    assert all(
        UNORDERED_SINGLE_COMPILATION_SINGLE_MARKER not in item.query_summary for item in candidates
    )


# ---- ruling bk: the act's debut LP of collected singles ------------------------------------------


def _kitty_wells() -> _Catalog:
    return _Catalog(
        _recording(
            5,
            "Makin' Believe",
            "Kitty Wells",
            _release(
                "Makin' Believe", "1955", primary="Single", credit="Kitty Wells",
                group="group-makin-believe",
            ),
            _release(
                "Kitty Wells' Country Hit Parade", "1956", "Compilation", credit="Kitty Wells",
                group="group-country-hit-parade",
            ),
            _release(
                "Kitty Wells' Golden Favorites", "1961", "Compilation", credit="Kitty Wells",
                group="group-golden-favorites",
            ),
        )
    )  # fmt: skip


def _research_kitty(policy: AlbumChoicePolicy | None = None) -> list[Any]:
    return _research(
        _kitty_wells(), title="Makin' Believe", artist="Kitty Wells", album="Country Classics",
        policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip


def test_ruling_bk_the_debut_lp_of_collected_singles_is_the_album() -> None:
    first = _research_kitty()[0]

    assert first.album == "Kitty Wells' Country Hit Parade"
    assert first.original_release_date == "1956"
    assert DEBUT_SINGLES_COLLECTION_MARKER in first.query_summary


def test_ruling_bk_collection_keeps_the_single() -> None:
    candidates = _research_kitty(AlbumChoicePolicy(debut_singles_collection="collection"))

    assert candidates[0].album == "Makin' Believe"
    assert ORIGINAL_SINGLE_MARKER in candidates[0].query_summary
    assert all(DEBUT_SINGLES_COLLECTION_MARKER not in item.query_summary for item in candidates)


# ---- ruling be: a label showcase album credited to a group name ----------------------------------


def _qb_finest() -> _Catalog:
    return _Catalog(
        _recording(
            6,
            "Oochie Wally",
            "QB Finest",
            _release(
                "Nas & Ill Will Records Presents QB's Finest", "2000-12", "Compilation",
                credit="QB Finest", group="group-qb-finest",
            ),
            _release(
                "Oochie Wally", "2001-02", primary="Single", credit="QB Finest",
                group="group-oochie-wally",
            ),
        )
    )  # fmt: skip


def _research_qb(policy: AlbumChoicePolicy | None = None) -> list[Any]:
    return _research(
        _qb_finest(), title="Oochie Wally", artist="QB Finest", album="Hip Hop Hits 2001",
        policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip


def test_ruling_be_the_showcase_album_is_the_groups_album() -> None:
    first = _research_qb()[0]

    assert first.album == "Nas & Ill Will Records Presents QB's Finest"
    assert first.album_artist in {None, "QB Finest"}
    assert SHOWCASE_GROUP_ALBUM_MARKER in first.query_summary


def test_ruling_be_various_artists_is_not_the_groups_album() -> None:
    candidates = _research_qb(AlbumChoicePolicy(showcase_group_album="various_artists"))

    # Released before the single, the LP is still the act's album by ruling bl.
    assert all(SHOWCASE_GROUP_ALBUM_MARKER not in item.query_summary for item in candidates)
    assert ALBUM_BEFORE_SINGLE_FIRST_MARKER in candidates[0].query_summary
    # Without ruling bl either, the single is the album (0.7.90's answer for this credit).
    before = _research_qb(
        AlbumChoicePolicy(showcase_group_album="various_artists", album_before_single="single")
    )
    assert ORIGINAL_SINGLE_MARKER in before[0].query_summary
    assert all(SHOWCASE_GROUP_ALBUM_MARKER not in item.query_summary for item in before)


def test_ruling_be_a_showcase_credited_to_various_artists_counts_too() -> None:
    catalog = _Catalog(
        _recording(
            8,
            "Oochie Wally",
            "QB Finest",
            _release(
                "Nas & Ill Will Records Presents QB's Finest", "2000-12", "Compilation",
                credit="Various Artists", group="group-qb-finest-va",
            ),
        )
    )  # fmt: skip
    first = _research(
        catalog, title="Oochie Wally", artist="QB Finest", album="Hip Hop Hits 2001",
    )[0]  # fmt: skip

    assert first.album == "Nas & Ill Will Records Presents QB's Finest"
    assert first.album_artist != "Various Artists"
    assert SHOWCASE_GROUP_ALBUM_MARKER in first.query_summary
    assert VA_ORIGINAL_MARKER not in first.query_summary


def test_ruling_be_showcase_title_and_group() -> None:
    showcase = _release(
        "Nas & Ill Will Records Presents QB's Finest", "2000", "Compilation",
        credit="Various Artists",
    )  # fmt: skip
    assert showcase_group_name(showcase) == "QB's Finest"
    # The title presents the act's group, whatever MusicBrainz's credit.
    assert is_showcase_group_album(showcase, "QB Finest")
    assert showcase_group_name(_release("Night Train", "1961", credit="James Brown")) is None
    group_credit = _release(
        "Nas & Ill Will Records Presents QB's Finest", "2000", "Compilation",
        credit="Nas & Ill Will Records Presents QB's Finest",
    )  # fmt: skip
    assert is_showcase_group_album(group_credit, "QB's Finest feat. Nas")
    assert not is_showcase_group_album(group_credit, "Mobb Deep")


# ---- ruling bl: an album released before the single ---------------------------------------------


def _night_train() -> _Catalog:
    return _Catalog(
        _recording(
            7,
            "Night Train",
            "James Brown",
            _release(
                "Night Train", "1961", "Compilation", credit="James Brown",
                group="group-night-train-lp",
            ),
            _release(
                "Night Train", "1962", primary="Single", credit="James Brown",
                group="group-night-train-single",
            ),
        )
    )  # fmt: skip


def _research_night_train(policy: AlbumChoicePolicy | None = None) -> list[Any]:
    return _research(
        _night_train(), title="Night Train", artist="James Brown", album="Soul Classics",
        policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip


def test_ruling_bl_the_album_before_the_single_is_the_album() -> None:
    first = _research_night_train()[0]

    assert first.album == "Night Train"
    assert first.original_release_date == "1961"
    assert ALBUM_BEFORE_SINGLE_FIRST_MARKER in first.query_summary
    assert ORIGINAL_SINGLE_MARKER not in first.query_summary


def test_ruling_bl_single_and_review() -> None:
    # ``single``: the album before the single counts neither as the act's album nor as ruling
    # c's collection debut; the single is the album.
    single = _research_night_train(AlbumChoicePolicy(album_before_single="single"))[0]
    assert ORIGINAL_SINGLE_MARKER in single.query_summary
    assert HITS_COLLECTION_DEBUT_MARKER not in single.query_summary
    assert single.original_release_date == "1962"
    assert ALBUM_BEFORE_SINGLE_FIRST_MARKER not in single.query_summary

    held = _research_night_train(AlbumChoicePolicy(album_before_single="review"))[0]
    assert held.original_release_date == "1961"
    assert ALBUM_BEFORE_SINGLE_REVIEW_MARKER in held.query_summary


def _research_file(
    catalog: _Catalog,
    *,
    title: str,
    artist: str,
    album: str,
    album_artist: str | None = "Various Artists",
    date: str | None = None,
    file_name: str | None = None,
    folder: str | None = None,
    duration: float = 240.0,
    policy: AlbumChoicePolicy = DEFAULT_ALBUM_CHOICE_POLICY,
    session_setup: Any = None,
    fingerprint: str = "fingerprint",
) -> list[Any]:
    """Like ``_research`` with the file's date, name, folder and length (0.7.91)."""

    with temporary_inventory() as (root, factory):
        directory = root / folder if folder else root
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / (file_name or f"{artist} - {title}.mp3")
        with factory() as session:
            repository = InventoryRepository(session)
            record = repository.upsert_discovered_file(
                path=path, size_bytes=4096, modified_time_ns=1, status="ok"
            )
            repository.mark_inspected(
                path=path, status="ok", error_message=None, title=title, artist=artist, album=album,
                album_artist=album_artist, track_number=1, track_total=12, disc_number=None,
                disc_total=None, year=None, date=date, genre=None, artwork_count=1,
                duration_seconds=duration, bitrate=192000, sample_rate=44100, channels=2,
            )  # fmt: skip
            IdentificationWorkRepository(session).attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload=fingerprint,
                duration_seconds=duration,
                generated_at=_NOW,
            )
            session.commit()
            if session_setup is not None:
                session_setup(session, record)
                session.commit()
        DeepResearchService(
            session_factory=factory,
            musicbrainz=catalog,
            original_album_web=_NoCatalogs(),  # type: ignore[arg-type]
            now=lambda: _NOW,
            album_choice_policy=policy,
        ).identify(path)
        with factory() as session:
            candidates = IdentificationReviewRepository(session).list_current_candidates(
                path, limit=10
            )
        return sorted(candidates, key=lambda item: item.rank or 99)


# ---- ruling ba: a song added only on a later main edition keeps the album's date ----------------

_NSYNC_SONG = "(God Must Have Spent) A Little More Time on You"


def _nsync_leading() -> CandidateProposal:
    return _proposal(
        "*NSYNC", "1997-05-30", _marked(BONUS_EDITION_TRACK_MARKER), title=_NSYNC_SONG,
        artist="*NSYNC", group="group-nsync",
    )  # fmt: skip


def _nsync_releases(title: str = "*NSYNC") -> tuple[tuple[str, str, str, Any], ...]:
    edition = _release(
        title, "1998-03-24", credit="*NSYNC", group="group-nsync", group_date="1997-05-30",
        group_title="*NSYNC",
    )  # fmt: skip
    return (("recording-1", _NSYNC_SONG, "*NSYNC", edition),)


def _lacks(*_args: object) -> bool:
    return True


def test_ruling_ba_a_later_main_edition_keeps_the_albums_date() -> None:
    (taken,) = _with_edition_only_release(
        (_nsync_leading(),), _nsync_releases(), AlbumChoicePolicy(), _lacks
    )

    assert (taken.album, taken.original_release_date) == ("*NSYNC", "1997-05-30")
    assert taken.release_date == "1998-03-24"
    assert EDITION_ONLY_RELEASE_MARKER in taken.query_summary
    assert LATER_MAIN_EDITION_ORIGINAL_DATE_MARKER in taken.query_summary


def test_ruling_ba_edition_date_and_a_special_edition() -> None:
    (by_edition,) = _with_edition_only_release(
        (_nsync_leading(),),
        _nsync_releases(),
        AlbumChoicePolicy(later_main_edition_date="edition_date"),
        _lacks,
    )
    assert (by_edition.album, by_edition.original_release_date) == ("*NSYNC", "1998-03-24")
    assert LATER_MAIN_EDITION_ORIGINAL_DATE_MARKER not in by_edition.query_summary

    (special,) = _with_edition_only_release(
        (_nsync_leading(),), _nsync_releases("*NSYNC (Special Edition)"), AlbumChoicePolicy(),
        _lacks,
    )  # fmt: skip
    assert (special.album, special.original_release_date) == (
        "*NSYNC (Special Edition)",
        "1998-03-24",
    )
    assert LATER_MAIN_EDITION_ORIGINAL_DATE_MARKER not in special.query_summary


@pytest.mark.parametrize(
    ("title", "main"),
    [
        ("*NSYNC", True),
        ("Fore! (International Edition)", True),
        ("Fore! (Deluxe Edition)", False),
        ("Fore! (25th Anniversary)", False),
        ("Fore! Remastered", False),
        ("Another Album", False),
    ],
)
def test_ruling_ba_main_editions(title: str, main: bool) -> None:
    album = "*NSYNC" if title.startswith("*") or title == "Another Album" else "Fore!"
    assert _is_main_edition(title, None, album) is main
    assert _is_main_edition(title, "bonus tracks", album) is False


def test_ruling_ba_a_main_edition_comes_out_with_the_album() -> None:
    # *NSYNC's US edition came ten months after the German one; a 2003 edition of the 1990
    # "Shake Your Money Maker" is a reissue, which ruling (p) dates by its own release.
    assert _within_main_edition_years("1998-03-24", "1997-05-30") is True
    assert _within_main_edition_years("1999", "1997") is True
    assert _within_main_edition_years("2003-02-26", "1990-01-24") is False
    assert _within_main_edition_years("1996", "1997") is False
    assert _within_main_edition_years(None, "1997") is False


# ---- ruling bh: a re-release single that introduced a new mix takes its own date -----------------


def _magic_carpet() -> _Catalog:
    return _Catalog(
        _recording(
            9,
            "Magic Carpet Ride (Fatboy Slim Latin Ska Acid Breakbeat mix)",
            "Mighty Dub Katz",
            _release(
                "Magic Carpet Ride", "1997-07", primary="Single", credit="Mighty Dub Katz",
                group="group-magic-carpet", group_date="1995-06-27",
            ),
            duration_ms=377_000,
        )
    )  # fmt: skip


def _research_magic_carpet(policy: AlbumChoicePolicy | None = None) -> list[Any]:
    return _research_file(
        _magic_carpet(),
        title="Magic Carpet Ride (Fatboy Slim Latin Ska Acid Breakbeat Mix)",
        artist="Mighty Dub Katz", album="Big Beat Classics", duration=377.0,
        policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip


def test_ruling_bh_the_re_release_that_introduced_the_mix_dates_it() -> None:
    first = _research_magic_carpet()[0]

    assert first.album == "Magic Carpet Ride"
    assert (first.original_release_date or "").startswith("1997")
    assert NEW_MIX_RERELEASE_DATE_MARKER in first.query_summary


def test_ruling_bh_original_date_keeps_the_singles_first_release() -> None:
    first = _research_magic_carpet(AlbumChoicePolicy(new_mix_rerelease="original_date"))[0]

    assert first.album == "Magic Carpet Ride"
    assert (first.original_release_date or "").startswith("1995")
    assert NEW_MIX_RERELEASE_DATE_MARKER not in first.query_summary


# ---- ruling bm: the original LP year when MusicBrainz lists only a later CD ---------------------


def _marty_robbins(cd: str = "2001") -> _Catalog:
    return _Catalog(
        _recording(
            10,
            "Christmas Time Is Here",
            "Marty Robbins",
            _release(
                "Christmas With Marty Robbins", cd, credit="Marty Robbins",
                group="group-christmas-marty",
            ),
        )
    )  # fmt: skip


def _research_marty(
    catalog: _Catalog, policy: AlbumChoicePolicy | None = None, date: str | None = "1967"
) -> list[Any]:
    return _research_file(
        catalog, title="Christmas Time Is Here", artist="Marty Robbins",
        album="Christmas With Marty Robbins", album_artist="Marty Robbins", date=date,
        policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip


def test_ruling_bm_the_original_lp_year_is_kept() -> None:
    first = _research_marty(_marty_robbins())[0]

    assert first.album == "Christmas With Marty Robbins"
    assert first.original_release_date == "1967"
    assert ORIGINAL_LP_YEAR_KEPT_MARKER in first.query_summary


def test_ruling_bm_catalog_date_and_what_is_not_a_reissue() -> None:
    catalog = _research_marty(
        _marty_robbins(), AlbumChoicePolicy(reissue_only_catalog_date="catalog_date")
    )[0]
    assert catalog.original_release_date == "2001"
    assert ORIGINAL_LP_YEAR_KEPT_MARKER not in catalog.query_summary
    # An LP-era MusicBrainz date, a file without a year, or a gap of less than ten years.
    for candidates in (
        _research_marty(_marty_robbins(cd="1975")),
        _research_marty(_marty_robbins(), date=None),
        _research_marty(_marty_robbins(cd="1988"), date="1982"),
    ):
        assert ORIGINAL_LP_YEAR_KEPT_MARKER not in candidates[0].query_summary


# ---- ruling bg: the act's albums of two countries in one year: the original country's ----------


class _CountryBands(_Bands):
    """The band gateway with the act's country (0.7.91, ruling bg)."""

    def __init__(self, country: str | None) -> None:
        super().__init__()
        self.act_country = country
        self.countries_asked: list[str] = []

    def country(self, artist_id: str, **_kwargs: object) -> str | None:
        self.countries_asked.append(artist_id)
        return self.act_country


def _hermans_hermits() -> _Catalog:
    return _Catalog(
        _recording(
            11,
            "Mrs. Brown, You've Got a Lovely Daughter",
            "Herman's Hermits",
            _release(
                "Introducing Herman's Hermits", "1965-02", credit="Herman's Hermits",
                group="group-introducing",
            ),
            replace(
                _release(
                    "Herman's Hermits", "1965-09", credit="Herman's Hermits",
                    group="group-hermans-hermits",
                ),
                country="GB",
            ),
        )
    )  # fmt: skip


def _research_hermits(
    policy: AlbumChoicePolicy | None = None, bands: _Bands | None = None
) -> list[Any]:
    return _research(
        _hermans_hermits(), title="Mrs. Brown, You've Got a Lovely Daughter",
        artist="Herman's Hermits", album="British Invasion Hits",
        policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
        bands=bands if bands is not None else _CountryBands("GB"),
    )  # fmt: skip


def test_ruling_bg_the_original_countrys_album_leads() -> None:
    bands = _CountryBands("GB")
    first = _research_hermits(bands=bands)[0]

    assert first.album == "Herman's Hermits"
    assert ORIGINAL_COUNTRY_EDITION_MARKER in first.query_summary
    assert bands.countries_asked  # one cached artist lookup


def test_ruling_bg_earliest_date_review_and_an_unknown_country() -> None:
    earliest = _research_hermits(AlbumChoicePolicy(debut_edition_country="earliest_date"))
    assert earliest[0].album == "Introducing Herman's Hermits"
    assert all(ORIGINAL_COUNTRY_EDITION_MARKER not in item.query_summary for item in earliest)

    held = _research_hermits(AlbumChoicePolicy(debut_edition_country="review"))
    albums = {item.album for item in held if COUNTRY_EDITIONS_REVIEW_MARKER in item.query_summary}
    assert albums == {"Introducing Herman's Hermits", "Herman's Hermits"}

    unknown = _research_hermits(bands=_CountryBands(None))
    assert unknown[0].album == "Introducing Herman's Hermits"
    assert all(ORIGINAL_COUNTRY_EDITION_MARKER not in item.query_summary for item in unknown)


def test_ruling_bg_the_band_gateway_reads_the_country() -> None:
    payload = {
        "id": "33333333-0000-4000-8000-000000000001",
        "country": "gb",
        "relations": [],
    }
    parsed = parse_band_memberships("33333333-0000-4000-8000-000000000001", payload, _NOW)
    assert parsed.country == "GB"
    by_area = parse_band_memberships(
        "33333333-0000-4000-8000-000000000001",
        {
            "id": "33333333-0000-4000-8000-000000000001",
            "area": {"iso-3166-1-codes": ["US"]},
        },
        _NOW,
    )
    assert by_area.country == "US"


# ---- a research fixture with AcoustID leads and approved library copies -------------------------


def _fingerprint(seed: int) -> str:
    generator = random.Random(seed)
    return compress_fingerprint([generator.getrandbits(32) for _index in range(400)], algorithm=1)


def _research_full(
    catalog: _Catalog,
    *,
    title: str,
    artist: str,
    album: str,
    file_name: str | None = None,
    folder: str | None = None,
    date: str | None = None,
    album_artist: str | None = "Various Artists",
    seconds: float = 240.0,
    leads: tuple[tuple[float, tuple[str, ...]], ...] = (),
    copies: tuple[dict[str, Any], ...] = (),
    fingerprint: str | None = None,
    policy: AlbumChoicePolicy = DEFAULT_ALBUM_CHOICE_POLICY,
    inventory: TemporaryInventory | None = None,
) -> tuple[list[Any], str]:
    """Research one synthetic file with its AcoustID ``leads`` and approved library ``copies``
    (applied proposals: artist, title, album, album_artist, date, recording_id, release_group_id,
    fingerprint). Returns the proposals in rank order and the run's summary."""

    with temporary_inventory() if inventory is None else nullcontext(inventory) as (root, factory):
        directory = root / folder if folder else root
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / (file_name or f"{artist} - {title}.mp3")
        with factory() as session:
            repository = InventoryRepository(session)
            work = IdentificationWorkRepository(session)
            entries: list[tuple[Path, str, str, str, str | None, str, dict[str, Any] | None]] = [
                (path, artist, title, album, album_artist, fingerprint or _fingerprint(1), None)
            ]
            entries += [
                (
                    root / f"copy-{index}.mp3",
                    copy["artist"],
                    copy["title"],
                    copy["album"],
                    copy.get("album_artist"),
                    copy["fingerprint"],
                    copy,
                )
                for index, copy in enumerate(copies)
            ]
            main_record = None
            main_fingerprint = None
            for (
                entry_path,
                entry_artist,
                entry_title,
                entry_album,
                entry_album_artist,
                payload,
                copy,
            ) in entries:
                record = repository.upsert_discovered_file(
                    path=entry_path, size_bytes=4096, modified_time_ns=1, status="ok"
                )
                repository.mark_inspected(
                    path=entry_path, status="ok", error_message=None, title=entry_title,
                    artist=entry_artist, album=entry_album, album_artist=entry_album_artist,
                    track_number=1, track_total=12, disc_number=None, disc_total=None, year=None,
                    date=date if copy is None else copy.get("date"), genre=None, artwork_count=1,
                    duration_seconds=seconds, bitrate=192000, sample_rate=44100, channels=2,
                )  # fmt: skip
                attached = work.attach_fingerprint(
                    inventory_record_id=record.id,
                    fingerprint_payload=payload,
                    duration_seconds=seconds,
                    generated_at=_NOW,
                )
                if copy is None:
                    main_record, main_fingerprint = record, attached
                    continue
                session.add(
                    IdentificationCandidateModel(
                        id=str(uuid.uuid4()),
                        inventory_record_id=record.id,
                        provider="musicbrainz-deep-research",
                        provider_recording_id=copy.get("recording_id"),
                        title=copy["title"],
                        artist=copy["artist"],
                        album=copy["album"],
                        album_artist=copy.get("album_artist"),
                        original_release_date=copy.get("date"),
                        release_group_id=copy.get("release_group_id"),
                        confidence_score=0.95,
                        rank=1,
                        status="applied",
                        query_summary="Deep Research.",
                        retrieved_at=_NOW,
                    )
                )
            if leads and main_record is not None and main_fingerprint is not None:
                run = work.begin_identification_run(
                    inventory_record_id=main_record.id,
                    resolver_version="3-original-album-context",
                    scoring_policy_version="conservative-v4",
                    now=_NOW,
                )
                job = work.enqueue_provider_lookup(
                    fingerprint_id=main_fingerprint.id,
                    identification_run_id=run.id,
                    provider="acoustid",
                    lookup_kind="fingerprint",
                    request_summary="fingerprint lookup",
                    now=_NOW,
                )
                for index, (score, recording_ids) in enumerate(leads):
                    work.store_provider_result(
                        identification_run_id=run.id,
                        provider_lookup_job_id=job.id,
                        provider="acoustid",
                        result_kind="fingerprint_match",
                        external_id=f"acoustid-{index}",
                        payload={"score": score, "recording_ids": list(recording_ids)},
                        from_cache=False,
                        retrieved_at=_NOW,
                    )
                work.finish_provider_lookup(
                    job.id, attempt_id=job.attempt_id, status="succeeded", now=_NOW
                )
                work.finish_identification_run(
                    run.id, status="completed", final_disposition="review_required",
                    summary="AcoustID", now=_NOW,
                )  # fmt: skip
            session.commit()
        outcome = DeepResearchService(
            session_factory=factory,
            musicbrainz=catalog,
            original_album_web=_NoCatalogs(),  # type: ignore[arg-type]
            now=lambda: _NOW,
            album_choice_policy=policy,
        ).identify(path)
        with factory() as session:
            candidates = IdentificationReviewRepository(session).list_current_candidates(
                path, limit=10
            )
        return sorted(candidates, key=lambda item: item.rank or 99), outcome.summary or ""


def _evidence(factory: SessionFactory, candidate: Any) -> list[CandidateEvidenceModel]:
    """Read a candidate's evidence while its owning inventory is open."""

    with factory() as session:
        return list(
            session.scalars(
                select(CandidateEvidenceModel).where(
                    CandidateEvidenceModel.candidate_id == candidate.id
                )
            )
        )


# ---- ruling bb: a machine-renamed file name, the tags and the folder name the hit ----------------

_THE_DISTANCE = "11111111-0000-4000-8784-000000000030"


def _taylor_hicks() -> _Catalog:
    return _Catalog(
        _recording(
            30, "The Distance", "Taylor Hicks",
            _release("The Distance", "2009-03-10", credit="Taylor Hicks", group="group-distance"),
            # 0.7.96 (ruling cv): another length than the file's 4:00, so only bb decides.
            duration_ms=225_000,
        ),
        _recording(
            31, "Do I Make You Proud", "Taylor Hicks",
            _release(
                "Taylor Hicks", "2006-12-12", credit="Taylor Hicks", group="group-taylor-hicks",
            ),
        ),
    )  # fmt: skip


def _research_hicks(
    policy: AlbumChoicePolicy | None = None,
    *,
    folder: str = "Billboard Hot 100 2006",
    copies: tuple[dict[str, Any], ...] = (),
) -> tuple[list[Any], str]:
    return _research_full(
        _taylor_hicks(), title="Do I Make You Proud", artist="Taylor Hicks",
        album="Hot 100 of 2006", file_name="Taylor Hicks - The Distance.mp3", folder=folder,
        date="2006", leads=((0.99, (_THE_DISTANCE,)),), copies=copies,
        policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip


def test_ruling_bb_the_tags_and_the_chart_folder_name_the_song() -> None:
    candidates, summary = _research_hicks()

    first = candidates[0]
    assert first.title == "Do I Make You Proud"
    assert first.album == "Taylor Hicks"
    assert all(item.title != "The Distance" for item in candidates)
    assert all(MACHINE_RENAMED_FILE_NAME_MARKER in item.query_summary for item in candidates)
    assert "outside fingerprint match" in summary


def test_ruling_bb_file_name_keeps_the_0790_answer() -> None:
    candidates, _summary = _research_hicks(AlbumChoicePolicy(machine_renamed_file_name="file_name"))

    assert candidates[0].title == "The Distance"
    assert all(MACHINE_RENAMED_FILE_NAME_MARKER not in item.query_summary for item in candidates)


def test_ruling_bb_needs_the_folder_and_yields_to_an_approved_copy() -> None:
    no_folder, _summary = _research_hicks(folder="Misc")
    assert no_folder[0].title == "The Distance"
    assert all(MACHINE_RENAMED_FILE_NAME_MARKER not in item.query_summary for item in no_folder)

    # An approved copy titled as the file name with the file's fingerprint proves the name.
    proven, _summary = _research_hicks(
        copies=(
            {
                "artist": "Taylor Hicks", "title": "The Distance", "album": "The Distance",
                "fingerprint": _fingerprint(1),
            },
        )
    )  # fmt: skip
    assert proven[0].title == "The Distance"
    assert all(MACHINE_RENAMED_FILE_NAME_MARKER not in item.query_summary for item in proven)


def test_ruling_bb_the_folder_rule() -> None:
    def record(folder: str, *, year: str | None = "2006") -> Any:
        return SimpleNamespace(
            path=Path("M:/Music") / folder / "x - y.mp3", title="Do I Make You Proud",
            artist="Taylor Hicks", album="Something", date=year, year=None,
        )  # fmt: skip

    assert _folder_names_tags(record("Billboard Hot 100 2006"))
    assert _folder_names_tags(record("Taylor Hicks"))
    assert not _folder_names_tags(record("Billboard Hot 100 2005"))
    assert not _folder_names_tags(record("Billboard Hot 100 2006", year=None))
    assert not _folder_names_tags(record("Downloads"))


# ---- ruling bc: "instrumental" in the file name, the vocal song in the tags ----------------------


def _because_of_you() -> _Catalog:
    return _Catalog(
        _recording(
            32, "Because of You", "Ne-Yo",
            _release("Because of You", "2007-05-01", credit="Ne-Yo", group="group-boy"),
        )
    )  # fmt: skip


def test_ruling_bc_an_instrumental_file_name_waits_for_a_listen() -> None:
    candidates, _summary = _research_full(
        _because_of_you(), title="Because of You", artist="Ne-Yo", album="Promo Only 2007",
        file_name="Ne-Yo - Because Of You (Instrumental).mp3",
    )  # fmt: skip

    assert candidates
    assert all(INSTRUMENTAL_FILE_NAME_MARKER in item.query_summary for item in candidates)


def test_ruling_bc_tags_and_a_plain_file_name() -> None:
    tags, _summary = _research_full(
        _because_of_you(), title="Because of You", artist="Ne-Yo", album="Promo Only 2007",
        file_name="Ne-Yo - Because Of You (Instrumental).mp3",
        policy=AlbumChoicePolicy(instrumental_file_name="tags"),
    )  # fmt: skip
    plain, _summary = _research_full(
        _because_of_you(), title="Because of You", artist="Ne-Yo", album="Promo Only 2007",
    )  # fmt: skip
    for candidates in (tags, plain):
        assert candidates
        assert all(INSTRUMENTAL_FILE_NAME_MARKER not in item.query_summary for item in candidates)
    assert version_word("Show Stopper (Acapella)") == "a cappella"
    assert version_word("Break My Stride (A Cappella)") == "a cappella"
    assert version_word("Break My Stride") is None


# ---- ruling bd: the credited name, not the performer's own --------------------------------------


def _all_american_boy() -> _Catalog:
    recording = _recording(
        33, "The All American Boy", "Bill Parsons",
        _release(
            "The All American Boy / Rubber Dolly", "1958", primary="Single",
            credit="Bill Parsons", group="group-all-american-boy",
        ),
    )  # fmt: skip
    return _Catalog(
        replace(
            recording,
            artist_identities=(
                MusicBrainzArtistIdentity(
                    "22222222-0000-4000-8000-000000000033", "Bill Parsons", "Bobby Bare",
                    "Bare, Bobby",
                ),
            ),
        )
    )  # fmt: skip


def test_ruling_bd_the_credited_name_is_written() -> None:
    first = _research(
        _all_american_boy(), title="The All American Boy", artist="Bill Parsons",
        album="Novelty Hits",
    )[0]  # fmt: skip

    assert first.artist == "Bill Parsons"
    assert CREDITED_NAME_MARKER in first.query_summary


def test_ruling_bd_performer_writes_the_performers_name() -> None:
    first = _research(
        _all_american_boy(), title="The All American Boy", artist="Bill Parsons",
        album="Novelty Hits", policy=AlbumChoicePolicy(credited_name="performer"),
    )[0]  # fmt: skip

    assert first.artist == "Bobby Bare"
    assert PERFORMER_NAME_MARKER in first.query_summary


def test_ruling_bd_an_alias_of_another_name_is_not_the_librarys_spelling() -> None:
    spellings = LibraryArtistSpellings.of(album_artists=["Bobby Bare", "Pras Michel"])

    def aliases(name: str) -> tuple[str, ...]:
        return {
            "Bill Parsons": ("Bobby Bare", "Robert Bare"),
            "Pras": ("Pras Michel", "Prakazrel Michel"),
        }.get(name, ())

    kept = library_credit_spelling("Bill Parsons", spellings, aliases=aliases)
    assert kept is not None and (kept.value, kept.source) == ("Bill Parsons", None)
    performer = library_credit_spelling(
        "Bill Parsons", spellings, aliases=aliases, keep_credited_names=False
    )
    assert performer is not None and (performer.value, performer.source) == ("Bobby Bare", "alias")
    pras = library_credit_spelling("Pras", spellings, aliases=aliases)
    assert pras is not None and (pras.value, pras.source) == ("Pras Michel", "alias")


# ---- placeholder dates and extra tracks ---------------------------------------------------------


def test_a_musicbrainz_placeholder_date_is_the_year() -> None:
    catalog = _Catalog(
        _recording(
            34, "Teen Angel", "Mark Dinning",
            _release("Teen Angel", "1960-01-01", primary="Single", credit="Mark Dinning"),
        )
    )  # fmt: skip
    first = _research(catalog, title="Teen Angel", artist="Mark Dinning", album="Oldies")[0]

    assert first.original_release_date == "1960"
    assert release_date_order("1983-01-01") == release_date_order("1983")
    assert release_date_order("1983-01-01") > release_date_order("1983-05-02")
    assert without_placeholder("1983-01-02") == "1983-01-02"


def test_making_of_and_commentary_tracks_are_never_proposed() -> None:
    catalog = _Catalog(
        _recording(
            35, "The Making of Underage Thinking", "Teddy Geiger",
            _release("Underage Thinking (Deluxe)", "2007", credit="Teddy Geiger"),
        ),
        _recording(
            36, "Underage Thinking", "Teddy Geiger",
            _release("Underage Thinking", "2006-03-21", credit="Teddy Geiger"),
        ),
    )  # fmt: skip
    candidates = _research(
        catalog, title="Underage Thinking", artist="Teddy Geiger", album="Pop Hits 2006",
    )  # fmt: skip

    assert candidates
    assert all("making of" not in item.title.casefold() for item in candidates)
    assert candidates[0].rank == 1
    assert is_extra_track("Interview", None) and is_extra_track("Song", "music video")
    assert not names_extra_track_the_song_does_not(
        "Video Killed the Radio Star", None, "Video Killed the Radio Star"
    )


# ---- the fingerprint check of unresolved rows and ruling bi --------------------------------------


def _energy() -> _Catalog:
    return _Catalog(
        _recording(
            40, "Energy Rush", "Devone",
            _release("Energy", "1996-03", credit="Devone", group="group-energy-album"),
            _release(
                "100% Pure Dance", "1996-09", "Compilation", credit="Various Artists",
                group="group-pure-dance",
            ),
        )
    )  # fmt: skip


def _copy(
    album: str, *, album_artist: str | None = None, print_seed: int = 1, **extra: Any
) -> dict[str, Any]:
    return {
        "artist": extra.get("artist", "Devone"),
        "title": extra.get("title", "Energy Rush"),
        "album": album,
        "album_artist": album_artist,
        "date": extra.get("date"),
        "fingerprint": _fingerprint(print_seed),
    }


def _research_energy(
    copies: tuple[dict[str, Any], ...], policy: AlbumChoicePolicy | None = None
) -> tuple[list[Any], str, dict[str, list[CandidateEvidenceModel]]]:
    with temporary_inventory() as inventory:
        candidates, summary = _research_full(
            _energy(), title="Energy Rush", artist="Devone", album="Dance Hits",
            copies=copies, policy=policy or DEFAULT_ALBUM_CHOICE_POLICY, inventory=inventory,
        )  # fmt: skip
        evidence = {item.id: _evidence(inventory[1], item) for item in candidates}
    return candidates, summary, evidence


def test_an_approved_copy_of_the_leading_album_settles_the_hold() -> None:
    candidates, summary, evidence = _research_energy((_copy("Energy", album_artist="Devone"),))

    first = candidates[0]
    assert first.album == "Energy"
    assert LIBRARY_FINGERPRINT_IDENTITY_MARKER in first.query_summary
    assert LIBRARY_COPY_SETTLED_MARKER in first.query_summary
    assert any(item.kind == "library_fingerprint_match" for item in evidence.get(first.id, ()))
    assert "settled" in summary
    assert _candidate_fingerprint_confirms(first)  # Full Auto's fingerprint confirmation


def test_another_album_of_the_copy_confirms_the_identity_only() -> None:
    # 0.7.94 (A2): with album_choice_twin_decision_lead on its default the approved twin's own
    # decision leads over research's unproven lead (test_v0794b_twin_decisions.py); off keeps
    # 0.7.91's answer, which this test pins.
    candidates, summary, _ = _research_energy(
        (_copy("Wrong LP", album_artist="Devone"),),
        AlbumChoicePolicy(twin_decision_lead="off", twin_precise_date="off"),
    )

    first = candidates[0]
    assert first.album == "Energy"  # research's album stands
    assert LIBRARY_FINGERPRINT_IDENTITY_MARKER in first.query_summary
    assert LIBRARY_COPY_SETTLED_MARKER not in first.query_summary
    assert "does not corroborate" in summary


def test_copies_on_two_albums_disagree() -> None:
    candidates, _, _ = _research_energy(
        (_copy("Energy", album_artist="Devone"), _copy("Other Album", album_artist="Devone"))
    )

    assert candidates
    assert all(LIBRARY_COPIES_DISAGREE_MARKER in item.query_summary for item in candidates)


def test_ruling_bi_a_va_compilation_copy_proves_no_original() -> None:
    candidates, summary, evidence = _research_energy(
        (_copy("100% Pure Dance", album_artist="Various Artists"),)
    )

    first = candidates[0]
    assert first.album == "Energy"  # the artist's original, research's answer
    assert VA_LIBRARY_COPY_NOT_EVIDENCE_MARKER in first.query_summary
    assert LIBRARY_COPY_SETTLED_MARKER not in first.query_summary
    assert LIBRARY_FINGERPRINT_IDENTITY_MARKER in first.query_summary
    reopen = [item for item in evidence.get(first.id, ()) if item.kind == "va_library_copy_reopen"]
    assert reopen and "copy-0.mp3" in reopen[0].summary
    assert "reopening" in summary


def test_ruling_bi_keep_with_copy_follows_the_copy() -> None:
    candidates, _, _ = _research_energy(
        (_copy("100% Pure Dance", album_artist="Various Artists"),),
        AlbumChoicePolicy(va_library_copy_evidence="keep_with_copy"),
    )

    assert all(VA_LIBRARY_COPY_NOT_EVIDENCE_MARKER not in item.query_summary for item in candidates)


def test_report_off_and_another_fingerprint_leave_research_alone() -> None:
    report, summary, evidence = _research_energy(
        (_copy("Energy", album_artist="Devone"),),
        AlbumChoicePolicy(library_fingerprint_holds="report"),
    )
    assert LIBRARY_COPY_SETTLED_MARKER not in report[0].query_summary
    assert any(item.kind == "library_fingerprint_match" for item in evidence.get(report[0].id, ()))
    assert "reported only" in summary
    for candidates, _, evidence in (
        _research_energy(
            (_copy("Energy", album_artist="Devone"),),
            AlbumChoicePolicy(library_fingerprint_holds="off"),
        ),
        _research_energy((_copy("Energy", album_artist="Devone", print_seed=9),)),
    ):
        assert all(
            LIBRARY_FINGERPRINT_IDENTITY_MARKER not in item.query_summary for item in candidates
        )
        assert all(
            item.kind != "library_fingerprint_match" for item in evidence.get(candidates[0].id, ())
        )


def test_research_without_an_answer_proposes_the_copy_for_review() -> None:
    candidates, _summary = _research_full(
        _Catalog(), title="Energy Rush", artist="Devone", album="Dance Hits",
        copies=(_copy("Energy", album_artist="Devone", date="1996"),),
    )  # fmt: skip

    (only,) = candidates
    assert only.provider == "library-copy"
    assert (only.album, only.original_release_date) == ("Energy", "1996")
    assert LIBRARY_COPY_UNCORROBORATED_MARKER in only.query_summary


def test_the_agree_guards() -> None:
    """The reviews' AGREE shortcut: a track artist copied as a VA soundtrack's album
    artist, a 12-track LP titled after two songs taken as a single."""

    soundtrack_copy = ApprovedCopy(
        "a.mp3", "Ice Cube", "Next Friday", "Next Friday", None, None, True,
        album_artist="Various Artists",
    )  # fmt: skip
    proposal = _proposal("Next Friday", "1999", title="Next Friday", artist="Ice Cube")
    assert not _library_copy_settles(proposal, soundtrack_copy)
    assert _library_copy_settles(replace(proposal, album_artist="Various Artists"), soundtrack_copy)
    lp_copy = ApprovedCopy(
        "b.mp3", "Dick and Dee Dee", "Tell Me", "Tell Me / The Mountain's High", None, None, True,
        track_total=12,
    )  # fmt: skip
    single = _proposal(
        "Tell Me / The Mountain's High", "1962", _marked(ORIGINAL_SINGLE_MARKER), title="Tell Me",
        artist="Dick and Dee Dee",
    )  # fmt: skip
    assert not _library_copy_settles(single, lp_copy)
    assert is_two_title_lp("Tell Me / The Mountain's High", 12)
    assert not is_two_title_lp("Tell Me / The Mountain's High", 2)


def test_approved_copies_are_found_past_the_first_rows() -> None:
    """0.7.90 read the first 200 applied proposals of the length window before comparing titles."""

    with temporary_inventory() as (root, factory):
        with factory() as session:
            repository = InventoryRepository(session)
            for index in range(260):
                entry = root / f"other-{index}.mp3"
                title = "Energy Rush" if index == 259 else f"Another Song {index}"
                record = repository.upsert_discovered_file(
                    path=entry, size_bytes=4096, modified_time_ns=1, status="ok"
                )
                repository.mark_inspected(
                    path=entry, status="ok", error_message=None, title=title, artist="Devone",
                    album="Energy", album_artist="Devone", track_number=1, track_total=12,
                    disc_number=None, disc_total=None, year=None, date=None, genre=None,
                    artwork_count=1, duration_seconds=240.0, bitrate=192000, sample_rate=44100,
                    channels=2,
                )  # fmt: skip
                session.add(
                    IdentificationCandidateModel(
                        id=str(uuid.uuid4()), inventory_record_id=record.id,
                        provider="musicbrainz-deep-research", title=title, artist="Devone",
                        album="Energy", confidence_score=0.95, rank=1, status="applied",
                        query_summary="Deep Research.", retrieved_at=_NOW,
                    )
                )  # fmt: skip
            session.commit()
        found = approved_copies(
            factory, inventory_id=999_999, title="Energy Rush", duration_seconds=240.0,
            fingerprint=None,
        )  # fmt: skip
        assert [copy.path for copy in found] == [str(root / "other-259.mp3")]


# ---- the original edition's track position ----------------------------------------------------


def _ladies_night() -> _Catalog:
    reissue = _release(
        "Ladies' Night", "2013-05-06", credit="Kool & the Gang", group="group-ladies-night",
        group_date="1979-09",
    )  # fmt: skip
    original_titles = (
        "Ladies' Night", "Got You Into My Life", "If You Feel Like Dancin'", "Hangin' Out",
        "Tonight's the Night", "Too Hot",
    )  # fmt: skip
    reissue_titles = (
        "Got You Into My Life", "If You Feel Like Dancin'", "Hangin' Out", "Tonight's the Night",
        "Too Hot", "Bonus 1", "Bonus 2", "Bonus 3", "Bonus 4", "Ladies' Night", "Bonus 5",
        "Bonus 6",
    )  # fmt: skip

    def tracks(titles: tuple[str, ...], prefix: str) -> tuple[MusicBrainzEditionTrack, ...]:
        return tuple(
            MusicBrainzEditionTrack(1, len(titles), position, title, f"{prefix}-{position}")
            for position, title in enumerate(titles, start=1)
        )

    return _Catalog(
        _recording(37, "Ladies' Night", "Kool & the Gang", reissue),
        editions={
            "group-ladies-night": (
                MusicBrainzEdition(
                    "edition-1979", "1979-09", "US", 1, tracks(original_titles, "o")
                ),
                MusicBrainzEdition(
                    reissue.release_id, "2013-05-06", "GB", 1, tracks(reissue_titles, "r")
                ),
            )
        },
    )


def test_the_original_editions_position_for_an_original_on_a_reissue() -> None:
    # The recording is linked only to the 2013 reissue; a wide late-edition window keeps ruling a
    # from setting the album aside, so the position rule alone is tested.
    first = _research(
        _ladies_night(), title="Ladies' Night", artist="Kool & the Gang", album="Disco Party",
        policy=AlbumChoicePolicy(late_edition_years=40),
    )[0]  # fmt: skip

    assert first.album == "Ladies' Night"
    assert (first.release_track_number, first.release_track_total) == (1, 6)
    assert ORIGINAL_EDITION_POSITION_MARKER in first.query_summary


def test_the_proposed_releases_position_under_proposed_release() -> None:
    first = _research(
        _ladies_night(), title="Ladies' Night", artist="Kool & the Gang", album="Disco Party",
        policy=AlbumChoicePolicy(late_edition_years=40, track_position_edition="proposed_release"),
    )[0]  # fmt: skip

    assert (first.release_track_number, first.release_track_total) == (10, 12)
    assert ORIGINAL_EDITION_POSITION_MARKER not in first.query_summary


def test_original_edition_position_rule() -> None:
    catalog = _ladies_night()
    editions = catalog.editions["group-ladies-night"]
    reissue = _proposal(
        "Ladies' Night", "1979-09", title="Ladies' Night", artist="Kool & the Gang",
        group="group-ladies-night",
    )  # fmt: skip
    on_reissue = replace(reissue, release_date="2013-05-06")
    assert _original_edition_position(editions, on_reissue) == (1, 6, 1, 1)
    # The proposed edition is the original's year: nothing to change.
    assert _original_edition_position(editions, reissue) is None


# ---- ruling bf: a B-side of the act's own single, later on a VA soundtrack: the single ----------


def _have_a_cigar() -> _Catalog:
    return _Catalog(
        _recording(
            38, "Have a Cigar", "Foo Fighters",
            _release(
                "Learn to Fly", "1999-10-11", primary="Single", credit="Foo Fighters",
                group="group-learn-to-fly",
            ),
            _release(
                "Mission: Impossible 2", "2000-05-09", "Soundtrack", credit="Various Artists",
                group="group-mi2",
            ),
        )
    )  # fmt: skip


def _research_cigar(policy: AlbumChoicePolicy | None = None) -> list[Any]:
    return _research(
        _have_a_cigar(), title="Have a Cigar", artist="Foo Fighters",
        album="Mission: Impossible 2", policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip


def test_ruling_bf_the_b_side_rule_takes_the_single() -> None:
    """Confirms that ruling bf is the B-side rule
    (``album_choice_b_side_before_soundtrack``): no new setting."""

    first = _research_cigar()[0]

    assert first.album == "Learn to Fly"
    assert first.album_artist in {None, "Foo Fighters"}
    assert B_SIDE_SINGLE_MARKER in first.query_summary
    assert ORIGINAL_SINGLE_MARKER in first.query_summary
    assert UserSettings().album_choice_b_side_before_soundtrack == "artist_single"


def test_ruling_bf_the_soundtrack_choice() -> None:
    first = _research_cigar(AlbumChoicePolicy(b_side_before_soundtrack="soundtrack"))[0]

    assert (first.album, first.album_artist) == ("Mission: Impossible 2", "Various Artists")
    assert VA_ORIGINAL_MARKER in first.query_summary


# ---- resolver 36 ---------------------------------------------------------------------------------


def _saved(summary: str = "Deep Research.", **changes: object) -> Any:
    values: dict[str, object] = {
        "provider": "musicbrainz-deep-research",
        "title": "Song",
        "artist": "Act",
        "album": "Album",
        "album_artist": None,
        "release_date": "1975",
        "original_release_date": "1975",
        "release_track_number": None,
        "query_summary": summary,
        "rank": 1,
    }
    values.update(changes)
    return SimpleNamespace(**values)


@pytest.mark.parametrize(
    ("run", "record", "changes"),
    [
        ([_saved(f"x; {HITS_COLLECTION_DEBUT_MARKER}.")], None, True),
        ([_saved(f"x; {EDITION_ONLY_RELEASE_MARKER}.")], None, True),
        ([_saved(f'release is the compilation "Hits"; {VA_ORIGINAL_MARKER}.')], None, True),
        ([_saved(f'release is the soundtrack "Film"; {VA_ORIGINAL_MARKER}.')], None, False),
        ([_saved(original_release_date="1960-01-01")], None, True),
        ([_saved(release_date="2013", original_release_date="1979", release_track_number=10)],
         None, True),
        ([_saved(release_date="1980", original_release_date="1979", release_track_number=1)],
         None, False),
        ([_saved(), _saved(title="The Making of Song", rank=2)], None, True),
        ([_saved()], SimpleNamespace(path=Path("Act - Song (Instrumental).mp3"), title="Song"),
         True),
        ([_saved()], SimpleNamespace(path=Path("Act - Song.mp3"), title="Song"), False),
        ([_saved(f"x; {EDITION_ONLY_RELEASE_MARKER}.", provider="acoustid+musicbrainz")], None,
         False),
        ([], None, False),
    ],
)  # fmt: skip
def test_resolver_36_repeats_only_runs_the_rulings_can_change(
    run: list[Any], record: Any, changes: bool
) -> None:
    assert DEEP_RESEARCH_RESOLVER_VERSION == "42-identification-fixes"
    assert curation_rules_0791_may_change(run, record) is changes
    versions = settled_deep_research_resolver_versions(240.0, 239.2, run, record)
    if changes:
        assert versions == (
            "42-identification-fixes",
            "41-recording-signals-0797",
            "40-owner-rulings-0796",
            "39-owner-rulings-0795",
            "38-owner-rulings-0794",
            "37-owner-rulings-0792",
            "36-owner-rulings-1031",
        )
    else:
        assert versions[:8] == (
            "42-identification-fixes",
            "41-recording-signals-0797",
            "40-owner-rulings-0796",
            "39-owner-rulings-0795",
            "38-owner-rulings-0794",
            "37-owner-rulings-0792",
            "36-owner-rulings-1031",
            "35-owner-rulings-1030",
        )
