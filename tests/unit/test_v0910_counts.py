"""0.9.10: counts that were wrong or that disagreed, each where it is made.

That every place counts the same files is tested in ``test_v0910_one_library``.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, column, func, literal, select, table, text
from tests.unit.application.batch_runs import batch_library
from tests.unit.application.library_statistics_support import (
    Track,
    add_root,
    add_scan_job,
    seed_tracks,
)

from beatneat.application.activity_feed import read_activity
from beatneat.application.cover_facts import cover_facts_coverage
from beatneat.application.library_checkup import read_checkup_summary, run_checkup
from beatneat.application.review_lists import KEPT_LIST_LIMIT, count_kept_tracks, read_kept_tracks
from beatneat.application.tool_states import read_tool_states
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.folded_text import NAME_SEPARATOR, contains_text, folded_name, name_key

BAD = '[{"code":"frame_error","severity":"fail","message":"made up"}]'


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    opened = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        yield opened
    finally:
        opened.close()


def _damage(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE inventory_records SET audio_integrity_findings = :bad "
                "WHERE audio_integrity_state = 'fail'"
            ),
            {"bad": BAD},
        )


# -- Kept in Review --------------------------------------------------------------------------------


def _kept_page(service: AutomationService, **asked: Any) -> dict[str, Any]:
    return dict(
        service.invoke(
            "review.queue.page", {"state": "kept", "limit": 100, "include_counts": True, **asked}
        )
    )


def test_kept_loses_no_song_beyond_the_limit_of_its_list(
    service: AutomationService, tmp_path: Path
) -> None:
    songs = KEPT_LIST_LIMIT + 2
    seed_tracks(
        service.engine,
        tmp_path / "Music",
        [Track(f"song-{number:05}.mp3", review_state="rejected") for number in range(songs)],
    )
    service.review_read_model().build_now()

    for term, found in (("song-00000", 1), ("song-05001", 1), ("nosuch", 0), ("SONG-0000", 10)):
        page = _kept_page(service, search=term)
        counts = page["counts"]["counts"]
        assert (page["count"], counts["shown"], counts["state:kept"]) == (found, found, found), term

    titles: list[str] = []
    cursor = None
    while True:
        page = _kept_page(service, **({"cursor": cursor} if cursor else {}))
        assert page["counts"]["counts"]["shown"] == songs
        titles += [row["title"] for row in page["rows"]]
        cursor = page["cursor"]
        if not cursor:
            break
    assert len(titles) == len(set(titles)) == songs

    with service.session_factory() as session:
        # The desktop shows the newest of them, and their whole number.
        assert len(read_kept_tracks(session)) == KEPT_LIST_LIMIT
        assert count_kept_tracks(session) == songs


# -- Activity --------------------------------------------------------------------------------------


def test_nothing_is_left_to_undo_once_everything_is_back(tmp_path: Path) -> None:
    with batch_library("tempo_key", tmp_path) as library:
        run = library.write()
        library.service.undo_review_apply(run["result"]["items"][0]["operation_id"])
        (written,) = [row for row in library.rows() if row.title.startswith("Wrote")]
        assert (written.count, written.undo_count) == (3, 2)

        library.undo(run)

        add_scan_job(library.service.engine, "2026-11-01 13:00:00.000000")
        rows = read_activity(library.sessions).entries
        assert any("scans" in row.filters for row in rows)
        assert {row.title: row.undo_count for row in rows if row.undo_count} == {}


# -- the check-up ----------------------------------------------------------------------------------


def test_a_saved_result_that_counted_other_files_says_check_again(
    service: AutomationService, tmp_path: Path
) -> None:
    factory = service.session_factory
    for name in ("Music", "Old"):
        add_root(service.engine, tmp_path / name)
        seed_tracks(
            service.engine, tmp_path / name, [Track("1.mp3", integrity="fail"), Track("2.mp3")]
        )
    _damage(service.engine)
    run_checkup(factory, checks=["integrity", "genres"])
    assert read_checkup_summary(factory).findings == 2 + 4

    # The folder is taken off the Library: two songs, one damaged and both without a genre.
    with service.engine.begin() as connection:
        connection.execute(text("DELETE FROM scan_roots WHERE path LIKE '%Old'"))

    summary, tools = read_checkup_summary(factory), read_tool_states(factory)
    assert summary.findings == 0 and not summary.clear
    assert tools["genres"].text == "Check again"

    run_checkup(factory, checks=["integrity", "genres"])
    assert read_checkup_summary(factory).findings == 1 + 2


def test_other_junk_genres_take_the_saved_count_back(
    service: AutomationService, tmp_path: Path
) -> None:
    factory = service.session_factory
    seed_tracks(
        service.engine, tmp_path / "Music", [Track("1.mp3", genre="Rock"), Track("2.mp3", genre="")]
    )
    settings = service._settings
    assert run_checkup(factory, checks=["genres"], settings=settings())["items"][0]["found"] == 1

    service.update_settings({"junk_genres": ["Rock"]})

    assert read_checkup_summary(factory).findings == 0
    assert run_checkup(factory, checks=["genres"], settings=settings())["items"][0]["found"] == 2
    listed = service.invoke("library.inventory.list", {"need": "no_genre"})
    assert listed["total"] == 2


def test_a_missing_file_is_counted_once(service: AutomationService, tmp_path: Path) -> None:
    root = tmp_path / "Music"
    add_root(service.engine, root)
    seed_tracks(
        service.engine, root, [Track("1.mp3"), Track("2.mp3", status="missing"), Track("3.mp3")]
    )
    (integrity,) = run_checkup(service.session_factory, checks=["integrity"])["items"]
    assert integrity["never"] + integrity["unread"] == 3
    coverage = cover_facts_coverage(service.session_factory)
    assert (coverage.tracks_in_scope, coverage.unread + coverage.gone) == (2, 1)


def test_without_saved_folders_hidden_and_gone_files_stay_out(
    service: AutomationService, tmp_path: Path
) -> None:
    seed_tracks(
        service.engine,
        tmp_path / "Music",
        [Track("1.mp3"), Track(".2.mp3"), Track("3.mp3", status="unavailable")],
    )
    listed = service.invoke("library.inventory.list", {"include_view_counts": True})
    pipeline = service.invoke("library.pipeline.summary", {})
    assert (listed["total"], listed["view_counts"]["all"], pipeline["total"]) == (1, 1, 1)


# -- names and searches ----------------------------------------------------------------------------

NAMES = (
    *("Straße", "STRASSE", "straẞe", "Strase", "Été", "ÉTÉ", "été", "Ete", "ΣΊΣΥΦΟΣ", "Σίσυφος"),
    *(
        "Two  words",
        "two words",
        " Two words ",
        "Two\twords",
        "\ntwo words",
        "100% _live_",
        "100 live",
        "a/b\\c",
    ),
    *("ﬁne", "fine", "", " "),
)
WORDS = (
    *("Straße", "strasse", "STRASSE", "ße", "ss", "été", "É", "e", "σίσυφοσ", "Σ", "%", "_", "/"),
    *("\\", "ﬁ", "two w", "live", "."),
)


def test_a_search_finds_every_spelling_that_python_finds(service: AutomationService) -> None:
    pairs = [(name, other) for name in NAMES for other in (None, "Ann", "Straße")]
    with service.engine.connect() as connection:
        connection.execute(text("CREATE TEMP TABLE names (id INTEGER, one TEXT, two TEXT)"))
        for index, (one, two) in enumerate(pairs):
            connection.execute(
                text("INSERT INTO names VALUES (:id, :one, :two)"),
                {"id": index, "one": one, "two": two},
            )
        names = table("names", column("id"), column("one"), column("two"))
        for word in WORDS:
            found = set(
                connection.scalars(
                    select(names.c.id).where(contains_text(word, (names.c.one, names.c.two)))
                )
            )
            wanted = {
                index
                for index, pair in enumerate(pairs)
                if any(word.casefold() in (value or "").casefold() for value in pair)
            }
            # The sign "ﬁ" is found by who types it, and by no other word.
            signs = {index for index, pair in enumerate(pairs) if "ﬁ" in pair[0]}
            assert found - signs == wanted - signs, word
            assert word != "ﬁ" or signs <= found


def test_names_are_one_name_in_the_database_and_in_python(service: AutomationService) -> None:
    with service.engine.connect() as connection:
        for name in NAMES:
            trimmed = func.nullif(func.trim(literal(name)), "")
            assert connection.scalar(select(name_key(trimmed))) == (folded_name(name) or None), name
            album = literal("Ann").op("||")(NAME_SEPARATOR).op("||")(trimmed)
            key = connection.scalar(select(name_key(album)))
            assert key == (
                f"ann{NAME_SEPARATOR}{folded_name(name)}" if folded_name(name) else None
            ), name
