"""0.7.90 (part A): rules (ao)-(aw), each the default of a setting.

The fixtures are synthetic MusicBrainz data shaped like real library examples: "When You Believe"
on Mariah Carey's "#1's" and Whitney Houston's "My Love Is Your Love", both 1998-11-17 (ao); Greg
Lake's "I Believe in Father Christmas" tagged Emerson, Lake & Palmer (ap); "September", 1978 in
MusicBrainz and 1978-11-18 in Wikipedia's data (at); "The Race Is On" settled by an approved
library copy's fingerprint (av); a UK title of an album whose library twin is written under the US
title (aw). Ruling as (a kept row's cover) is tested in
``tests/unit/automation/test_v0790a_kept_row_covers.py``. No provider is contacted.
"""

from __future__ import annotations

import random
import uuid
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.temporary_inventory import temporary_inventory
from tests.unit.application.test_v0784_curation_rules import (
    _NOW,
    _Bands,
    _Catalog,
    _NoCatalogs,
    _recording,
    _release,
    _research,
)
from tests.unit.application.test_v0790a_curation_rules import _date_tier, _race_is_on, _retitled

from beatneat.application.deep_research_service import (
    DeepResearchService,
    _catalog_evidence_tier,
    curation_rules_0790_may_change,
)
from beatneat.application.library_copies import approved_copies, fingerprints_match
from beatneat.application.provider_runtime import album_choice_policy
from beatneat.application.release_policy import (
    ALBUM_CHOICE_RESEARCH_FIELDS,
    CATALOG_YEAR_CORROBORATED_MARKER,
    DATE_PRECISION_REFINED_MARKER,
    DEFAULT_ALBUM_CHOICE_POLICY,
    DUET_PARTNER_ALBUM_MARKER,
    EXACT_CATALOG_TRACK_MARKER,
    LIBRARY_FINGERPRINT_IDENTITY_MARKER,
    NAME_TAG_ARTIST_REVIEW_MARKER,
    REGIONAL_TITLE_KEPT_MARKER,
    REGIONAL_TWIN_TITLE_MARKER,
    SAME_DAY_DUET_REVIEW_MARKER,
    SAME_DAY_DUET_SINGLE_CREDIT_MARKER,
    SOLOIST_CREDIT_MARKER,
    AlbumChoicePolicy,
)
from beatneat.automation.service import _candidate_fingerprint_confirms
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import IdentificationCandidateModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.chromaprint import compress_fingerprint
from beatneat.providers.musicbrainz import MusicBrainzRecording
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch

# setting: (default, alternatives) of the rulings research reads.
RULINGS: dict[str, tuple[str, tuple[str, ...]]] = {
    "album_choice_same_day_duet_albums": ("single_credit", ("recording_credit", "review")),
    "album_choice_solo_single_band_tag": ("soloist", ("band_tag",)),
    "album_choice_uncontradicted_precise_date": ("keep_precise", ("first_source_precision",)),
    "album_choice_library_fingerprint_identity": ("accept", ("ignore",)),
    "album_choice_regional_twin_title": ("confirmed_only", ("twin_title", "never")),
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
    assert settings.reviewed_cover_replace_on == "wrong_or_missing"


# ---- ruling ao: a same-day duet takes the album of the artist its single credits first -----------

_DUET = ("Whitney Houston", "Mariah Carey")


def _when_you_believe() -> _Catalog:
    return _Catalog(
        _recording(
            1,
            "When You Believe",
            "Whitney Houston & Mariah Carey",
            _release(
                "When You Believe", "1998-11-02", primary="Single",
                credit="Mariah Carey & Whitney Houston", group="group-wyb-single",
                names=("Mariah Carey", "Whitney Houston"),
            ),
            _release("#1's", "1998-11-17", credit="Mariah Carey", group="group-ones"),
            _release(
                "My Love Is Your Love", "1998-11-17", credit="Whitney Houston",
                group="group-mliyl",
            ),
            names=_DUET,
        )
    )  # fmt: skip


def _research_duet(policy: AlbumChoicePolicy | None = None) -> list[Any]:
    return _research(
        _when_you_believe(), title="When You Believe", artist="Whitney Houston & Mariah Carey",
        album="The Prince of Egypt", album_artist=None,
        policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip


def test_ruling_ao_the_singles_first_credited_artist_takes_the_album() -> None:
    first = _research_duet()[0]

    assert first.album == "#1's"
    assert first.artist == "Mariah Carey & Whitney Houston"
    assert SAME_DAY_DUET_SINGLE_CREDIT_MARKER in first.query_summary


def test_ruling_ao_recording_credit_and_review() -> None:
    before = _research_duet(AlbumChoicePolicy(same_day_duet_albums="recording_credit"))
    assert before[0].album == "My Love Is Your Love"
    assert all(SAME_DAY_DUET_SINGLE_CREDIT_MARKER not in item.query_summary for item in before)
    held = _research_duet(AlbumChoicePolicy(same_day_duet_albums="review"))
    albums = {item.album for item in held if SAME_DAY_DUET_REVIEW_MARKER in item.query_summary}
    assert albums == {"#1's", "My Love Is Your Love"}


def test_ruling_ao_albums_of_different_days_keep_ruling_b() -> None:
    catalog = _when_you_believe()
    recording = next(iter(catalog.recordings.values()))
    later = tuple(
        replace(release, date="1999-01-10") if release.title == "#1's" else release
        for release in recording.releases
    )
    catalog.recordings[recording.recording_id] = replace(recording, releases=later)
    candidates = _research(
        catalog, title="When You Believe", artist="Whitney Houston & Mariah Carey",
        album="The Prince of Egypt", album_artist=None,
    )  # fmt: skip
    assert candidates[0].album == "My Love Is Your Love"
    assert all(SAME_DAY_DUET_SINGLE_CREDIT_MARKER not in item.query_summary for item in candidates)


# ---- ruling ap: a solo single tagged as the band is the soloist's --------------------------------


_GREG_LAKE = _recording(
    1,
    "I Believe in Father Christmas",
    "Greg Lake",
    _release(
        "I Believe in Father Christmas", "1975-11-28", primary="Single", credit="Greg Lake",
        group="group-ibifc",
    ),
)  # fmt: skip
_ELP = _recording(
    2,
    "I Believe in Father Christmas",
    "Emerson, Lake & Palmer",
    _release(
        "Works Volume 2", "1977-11-10", credit="Emerson, Lake & Palmer", group="group-works-2"
    ),
)


def _father_christmas(*, band_recording: bool = False) -> _Catalog:
    return _Catalog(_GREG_LAKE, *((_ELP,) if band_recording else ()))


def _research_lake(
    policy: AlbumChoicePolicy | None = None,
    bands: _Bands | None = None,
    *,
    band_recording: bool = False,
) -> Any:
    return _research(
        _father_christmas(band_recording=band_recording), title="I Believe in Father Christmas",
        artist="Emerson, Lake & Palmer", album="Works Volume 2",
        album_artist="Emerson, Lake & Palmer", policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
        bands=bands if bands is not None else _Bands("Emerson, Lake & Palmer"),
    )  # fmt: skip


def test_ruling_ap_the_soloist_is_credited() -> None:
    bands = _Bands("Emerson, Lake & Palmer")
    candidates = _research_lake(bands=bands)

    first = candidates[0]
    assert first.artist == "Greg Lake"
    assert first.album == "I Believe in Father Christmas"
    assert SOLOIST_CREDIT_MARKER in first.query_summary
    assert bands.asked  # one membership lookup for the soloist


def test_ruling_ap_band_tag_or_another_band_add_no_soloist_credit() -> None:
    bands = _Bands("Emerson, Lake & Palmer")
    tagged = _research_lake(AlbumChoicePolicy(solo_single_band_tag="band_tag"), bands=bands)
    other = _research_lake(bands=_Bands("King Crimson"))
    for candidates in (tagged, other):
        assert all(SOLOIST_CREDIT_MARKER not in item.query_summary for item in candidates)
    assert bands.asked == []


def test_ruling_ap_the_fingerprint_names_the_soloists_recording(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The band's own later album is opened by search; the file's fingerprint names Greg
    Lake's single."""

    monkeypatch.setattr(
        IdentificationWorkRepository,
        "fingerprint_recording_leads",
        lambda _self, **_kwargs: ((_GREG_LAKE.recording_id, 0.97),),
    )
    first = _research_lake(band_recording=True)[0]
    assert first.artist == "Greg Lake"
    assert first.album == "I Believe in Father Christmas"
    assert SOLOIST_CREDIT_MARKER in first.query_summary
    kept = _research_lake(AlbumChoicePolicy(solo_single_band_tag="band_tag"), band_recording=True)
    assert all(SOLOIST_CREDIT_MARKER not in item.query_summary for item in kept)


# ---- ruling at: a fuller date no source contradicts ----------------------------------------------


def _september(catalogs: list[tuple[str, str]], refine: bool = True) -> Any:
    recording = MusicBrainzRecording(
        "r1", "September", "Earth, Wind & Fire", 215000, (), _NOW, False
    )
    matches = tuple(
        WikidataOriginalAlbumMatch(
            f"{provider}-song", "September", "Earth, Wind & Fire", f"{provider}-album",
            "September", None, _NOW, False, release_date=value, provider_key=provider,
        )
        for provider, value in catalogs
    )  # fmt: skip
    return _catalog_evidence_tier(
        recording=recording,
        album="September",
        release_group_id="group-september",
        original_release_date="1978",
        local_seconds=None,
        matches=matches,
        musicbrainz_dated=True,
        refine_precision=refine,
    )


def test_ruling_at_an_uncontradicted_full_date_is_kept() -> None:
    tier = _september([("wikidata", "1978-11-18")])
    assert tier.original_release_date == "1978-11-18"
    assert DATE_PRECISION_REFINED_MARKER in tier.markers
    agreeing = _september([("wikidata", "1978-11-18"), ("discogs", "1978-11")])
    assert agreeing.original_release_date == "1978-11-18"


def test_ruling_at_a_contradicted_date_or_first_source_precision_keeps_the_year() -> None:
    contradicted = _september([("wikidata", "1978-11-18"), ("itunes", "1978-12-01")])
    assert contradicted.original_release_date == "1978"
    assert DATE_PRECISION_REFINED_MARKER not in contradicted.markers
    before = _september([("wikidata", "1978-11-18")], refine=False)
    assert before.original_release_date == "1978"
    # Ruling ak stands: a disagreeing year still loses to MusicBrainz's.
    tejas = _date_tier("1976-11-29", [("itunes", "1976-11-29"), ("wikidata", "1977-01")])
    assert tejas.original_release_date == "1976-11-29"


# ---- rulings av and aw: approved library copies --------------------------------------------------


def _fingerprint(seed: int) -> str:
    generator = random.Random(seed)
    return compress_fingerprint([generator.getrandbits(32) for _index in range(400)], algorithm=1)


def _research_library(
    catalog: _Catalog,
    *,
    title: str,
    artist: str,
    album: str,
    copies: list[dict[str, Any]],
    policy: AlbumChoicePolicy = DEFAULT_ALBUM_CHOICE_POLICY,
    file_artist: str | None = None,
    seconds: float = 240.0,
    album_artist: str | None = None,
    fingerprint: str | None = None,
) -> list[Any]:
    """Research one synthetic file beside approved library ``copies`` (each an applied
    proposal: artist, title, album, recording_id, release_group_id, fingerprint)."""

    with temporary_inventory() as (folder, factory):
        path = folder / f"{file_artist or artist} - {title}.mp3"
        with factory() as session:
            repository = InventoryRepository(session)
            work = IdentificationWorkRepository(session)
            entries = [(path, artist, title, album, fingerprint or _fingerprint(1), None)]
            entries += [
                (
                    folder / f"copy-{index}.mp3",
                    copy["artist"],
                    copy["title"],
                    copy["album"],
                    copy["fingerprint"],
                    copy,
                )
                for index, copy in enumerate(copies)
            ]
            for entry_path, entry_artist, entry_title, entry_album, payload, copy in entries:
                record = repository.upsert_discovered_file(
                    path=entry_path, size_bytes=4096, modified_time_ns=1, status="ok"
                )
                repository.mark_inspected(
                    path=entry_path, status="ok", error_message=None, title=entry_title,
                    artist=entry_artist, album=entry_album, album_artist=album_artist,
                    track_number=1, track_total=12, disc_number=None, disc_total=None, year=None,
                    date=None, genre=None, artwork_count=1, duration_seconds=seconds,
                    bitrate=192000, sample_rate=44100, channels=2,
                )  # fmt: skip
                work.attach_fingerprint(
                    inventory_record_id=record.id,
                    fingerprint_payload=payload,
                    duration_seconds=seconds,
                    generated_at=_NOW,
                )
                if copy is not None:
                    session.add(
                        IdentificationCandidateModel(
                            id=str(uuid.uuid4()),
                            inventory_record_id=record.id,
                            provider="musicbrainz-deep-research",
                            provider_recording_id=copy.get("recording_id"),
                            title=copy["title"],
                            artist=copy["artist"],
                            album=copy["album"],
                            release_group_id=copy.get("release_group_id"),
                            confidence_score=0.95,
                            rank=1,
                            status="applied",
                            query_summary="Deep Research.",
                            retrieved_at=_NOW,
                        )
                    )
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


def test_library_copies_compare_fingerprints() -> None:
    assert fingerprints_match(_fingerprint(7), _fingerprint(7))
    assert not fingerprints_match(_fingerprint(7), _fingerprint(8))
    assert not fingerprints_match("fingerprint", _fingerprint(7))
    assert not fingerprints_match(None, _fingerprint(7))


def _research_race_library(
    policy: AlbumChoicePolicy = DEFAULT_ALBUM_CHOICE_POLICY, copy_print: int = 1
) -> list[Any]:
    """Named George Jones, tagged Jack Jones, 138 s (the length decides nothing); an approved
    copy of Jack Jones's "The Race Is On"."""

    return _research_library(
        _race_is_on(), title="The Race Is On", artist="Jack Jones", file_artist="George Jones",
        album="Country Gold", seconds=138.0, policy=policy,
        copies=[{
            "artist": "Jack Jones", "title": "The Race Is On", "album": "Dear Heart",
            "fingerprint": _fingerprint(copy_print),
        }],
    )  # fmt: skip


def test_ruling_av_an_approved_copys_fingerprint_decides_the_act() -> None:
    candidates = _research_race_library()

    assert candidates and candidates[0].artist == "Jack Jones"
    assert LIBRARY_FINGERPRINT_IDENTITY_MARKER in candidates[0].query_summary
    assert all(candidate.artist != "George Jones" for candidate in candidates)
    assert _candidate_fingerprint_confirms(candidates[0])  # Full Auto's fingerprint lift


def test_ruling_av_ignore_or_another_fingerprint_leave_it_undecided() -> None:
    for candidates in (
        _research_race_library(AlbumChoicePolicy(library_fingerprint_identity="ignore")),
        _research_race_library(copy_print=2),
    ):
        assert candidates
        assert all(NAME_TAG_ARTIST_REVIEW_MARKER in item.query_summary for item in candidates)
        assert all(
            LIBRARY_FINGERPRINT_IDENTITY_MARKER not in item.query_summary for item in candidates
        )


_RECORDING_1 = "11111111-0000-4000-8784-000000000001"


def _research_twin(
    policy: AlbumChoicePolicy = DEFAULT_ALBUM_CHOICE_POLICY,
    *,
    recording_id: str | None = _RECORDING_1,
    copy_print: int = 2,
) -> Any:
    """A file written under the UK title "Ten Years Gone"; its library twin under the US
    title "Highway Songs"."""

    catalog = _retitled()
    return _research_library(
        catalog, title="Highway Song", artist="The Rovers", album="Ten Years Gone",
        album_artist="The Rovers", policy=policy,
        copies=[{
            "artist": "The Rovers", "title": "Highway Song", "album": "Highway Songs",
            "recording_id": recording_id, "release_group_id": "group-retitled",
            "fingerprint": _fingerprint(copy_print),
        }],
    )[0]  # fmt: skip


def test_ruling_aw_a_confirmed_twin_gives_its_title() -> None:
    by_recording = _research_twin()
    assert by_recording.album == "Highway Songs"
    assert REGIONAL_TWIN_TITLE_MARKER in by_recording.query_summary
    by_fingerprint = _research_twin(recording_id=None, copy_print=1)
    assert by_fingerprint.album == "Highway Songs"


def test_ruling_aw_an_unconfirmed_twin_twin_title_and_never() -> None:
    unconfirmed = _research_twin(recording_id="another-recording")
    assert unconfirmed.album == "Ten Years Gone"
    assert REGIONAL_TITLE_KEPT_MARKER in unconfirmed.query_summary
    names = _research_twin(
        AlbumChoicePolicy(regional_twin_title="twin_title"), recording_id="another-recording"
    )
    assert names.album == "Highway Songs"
    never = _research_twin(AlbumChoicePolicy(regional_twin_title="never"))
    assert never.album == "Ten Years Gone"
    assert REGIONAL_TWIN_TITLE_MARKER not in never.query_summary


def test_approved_copies_need_the_song_and_a_close_length(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    assert (
        approved_copies(
            factory, inventory_id=1, title=None, duration_seconds=200.0, fingerprint=None
        )
        == ()
    )
    assert (
        approved_copies(
            factory, inventory_id=1, title="Song", duration_seconds=200.0, fingerprint=None
        )
        == ()
    )


# ---- resolver 35 also covers rules (ao)-(aw) -----------------------------------------------------


def _saved(summary: str = "x", **changes: object) -> Any:
    values: dict[str, object] = {
        "provider": "musicbrainz-deep-research",
        "album": "Album",
        "title": "Song",
        "artist": "Act",
        "rank": 1,
        "release_group_id": "group",
        "album_artist": None,
        "original_release_date": "1978-11-18",
        "query_summary": summary,
    }
    values.update(changes)
    return SimpleNamespace(**values)


@pytest.mark.parametrize(
    ("run", "changes"),
    [
        ([_saved(f"x; {DUET_PARTNER_ALBUM_MARKER}.")], True),  # ao
        ([_saved(f"x; {EXACT_CATALOG_TRACK_MARKER}.", original_release_date="1978")], True),  # at
        ([_saved(f"x; {CATALOG_YEAR_CORROBORATED_MARKER}.", original_release_date="1978")], True),
        ([_saved(f"x; {EXACT_CATALOG_TRACK_MARKER}.")], False),  # a full date already
        ([_saved(original_release_date="1978")], False),  # no catalog of the album
    ],
)
def test_resolver_35_repeats_runs_rules_ao_aw_can_change(run: list[Any], changes: bool) -> None:
    assert curation_rules_0790_may_change(run) is changes
