"""Review in a browser's read model (0.8.62, T0913): keyset pages, the shared facets index,
cursors, references and the Review revision."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from beatneat.application.review_facets import (
    ReviewDynamic,
    ReviewQuery,
    facets_of,
    query_bits,
    row_facet_mask,
)
from beatneat.automation.browser_review.projection import (
    Cursor,
    Display,
    QueueQuery,
    RefCodec,
    StaleReference,
    build_index,
    review_markers,
    row_facts,
)
from beatneat.domain.identification import ReviewQueueItem
from beatneat.ui import review_facets as desktop_facets

from .conftest import Review

pytestmark = pytest.mark.allow_loopback


def _item(number: int, **values: Any) -> ReviewQueueItem:
    base: dict[str, Any] = {
        "inventory_record_id": number,
        "path": f"C:\\Music\\Artist {number % 3}\\Album\\{number:02d} Song.mp3",
        "current_title": f"Song {number}",
        "current_artist": f"Artist {number % 3}",
        "current_album": "Album",
        "current_album_artist": None,
        "current_track_number": number,
        "current_track_total": 20,
        "current_disc_number": None,
        "current_disc_total": None,
        "top_candidate_id": f"candidate-{number}",
        "proposed_title": f"Song {number}",
        "proposed_artist": f"Artist {number % 3}",
        "proposed_album": "Album (Remastered)" if number % 2 else "Album",
        "confidence_score": 1.0 - number / 100,
        "evidence_confidence": None,
        "evidence_confidence_json": None,
        "candidate_count": 1,
        "review_state": "required",
        "provider": "musicbrainz",
        "reason": "",
        "candidate_status": "proposed",
        "duration_integrity": None,
    }
    base.update(values)
    return ReviewQueueItem(**base)


def test_the_desktop_and_the_browser_share_one_facet_module() -> None:
    assert desktop_facets.facets_of is facets_of
    assert desktop_facets.row_facet_mask is row_facet_mask


def test_the_index_answers_as_the_desktop_facets_do() -> None:
    items = [_item(number) for number in range(1, 21)]
    kinds = ["none"] * len(items)
    index = build_index(
        items,
        kinds,
        revision="r1",
        held=frozenset({3}),
        confidence_routing="score",
        confidence_threshold=85,
    )
    masks = [
        row_facts(item, path_kind="none", confidence_routing="score", confidence_threshold=85).mask
        for item in items
    ]
    expected = facets_of(
        masks,
        items,
        folders=[str(Path(item.path).parent).casefold() for item in items],
        decide=[True] * len(items),
        awaits_apply=[False] * len(items),
        applied=[False] * len(items),
    )
    query = ReviewQuery("decide", frozenset({"change:album"}), ())
    dynamic = ReviewDynamic(threshold_percent=85)
    assert index.facets.bits["change:album"] == expected.bits["change:album"]
    assert query_bits(index.facets, query, dynamic) == query_bits(expected, query, dynamic)
    assert index.rows == 20
    assert index.held_bits() == 1 << index.position[3]


def test_queries_are_bounded_and_validated() -> None:
    assert QueueQuery.parse(state=None, facets=None, search=None, sort=None, descending=False).plain
    with pytest.raises(ValueError):
        QueueQuery.parse(state="secret", facets=None, search=None, sort=None, descending=False)
    with pytest.raises(ValueError):
        QueueQuery.parse(
            state="all", facets="issue:unknown", search=None, sort=None, descending=False
        )
    with pytest.raises(ValueError):
        QueueQuery.parse(
            state="all",
            facets=None,
            search=" ".join(f"w{n}" for n in range(9)),
            sort=None,
            descending=False,
        )
    with pytest.raises(ValueError):
        QueueQuery.parse(state="all", facets=None, search=None, sort="path", descending=False)
    query = QueueQuery.parse(
        state="all",
        facets="issue:low,change:album",
        search="Beatles  beatles",
        sort="artist",
        descending=True,
    )
    assert query.terms == ("beatles",)
    assert not query.plain


def test_a_cursor_is_bound_to_its_query() -> None:
    query = QueueQuery.parse(state="decide", facets=None, search=None, sort=None, descending=False)
    other = replace(query, state="all")
    cursor = Cursor(query.digest(), "rev", 0.5, 42).encode()
    assert Cursor.decode(cursor, query).record_id == 42
    with pytest.raises(ValueError):
        Cursor.decode(cursor, other)
    with pytest.raises(ValueError):
        Cursor.decode("not-a-cursor", query)


def test_references_are_keyed_opaque_and_bounded() -> None:
    refs = RefCodec(limit=3)
    first = refs.row(1001)
    assert refs.row(1001) == first
    assert "1001" not in first
    assert refs.row_id(first) == 1001
    for number in range(2, 6):
        refs.row(number)
    with pytest.raises(StaleReference):
        refs.row_id(first)
    assert RefCodec().row(1001) != first
    job = refs.run("run-123")
    assert "run-123" not in job and refs.run_id(job) == "run-123"


def test_names_are_folder_relative_unless_full_paths_are_on() -> None:
    display = Display(False, (Path("C:\\Music"),))
    assert display.name("C:\\Music\\A\\B\\01.mp3") == "A\\B\\01.mp3"
    assert display.name("D:\\Other\\01.mp3") == "01.mp3"
    assert (
        Display(True, (Path("C:\\Music"),)).name("C:\\Music\\A\\01.mp3") == "C:\\Music\\A\\01.mp3"
    )


def test_the_first_page_is_one_indexed_read_and_pages_never_repeat(review: Review) -> None:
    model = review.runtime.model
    query = QueueQuery.parse(state="all", facets=None, search=None, sort=None, descending=False)
    page = model.page(query, cursor=None, limit=1)
    assert page.source == "database"
    assert len(page.rows) == 1
    seen = {page.rows[0]["ref"]}
    cursor = page.cursor
    while cursor:
        page = model.page(query, cursor=cursor, limit=1)
        for row in page.rows:
            assert row["ref"] not in seen
            seen.add(row["ref"])
        cursor = page.cursor
    assert seen


def test_filters_wait_for_the_index_then_answer_from_it(review: Review) -> None:
    model = review.runtime.model
    query = QueueQuery.parse(
        state="all",
        facets="change:title,change:album,change:artist",
        search=None,
        sort=None,
        descending=False,
    )
    model.build_now()
    page = model.page(query, cursor=None, limit=50)
    assert page.source in {"index", "index_refreshing"}
    counts = model.counts(query, ())
    assert counts["loading"] is False
    assert counts["counts"]["shown"] == len(page.rows)


def test_a_decision_made_anywhere_changes_the_revision_at_the_next_check(review: Review) -> None:
    from sqlalchemy import text as sql

    revision = review.runtime.model.revision

    def check() -> str:
        revision._checked = float("-inf")  # the next poll
        return revision.current()

    first = check()
    with review.service.session_factory() as session:
        assert len(review_markers(session)) == 3
    # Another window (the service's own writer connection, not the browser's reads) approves,
    # undoes and keeps as is: each is seen at the next check.
    item = review.runtime.model.item(
        review.runtime.model.page(
            QueueQuery.parse(state="decide", facets=None, search=None, sort=None, descending=False),
            cursor=None,
        ).rows[0]["_record_id"]
    )
    assert item is not None
    review.service.approve(review.seeded.source_path, item.top_candidate_id)
    approved = check()
    assert approved != first
    review.service.unapprove(review.seeded.source_path)
    undone = check()
    assert undone != approved
    review.service.reject(review.seeded.source_path, item.top_candidate_id, reason="kept")
    kept = check()
    assert kept != undone
    # A write to a table Review does not read (a run's heartbeat, a scan job) changes nothing.
    with review.service.session_factory.begin() as session:
        session.execute(sql("CREATE TABLE IF NOT EXISTS unrelated_heartbeat (beat INTEGER)"))
        session.execute(sql("INSERT INTO unrelated_heartbeat VALUES (1)"))
    assert check() == kept
    revision.bump()
    assert check() != kept


class _Repository:
    """The shared projection as a list: each record's row and its shown confidence."""

    def __init__(self, rows: dict[int, float]) -> None:
        self.rows = rows
        self.reads: list[int] = []
        self.projected: list[int] = []

    def queue_keys(self, *, state: str, record_ids: list[int]) -> list[tuple[float, int]]:
        self.reads.append(len(record_ids))
        return [(self.rows[record], record) for record in record_ids if record in self.rows]

    def list_queue_page(
        self, *, limit: int, state: str, record_ids: list[int], after: Any = None
    ) -> list[ReviewQueueItem]:
        self.projected.append(len(record_ids))
        return [
            _item(record, confidence_score=self.rows[record])
            for record in record_ids
            if record in self.rows
        ][:limit]


def test_the_confidence_walk_pages_in_the_exact_queue_order(review: Review) -> None:
    import random
    from array import array

    generator = random.Random(862)
    rows: dict[int, float] = {}
    candidates: list[tuple[float, int]] = []
    for record in range(1, 1201):
        shown = round(generator.random(), 2)
        if record % 7:
            rows[record] = shown  # some records show no row in this state
        candidates.append((shown, record))
        for _extra in range(generator.randrange(3)):
            # Other candidates of the record, some above the one it shows.
            candidates.append((round(generator.random(), 2), record))
    candidates.sort(key=lambda pair: (-pair[0], pair[1]))
    walk = (
        array("d", [score for score, _ in candidates]),
        array("q", [record for _, record in candidates]),
    )
    model = review.runtime.model
    model._walk = lambda state: walk  # type: ignore[method-assign]
    repository = _Repository(rows)
    expected = sorted(rows.items(), key=lambda pair: (-pair[1], pair[0]))
    shown: list[int] = []
    after = None
    while True:
        page = model._keyset_items(repository, "decide", after, 51)  # type: ignore[arg-type]
        shown.extend(item.inventory_record_id for item in page[:50])
        if len(page) <= 50:
            break
        last = page[49]
        after = (last.confidence_score, last.inventory_record_id)
    assert shown == [record for record, _score in expected]
    # Each page read only the records the walk met, in chunks, never the whole projection,
    # and projected only the rows it shows (and the one after them).
    assert max(repository.reads) <= 200
    assert max(repository.projected) <= 51


def test_pages_read_bounded_prefixes_while_the_walk_is_built(
    review: Review, monkeypatch: pytest.MonkeyPatch
) -> None:
    import random
    from array import array

    from beatneat.automation.browser_review import projection

    generator = random.Random(8620)
    rows: dict[int, float] = {}
    candidates: list[tuple[float, int]] = []
    for record in range(1, 701):
        shown = round(generator.random(), 1)  # many ties
        if record % 5:
            rows[record] = shown
        candidates.append((shown, record))
        for _extra in range(generator.randrange(3)):
            candidates.append((round(generator.random(), 1), record))
    candidates.sort(key=lambda pair: (-pair[0], pair[1]))
    asked: list[int | None] = []

    def prefix(state: str, *, below: Any, inclusive: bool, limit: int | None) -> Any:
        asked.append(limit)
        chosen = [
            pair
            for pair in candidates
            if below is None
            or (pair[0] <= below[0] if inclusive else (-pair[0], pair[1]) > (-below[0], below[1]))
        ][:limit]
        return array("d", [s for s, _ in chosen]), array("q", [r for _, r in chosen])

    model = review.runtime.model
    monkeypatch.setattr(projection, "_PREFIX_ROWS", 37)
    monkeypatch.setattr(model, "_walk", lambda state: None)
    monkeypatch.setattr(model, "_ensure_walk", lambda state: None)
    monkeypatch.setattr(model, "_candidates", prefix)
    repository = _Repository(rows)
    expected = [record for record, _ in sorted(rows.items(), key=lambda p: (-p[1], p[0]))]
    shown: list[int] = []
    after = None
    while True:
        page = model._keyset_items(repository, "decide", after, 26)  # type: ignore[arg-type]
        shown.extend(item.inventory_record_id for item in page[:25])
        if len(page) <= 25:
            break
        after = (page[24].confidence_score, page[24].inventory_record_id)
    assert shown == expected
    assert set(asked) == {37}
