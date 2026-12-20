"""0.8.64: Review in a browser marks an audio finding from an older audit version as the desktop
Review does, and counts such files apart from damaged ones.

The desktop's Integrity column says "Checked by an older version: check again" for such a file
(0.8.63) and never calls it damaged. The browser showed nothing. Now its rows carry the same
badge from the same function, its inspector the same line, and its rail (shared with the
desktop's) a "Checked by an older version" entry whose count is apart from Damaged source.
Synthetic library only (``seed_synthetic_uat``).
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.browser_review.conftest import Review

from beatneat.application.review_facets import (
    BITS,
    FACETS,
    GROUPS,
    ISSUES,
    ReviewDynamic,
    ReviewQuery,
    counts_for,
    facets_of,
    row_facet_mask,
)
from beatneat.application.review_rows import review_damage_badge
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.audit_currency import AUDIT_VERSION
from beatneat.domain.identification import ReviewQueueItem
from beatneat.domain.source_damage import DAMAGED_SOURCE_BADGE, OUTDATED_GUIDANCE, OUTDATED_LABEL
from beatneat.ui import review_items

_ASSETS = Path(__file__).resolve().parents[4] / "src" / "beatneat" / "assets" / "browser_review"
# What an older audit (media-structural-v6) said of MPEG Layer II under an .mp3 name.
OLD_DAMAGE = [
    {
        "code": "mpeg_header_missing",
        "severity": "fail",
        "summary": "No consecutive MPEG Layer III audio frames were found near the start.",
    }
]
CURRENT_DAMAGE = [
    {"code": "parser_failed", "severity": "fail", "summary": "The parser could not read it."}
]


def _audit(review: Review, path: Path, findings: list[dict[str, str]], *, version: str) -> None:
    with review.service.session_factory.begin() as session:
        repository = InventoryRepository(session)
        record = repository.get_by_path(path)
        assert record is not None
        assert repository.save_audio_integrity_if_current(
            inventory_record_id=record.id,
            expected_size_bytes=record.size_bytes,
            expected_modified_time_ns=record.modified_time_ns,
            state="fail",
            summary=f"Fail · {len(findings)} audit finding(s)",
            findings_document=json.dumps(findings),
            audit_version=version,
            checked_at=datetime(2026, 11, 1, tzinfo=UTC),
        )


def _item(record_id: int, **values: Any) -> ReviewQueueItem:
    base: dict[str, Any] = {
        "inventory_record_id": record_id,
        "path": f"C:\\Music\\Synthetic Act\\{record_id:02d} Song.mp3",
        "current_title": f"Song {record_id}",
        "current_artist": "Synthetic Act",
        "current_album": "Synthetic Album",
        "current_album_artist": None,
        "current_track_number": record_id,
        "current_track_total": 12,
        "current_disc_number": None,
        "current_disc_total": None,
        "top_candidate_id": f"candidate-{record_id}",
        "proposed_title": f"Song {record_id}",
        "proposed_artist": "Synthetic Act",
        "proposed_album": f"Synthetic Album {record_id}",
        "confidence_score": 0.99,
        "candidate_count": 1,
        "review_state": "required",
        "provider": "musicbrainz",
        "reason": "",
    }
    base.update(values)
    return ReviewQueueItem(**base)


# -- one badge, one rail ------------------------------------------------------------------------


def test_the_desktop_and_the_browser_share_the_integrity_badge() -> None:
    assert review_items.review_damage_badge is review_damage_badge
    assert review_items.review_damage_lines is not None
    outdated = _item(1, integrity_outdated=True)
    damaged = _item(2, damaged_source=True, damage_findings=("The parser could not read it.",))
    assert review_damage_badge(outdated) == OUTDATED_LABEL
    assert review_damage_badge(damaged) == f"{DAMAGED_SOURCE_BADGE} · The parser could not read it."
    assert review_damage_badge(_item(3)) is None


def test_the_rail_counts_an_outdated_finding_apart_from_damage() -> None:
    facet = FACETS["issue:outdated"]
    assert facet in ISSUES.facets and facet.label == "Checked by an older version"
    assert "Check files again" in facet.tooltip
    items = [
        _item(1, integrity_outdated=True),
        _item(2, damaged_source=True),
        _item(3),
    ]
    masks = [row_facet_mask(item, path_kind="none", attention=False, shown=0.99) for item in items]
    assert masks[0] & 1 << BITS["issue:outdated"]
    assert not masks[0] & 1 << BITS["issue:damaged"]
    assert not masks[1] & 1 << BITS["issue:outdated"]
    facets = facets_of(
        masks,
        items,
        folders=["a", "b", "c"],
        decide=[True, True, True],
        awaits_apply=[False] * 3,
        applied=[False] * 3,
    )
    counts = counts_for(facets, ReviewQuery(), ReviewDynamic(threshold_percent=85))
    assert counts["issue:outdated"] == 1 and counts["issue:damaged"] == 1


@pytest.mark.allow_loopback
@pytest.mark.parametrize("letters", [False, True])
def test_the_browser_rail_lists_the_shared_facets_in_order(review: Review, letters: bool) -> None:
    if letters:
        review.settings(review_garbled_letters=True)
    cookie, proof = review.sign_in()
    response = review.get("/review/api/session", cookie, proof)
    assert response.status_code == 200
    displayed = response.json()["facet_groups"]
    assert displayed == [
        [
            group.key,
            group.label,
            [
                [facet.key, facet.label]
                for facet in group.facets
                if letters or facet.key != "issue:letters"
            ],
        ]
        for group in GROUPS
    ]
    issues = next(items for name, _, items in displayed if name == "issue")
    assert [key for key, _ in issues].count("issue:letters") == int(letters)
    script = (_ASSETS / "review.js").read_text(encoding="utf-8")
    assert "app.session.facet_groups.forEach" in script


def test_the_browser_table_has_the_desktops_integrity_column() -> None:
    shell = (_ASSETS / "review.html").read_text(encoding="utf-8")
    headers = re.findall(r'<th scope="col"[^>]*>([^<]*)</th>', shell[: shell.index("queue-rows")])
    assert "Integrity" in headers
    assert headers.index("Integrity") == headers.index("Confidence") + 1


def test_a_long_rail_label_never_squeezes_its_checkbox() -> None:
    """The label is a flex row; without this the new entry's box shrank under its 18 px target
    (``tests/browser`` measures it in a real browser where Playwright is installed)."""

    css = (_ASSETS / "review.css").read_text(encoding="utf-8")
    start = css.index('input[type="checkbox"] {')
    assert "flex: none" in css[start : css.index("}", start)]


# -- the rows, the inspector and the counts the browser reads -------------------------------------


def _rows(review: Review, cookie: str, proof: str, query: str = "") -> list[dict[str, Any]]:
    return list(review.get(f"/review/api/queue?state=all{query}", cookie, proof).json()["rows"])


def _counts(review: Review, cookie: str, proof: str) -> dict[str, int]:
    counts = review.get("/review/api/counts?state=all", cookie, proof).json()
    assert counts["loading"] is False
    return dict(counts["counts"])


@pytest.mark.allow_loopback
def test_an_outdated_finding_is_marked_and_counted_apart_in_the_browser(review: Review) -> None:
    model = review.runtime.model
    source = review.seeded.source_path
    cookie, proof = review.sign_in()
    (row,) = _rows(review, cookie, proof)
    # No finding: no badge.
    assert row["integrity"] is None and row["outdated"] is False and row["damaged"] is False

    _audit(review, source, OLD_DAMAGE, version="media-structural-v6")
    model.build_now()
    (row,) = _rows(review, cookie, proof)
    assert row["integrity"] == OUTDATED_LABEL
    assert row["outdated"] is True and row["damaged"] is False and row["needs_you"] is False
    # The desktop reads the same badge from the same row.
    item = model.item(review.runtime.refs.row_id(row["ref"]))
    assert item is not None and review_damage_badge(item) == row["integrity"]
    detail = review.get(f"/review/api/rows/{row['ref']}", cookie, proof).json()
    assert detail["warnings"][:2] == [OUTDATED_LABEL, OUTDATED_GUIDANCE]
    assert all("damaged" not in text.casefold() for text in detail["warnings"])
    assert detail["outdated"] is True and detail["damaged"] is False
    # Counted apart from damage, and the rail's entry lists it.
    counts = _counts(review, cookie, proof)
    assert counts["issue:outdated"] == 1 and counts["issue:damaged"] == 0
    assert [found["ref"] for found in _rows(review, cookie, proof, "&facets=issue:outdated")] == [
        row["ref"]
    ]
    assert _rows(review, cookie, proof, "&facets=issue:damaged") == []


@pytest.mark.allow_loopback
def test_a_current_failure_stays_a_damaged_source_in_the_browser(review: Review) -> None:
    model = review.runtime.model
    _audit(review, review.seeded.source_path, CURRENT_DAMAGE, version=AUDIT_VERSION)
    model.build_now()
    cookie, proof = review.sign_in()
    (row,) = _rows(review, cookie, proof)
    # The desktop's badge: Damaged source, then the damage in plain words.
    assert row["integrity"].startswith(f"{DAMAGED_SOURCE_BADGE} · ")
    assert row["damaged"] is True and row["outdated"] is False
    item = model.item(review.runtime.refs.row_id(row["ref"]))
    assert item is not None and review_damage_badge(item) == row["integrity"]
    detail = review.get(f"/review/api/rows/{row['ref']}", cookie, proof).json()
    assert OUTDATED_LABEL not in detail["warnings"]
    counts = _counts(review, cookie, proof)
    assert counts["issue:damaged"] == 1 and counts["issue:outdated"] == 0
