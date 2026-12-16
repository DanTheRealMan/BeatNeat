"""The Albums view's album index (application/album_index.py): one read, grouped in memory.

The index groups the Library's tracks into albums with the key of ``library.albums.list`` and of
the cover write's album scope; every album's states, its one badge by precedence, the plain Why
sentence, the filters, counts and sorts run in memory. Check cover comes from the existing
cover-journal function and the pending cover retries; Small cover and Mixed covers only from the
cover facts (``cover_facts``). A synthetic database only.
"""

from __future__ import annotations

import gc
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.albums_fixtures import SeedTrack, seed_tracks

from beatneat.application import album_index
from beatneat.application.album_index import (
    BADGE_ORDER,
    EMPTY_FACTS,
    FILTERS,
    SORTS,
    AlbumEntry,
    AlbumFacts,
    AlbumRules,
    AlbumSelection,
    AlbumStates,
    CheckCover,
    album_document,
    album_states,
    group_rows,
    is_live_show,
    looks_like_live_show_title,
    read_album_facts,
    read_album_index,
    why_flagged,
)
from beatneat.application.cover_facts import (
    AlbumCoverSummary,
    CoverFactsCoverage,
    cover_facts_coverage,
)
from beatneat.db.cover_marker_repository import MarkedCoverCommit
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.models import AppSettingModel
from beatneat.db.reviewed_cover_retry_repository import REVIEWED_COVER_RETRIES_KEY


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


@pytest.fixture
def seeded(session_factory: SessionFactory, tmp_path: Path) -> list[Path]:
    return seed_tracks(session_factory, tmp_path / "Music")


def _facts(
    *,
    check: dict[str, CheckCover] | None = None,
    approved: frozenset[str] = frozenset(),
    summaries: dict[str, AlbumCoverSummary] | None = None,
    with_facts: int = 0,
    in_review: dict[str, int] | None = None,
    not_identified: dict[str, int] | None = None,
) -> AlbumFacts:
    return AlbumFacts(
        check=check or {},
        approved=approved,
        summaries=summaries or {},
        coverage=CoverFactsCoverage(with_facts, 13, None),
        read_at=datetime.now(UTC),
        in_review=in_review or {},
        not_identified=not_identified or {},
    )


def test_no_cover_facts_read_yet_means_no_summaries(
    session_factory: SessionFactory, seeded: list[Path]
) -> None:
    """The cover facts' contract (0.8.14): without any facts the coverage reads none and the
    facts read asks for no summary, so Small cover and Mixed covers stay unknown."""

    coverage = cover_facts_coverage(session_factory)
    assert coverage.tracks_with_facts == 0 and coverage.last_read_at is None
    assert coverage.tracks_in_scope == 13  # every Library track, the one without an album too
    index = read_album_index(session_factory)
    facts = read_album_facts(session_factory, index)
    assert not facts.facts_available and facts.summaries == {}
    assert not EMPTY_FACTS.loaded and not EMPTY_FACTS.facts_available


def test_one_read_groups_the_tracks_as_library_albums_does(
    session_factory: SessionFactory, seeded: list[Path]
) -> None:
    index = read_album_index(session_factory)

    titles = {entry.title for entry in index.albums}
    assert titles == {
        "Glasshouse",
        "Hymns for Low Water",
        "Northern Line",
        "Radio Heart",
        "Live at the Orpheum",
        "Cornell, 1977-05-08",
        "Box",
    }
    assert index.tracks == 12 and index.tracks_without_album == 1
    box = next(entry for entry in index.albums if entry.title == "Box")
    assert box.discs == 2 and box.tracks == 2
    assert box.key == "the copper foxes\x1fbox"
    glasshouse = next(entry for entry in index.albums if entry.title == "Glasshouse")
    assert glasshouse.with_cover == 0 and glasshouse.cover_record_id is None
    assert glasshouse.year_text == "2019" and glasshouse.formats == ("mp3",)
    single = next(entry for entry in index.albums if entry.title == "Radio Heart")
    assert single.one_track and single.first_title == "Radio Heart"
    # The order is the key's: album artist, then title.
    assert [entry.key for entry in index.albums] == sorted(entry.key for entry in index.albums)


def test_spellings_spacing_and_case_fold_into_one_album_and_disc_titles_stay_apart() -> None:
    rows = [
        (
            1,
            "Hits",
            "The Band",
            None,
            1990,
            None,
            "Pop",
            1,
            1,
            1,
            "2026-01-01",
            "A",
            "a.mp3",
        ),
        (
            2,
            "hits ",
            "the  band",
            None,
            1991,
            None,
            "Pop",
            0,
            1,
            2,
            "2026-02-01",
            "B",
            "b.flac",
        ),
        (
            3,
            "Hits (Disc 2)",
            "The Band",
            None,
            None,
            "1992-01-01",
            None,
            1,
            2,
            1,
            "",
            "C",
            "c.mp3",
        ),
        (4, "  ", "The Band", None, None, None, None, 0, None, None, "", "D", "d.mp3"),
        (5, "Solo", None, "Someone", None, None, None, 1, None, None, "", "E", "e.mp3"),
    ]
    albums, without = group_rows(rows)

    by_title = {entry.title.casefold(): entry for entry in albums}
    assert without == 1
    assert by_title["hits"].tracks == 2 and by_title["hits"].with_cover == 1
    assert by_title["hits"].formats == ("flac", "mp3")
    assert by_title["hits"].year_text == "1990\u20131991"
    assert by_title["hits"].added_at == "2026-02-01"
    assert by_title["hits (disc 2)"].tracks == 1 and by_title["hits (disc 2)"].year_min == 1992
    # No album-artist tag: the track artist owns the album.
    assert by_title["solo"].owner == "Someone"


def test_states_badges_and_the_why_sentence(
    session_factory: SessionFactory, seeded: list[Path]
) -> None:
    index = read_album_index(session_factory)
    by_title = {entry.title: entry for entry in index.albums}
    rules = AlbumRules()
    # The tracks waiting in Review come with the journals' read (after the fingerprints).
    facts = read_album_facts(session_factory, index)
    assert facts.in_review == {by_title["Box"].key: 1}

    glasshouse = album_states(by_title["Glasshouse"], facts, rules)
    assert glasshouse.no_cover and glasshouse.needs_attention and glasshouse.badge == "no_cover"
    assert why_flagged(by_title["Glasshouse"], glasshouse, rules, facts).startswith(
        "None of its 2 tracks has a cover."
    )
    hymns = album_states(by_title["Hymns for Low Water"], facts, rules)
    assert hymns.some_missing and hymns.badge == "some_missing"
    assert "1 of its 2 tracks has no cover." in why_flagged(
        by_title["Hymns for Low Water"], hymns, rules, facts
    )
    box = album_states(by_title["Box"], facts, rules)
    assert box.ready and box.badge == "ready" and not box.needs_attention
    assert "1 track waits in Review" in why_flagged(by_title["Box"], box, rules, facts)
    northern = album_states(by_title["Northern Line"], facts, rules)
    assert northern.badge is None
    assert why_flagged(by_title["Northern Line"], northern, rules, facts).startswith(
        "Nothing to fix"
    )
    # Applied (this session) comes first; Approved next; then the cover problems.
    applied = album_states(
        by_title["Glasshouse"],
        _facts(approved=frozenset({by_title["Glasshouse"].key})),
        rules,
        {by_title["Glasshouse"].key},
    )
    assert applied.badge == "applied"
    approved = album_states(
        by_title["Glasshouse"], _facts(approved=frozenset({by_title["Glasshouse"].key})), rules
    )
    assert approved.badge == "approved"
    assert BADGE_ORDER[:3] == ("applied", "approved", "no_cover")
    # No rule code and no amber anywhere a user reads.
    for entry in index.albums:
        sentence = why_flagged(entry, album_states(entry, facts, rules), rules, facts)
        assert "(" not in sentence.replace("(Disc", "")


def test_a_live_show_is_told_by_the_chosen_setting(
    session_factory: SessionFactory, seeded: list[Path]
) -> None:
    index = read_album_index(session_factory)
    orpheum = next(entry for entry in index.albums if entry.title == "Live at the Orpheum")
    cornell = next(entry for entry in index.albums if entry.title == "Cornell, 1977-05-08")

    assert is_live_show(orpheum, "genre") and not is_live_show(cornell, "genre")
    assert is_live_show(cornell, "title_pattern") and is_live_show(orpheum, "title_pattern")
    assert is_live_show(cornell, "either") and is_live_show(orpheum, "either")
    assert not is_live_show(orpheum, "off") and not is_live_show(cornell, "off")
    assert looks_like_live_show_title("1977-05-08: Barton Hall, Cornell")
    assert looks_like_live_show_title("MTV Unplugged")
    assert not looks_like_live_show_title("Live Through This")
    assert not looks_like_live_show_title("1999")
    states = album_states(orpheum, _facts(), AlbumRules(live_show_detection="genre"))
    sentence = why_flagged(orpheum, states, AlbumRules(), _facts())
    assert states.live_show and "live show" in sentence and "poster" in sentence


def test_small_and_mixed_covers_come_only_from_the_cover_facts(
    session_factory: SessionFactory, seeded: list[Path]
) -> None:
    index = read_album_index(session_factory)
    northern = next(entry for entry in index.albums if entry.title == "Northern Line")
    summary = AlbumCoverSummary(tracks_with_facts=2, tracks_total=2, short_side=240, mixed=True)

    # No facts read yet: a summary is ignored, whatever it says.
    without = album_states(northern, _facts(summaries={northern.key: summary}), AlbumRules())
    assert not without.small_cover and not without.mixed_covers
    with_facts = _facts(summaries={northern.key: summary}, with_facts=2)
    states = album_states(northern, with_facts, AlbumRules())
    assert states.small_cover and states.mixed_covers and states.badge == "mixed_covers"
    assert states.needs_attention
    assert "240 px on its shorter side, under the 300 px" in why_flagged(
        northern, states, AlbumRules(), with_facts
    )
    # The threshold is the Albums view's own setting.
    assert not album_states(
        northern, with_facts, AlbumRules(small_cover_min_pixels=200)
    ).small_cover


def test_album_reads_and_prepared_selection_keep_values_without_record_wrappers(
    session_factory: SessionFactory, seeded: list[Path]
) -> None:
    def tracked_ids() -> set[int]:
        gc.collect()
        record_types = (AlbumEntry, AlbumCoverSummary, AlbumStates)
        return {id(obj) for obj in gc.get_objects() if type(obj) in record_types}

    before = tracked_ids()
    index = read_album_index(session_factory)
    key = index.albums[0].key
    facts = _facts(summaries={key: AlbumCoverSummary(1, 2, 250, True)}, with_facts=1)
    selection = AlbumSelection(index, facts, AlbumRules())
    selection.prepare()
    assert selection.counts()["small_cover"] == 1
    assert selection.select(album_filter="small_cover") == [index.by_key[key]]
    assert facts.summaries[key] == AlbumCoverSummary(1, 2, 250, True)
    assert selection.states[key].small_cover
    assert not (tracked_ids() - before)


def test_filters_counts_and_every_sort_in_both_directions(
    session_factory: SessionFactory, seeded: list[Path]
) -> None:
    index = read_album_index(session_factory)
    selection = AlbumSelection(index, read_album_facts(session_factory, index), AlbumRules())

    counts = selection.counts()
    assert counts["all"] == 7
    assert counts["no_cover"] == 2 and counts["some_missing"] == 1
    assert counts["needs_attention"] == 3 and counts["check_cover"] == 0
    assert counts["small_cover"] == 0 and counts["not_identified"] == 7
    assert [entry.title for entry in selection.select(album_filter="no_cover")] == [
        "Glasshouse",
        "Live at the Orpheum",
    ]
    assert {entry.title for entry in selection.select(text_filter="neon")} == {
        "Live at the Orpheum",
        "Cornell, 1977-05-08",
    }
    assert [entry.title for entry in selection.select(one_track="singles")] == [
        "Radio Heart",
        "Cornell, 1977-05-08",
    ]
    assert "Radio Heart" not in {entry.title for entry in selection.select(one_track="hide")}
    assert selection.one_track_count() == 2
    for sort in SORTS:
        ascending = selection.select(sort=sort)
        descending = selection.select(sort=sort, descending=True)
        assert len(ascending) == len(descending) == 7, sort
    by_tracks = [entry.tracks for entry in selection.select(sort="tracks", descending=True)]
    assert by_tracks == sorted(by_tracks, reverse=True)
    titles = [entry.title.casefold() for entry in selection.select(sort="album")]
    assert titles == sorted(titles)
    # Albums without a genre come last in either direction.
    genres = [entry.genre for entry in selection.select(sort="genre", descending=True)]
    assert genres[:2] == ["Rock", "Live Performance"] and set(genres[2:]) == {None}
    years = [entry.year_min for entry in selection.select(sort="year")]
    assert years == sorted(year for year in years if year is not None) + [
        year for year in years if year is None
    ]
    by_state = [selection.states[entry.key].badge for entry in selection.select(sort="cover_state")]
    assert by_state[:2] == ["no_cover", "no_cover"] and by_state[-1] is None


def test_unfiltered_album_selection_reuses_the_ordered_rows(
    session_factory: SessionFactory, seeded: list[Path]
) -> None:
    index = read_album_index(session_factory)
    selection = AlbumSelection(index, _facts(), AlbumRules())

    assert selection.select_rows() is index.albums
    for sort in SORTS:
        for descending in (False, True):
            ordered = selection._ordered(sort, descending)
            assert selection.select_rows(sort=sort, descending=descending) is ordered
            assert selection.select_rows(sort=sort, descending=descending) is ordered

    assert len(selection.select_rows(one_track="hide")) < len(index.albums)
    assert len(selection.select_rows(text_filter="neon")) < len(index.albums)


def test_check_cover_reads_the_journal_function_and_the_pending_retries(
    session_factory: SessionFactory, seeded: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    index = read_album_index(session_factory)
    by_title = {entry.title: entry for entry in index.albums}

    calls: list[dict[str, Any]] = []
    now = datetime.now(UTC)

    def marker(
        path: str, values: dict[str, Any], record_id: int | None, *, followed: bool = False
    ) -> MarkedCoverCommit:
        return MarkedCoverCommit(
            operation_id=path,
            source_path=path,
            committed_at=now,
            marker=values,
            provider_key=None,
            expected_url=None,
            payload_sha256=None,
            journal_path="D:/old/name.mp3" if followed else path,
            inventory_record_id=record_id,
            followed=followed,
        )

    def commits(_session: Any, **kwargs: Any) -> tuple[MarkedCoverCommit, ...]:
        calls.append(kwargs)
        return (
            marker(
                str(seeded[4]), {"representative": True}, by_title["Northern Line"].record_ids[0]
            ),
            # Written under a former name: the function follows it to the track's record.
            marker(
                str(seeded[6]),
                {"representative": True},
                by_title["Radio Heart"].record_ids[0],
                followed=True,
            ),
            # A removed file: no record holds it, so no album counts it.
            marker("D:/removed/gone.mp3", {"representative": True}, None),
            marker(str(seeded[5]), {"below_preferred_size": {"width": 200}}, None),
        )

    monkeypatch.setattr(album_index, "marked_cover_commits", commits)
    with session_factory() as session:
        session.add(
            AppSettingModel(
                key=REVIEWED_COVER_RETRIES_KEY,
                value=json.dumps(
                    {
                        "schema_version": 1,
                        "items": [
                            {"path": str(seeded[10]), "choice": {"sha256": "a" * 64}},
                            {"path": str(seeded[11]), "choice": {"sha256": "a" * 64}},
                        ],
                    }
                ),
                updated_at=datetime.now(UTC),
            )
        )
        session.commit()

    facts = read_album_facts(session_factory, index)

    assert calls and calls[0]["limit"] == 2000
    assert facts.check[by_title["Northern Line"].key] == CheckCover(stand_in=1, waiting=0)
    assert facts.check[by_title["Radio Heart"].key] == CheckCover(stand_in=1, waiting=0)
    assert facts.check[by_title["Box"].key] == CheckCover(stand_in=0, waiting=2)
    # A cover only marked as small at its write is no Check cover (Small cover is the facts').
    assert set(facts.check) == {
        by_title["Northern Line"].key,
        by_title["Radio Heart"].key,
        by_title["Box"].key,
    }
    assert facts.loaded and not facts.facts_available
    selection = AlbumSelection(index, facts, AlbumRules())
    box = selection.states[by_title["Box"].key]
    assert box.check_cover and box.badge == "check_cover" and box.needs_attention
    sentence = why_flagged(by_title["Box"], box, AlbumRules(), facts)
    assert "could not be fetched when 2 tracks were written" in sentence
    assert selection.counts()["check_cover"] == 3


def test_the_operation_document_has_the_cover_state_and_no_picture_sizes(
    session_factory: SessionFactory, seeded: list[Path]
) -> None:
    index = read_album_index(session_factory)
    entry = next(entry for entry in index.albums if entry.title == "Glasshouse")
    facts = _facts()
    document = album_document(entry, album_states(entry, facts, AlbumRules()), AlbumRules(), facts)

    assert document["cover_state"] == "no_cover"
    assert document["cover_states"] == ["no_cover"]
    assert document["needs_attention"] is True
    assert document["tracks_without_cover"] == 2
    assert document["why"].startswith("None of its 2 tracks")
    assert not {"short_side", "width", "height", "size"} & set(document)
    assert set(FILTERS) >= {"needs_attention", "small_cover", "mixed_covers", "not_identified"}


def test_the_read_counts_only_the_library_scope(
    session_factory: SessionFactory, tmp_path: Path
) -> None:
    seed_tracks(session_factory, tmp_path / "Music", [SeedTrack("In", "A", "One")])
    seed_tracks(
        session_factory,
        tmp_path / "Other",
        [SeedTrack("Elsewhere", "B", "Two")],
        files=[tmp_path / "Other" / "two.mp3"],
    )
    # Both folders are saved roots: both albums count; an unavailable file does not.
    from sqlalchemy import update

    from beatneat.db.models import InventoryRecordModel

    with session_factory() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.album == "Elsewhere")
            .values(status="unavailable")
        )
        session.commit()
    assert {entry.title for entry in read_album_index(session_factory).albums} == {"In"}
