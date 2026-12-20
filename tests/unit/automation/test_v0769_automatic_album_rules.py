"""0.7.69 roadmap 7 and 8: Verified correct as is for VA originals; no automatic compilation album.

* 7: a reviewed set had 135 Various Artists originals whose tags already named the release of their
  Review or rank-1 (hidden-tier) candidate; the reviewer kept 129 (95.6%). #825: "Waiting To
  Exhale<U+2236> Original Soundtrack Album" 1995-11-14 against "Waiting to Exhale: Original
  Soundtrack Album" 1995-11-13.
* 8: 40 Full Auto writes kept a chart/promo compilation album (Promo Only, Billboard Top Hits,
  Jukebox Hits, Now..., Top of the Pops, Dance Mix USA), and Jerry Butler's 1972 single was
  written as the album while the file kept a Billboard 1972 sleeve.

UAT seed sandboxes and fakes; no network.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from tests.unit.automation.test_v0717_review_flow import _automation, _Sessions, _settle
from tests.unit.automation.test_v075_confident_fields import _CANONICAL, _mode, _seed
from tests.unit.automation.test_v0764_reviewed_cover_kept_album import (
    _Artwork,
    _full_auto,
    _image,
    _use_artwork,
)

from beatneat.application.release_identity import candidate_release_entry, release_type
from beatneat.application.release_policy import (
    ORIGINAL_SINGLE_MARKER,
    RELEASE_RULES_POLICY_MARKER,
    VA_ORIGINAL_MARKER,
    VERIFIED_AS_IS_REASON,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.automation.service import (
    AutomationService,
    _FullAutoExpectedOutcome,
    _va_original_tags_equal_release,
)
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.domain.automatic_album_guards import (
    compilation_album_reasons,
    generic_sleeve_series,
    single_release,
)
from beatneat.domain.duplicate_copies import compilation_series
from beatneat.domain.release_match import (
    release_dates_agree,
    release_title_key,
    same_release_title,
)

_EXHALE_FILE = "Waiting To Exhale\N{RATIO} Original Soundtrack Album"
_EXHALE = "Waiting to Exhale: Original Soundtrack Album"


# --- 7: pure rules ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        (_EXHALE_FILE, _EXHALE, True),
        ("Disney\N{RIGHT SINGLE QUOTATION MARK}s On the Record", "Disney's On The Record", True),
        ("Now Vol. 3", "Now Volume 3", True),
        ("Now Vol. 3", "Now Volume 4", False),
        (
            "Batman Forever (Music From and Inspired by the Motion Picture)",
            "Batman Forever: Music From and Inspired by the Motion Picture",
            True,
        ),
        ("Waiting to Exhale", "Waiting to Exhale II", False),
        ("", "", False),
    ],
)
def test_release_titles_fold_typography(left: str, right: str, expected: bool) -> None:
    assert same_release_title(left, right) is expected
    if expected:
        assert release_title_key(left) == release_title_key(right)


@pytest.mark.parametrize(
    ("tagged", "release", "expected"),
    [
        ("1995-11-14", "1995-11-13", True),
        ("1995-12-31", "1996-01-01", True),
        ("1995-11-15", "1995-11-13", False),
        ("1995", "1995-11-13", True),
        ("1995-11", "1995-11-13", True),
        ("1995-10", "1995-11-13", False),
        ("1994", "1995-11-13", False),
        (None, "1995-11-13", False),
        ("1995-11-14", None, True),
    ],
)
def test_release_dates_agree_within_a_day_or_a_year(
    tagged: str | None, release: str | None, expected: bool
) -> None:
    assert release_dates_agree(tagged, release) is expected


def _va_record(**values: Any) -> Any:
    return SimpleNamespace(
        **{
            "title": "And I Gave My Love To You",
            "artist": "Sonja Marie",
            "album": _EXHALE_FILE,
            "album_artist": "Various Artists",
            "date": "1995-11-14",
        }
        | values
    )


def _va_candidate(**values: Any) -> Any:
    return SimpleNamespace(
        **{
            "id": "candidate",
            "title": "And I Gave My Love to You",
            "artist": "Sonja Marie",
            "album": _EXHALE,
            "album_artist": "Various Artists",
            "original_release_date": "1995-11-13",
            "release_date": "1995-11-13",
            "query_summary": VA_ORIGINAL_MARKER,
        }
        | values
    )


def test_the_825_shape_is_a_va_original_whose_tags_name_the_release() -> None:
    assert _va_original_tags_equal_release(_va_record(), _va_candidate())
    # The 0.7.17 exact settle alone would refuse the one-day date's other year...
    assert not _va_original_tags_equal_release(_va_record(date="1995-10-01"), _va_candidate())
    # ...another album, another album artist, a non-VA file, a chart series.
    assert not _va_original_tags_equal_release(_va_record(), _va_candidate(album="Exhale"))
    assert not _va_original_tags_equal_release(
        _va_record(album_artist="Whitney Houston"),
        _va_candidate(album_artist="Babyface", query_summary=""),
    )
    assert not _va_original_tags_equal_release(
        _va_record(album_artist="Sonja Marie"),
        _va_candidate(album_artist=None, query_summary=""),
    )
    assert not _va_original_tags_equal_release(
        _va_record(album="Promo Only: Urban Radio"),
        _va_candidate(album="Promo Only: Urban Radio"),
    )


def test_settle_verifies_a_va_original_with_typography_and_a_one_day_date(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 0.7.17's rule alone: the album and year agree (U+2236 is ":"), so add a one-day date that
    # crosses a year and a "Vol." spelling only the 0.7.69 rule folds.
    kept = _automation(
        monkeypatch,
        _va_candidate(album="Christmas Soundtrack Volume 2", original_release_date="1996-01-01"),
    )

    outcome = _settle(_va_record(album="Christmas Soundtrack Vol. 2", date="1995-12-31"))

    assert outcome == "verified_as_is"
    ((candidate, reason, origin),) = kept
    assert (candidate, origin) == ("candidate", "full_auto")
    assert reason.startswith(f"{VERIFIED_AS_IS_REASON}: the Various Artists original")
    assert "rank-1" in reason


def test_the_va_rule_is_off_with_its_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    from beatneat.config import UserSettings

    kept = _automation(
        monkeypatch,
        _va_candidate(album="Christmas Soundtrack Volume 2", original_release_date="1996-01-01"),
    )
    service: Any = SimpleNamespace(
        session_factory=_Sessions(),
        _settings=lambda: UserSettings(full_auto_verify_va_originals=False),
    )

    outcome = AutomationService._full_auto_settle_hold(
        service,
        Path("Soup.mp3"),
        _va_record(album="Christmas Soundtrack Vol. 2", date="1995-12-31"),
    )

    assert outcome is None and kept == []


def _va_seed(tmp_path: Path, name: str, **changes: object) -> tuple[Any, AutomationService]:
    """A seeded VA original (#825's shape) whose Review candidate names its release."""

    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert inventory is not None and candidate is not None
        inventory.title = "And I Gave My Love To You"
        inventory.artist = "Sonja Marie"
        inventory.album = _EXHALE_FILE
        inventory.album_artist = "Various Artists"
        inventory.date = "1995-11-14"
        candidate.title = "And I Gave My Love to You"
        candidate.artist = "Sonja Marie"
        candidate.album = _EXHALE
        candidate.album_artist = "Various Artists"
        candidate.release_date = "1995-11-13"
        candidate.original_release_date = "1995-11-13"
        candidate.query_summary = f"{VA_ORIGINAL_MARKER}. Human review remains required."
        for key, value in changes.items():
            target, field = key.split("__")
            setattr(inventory if target == "inventory" else candidate, field, value)
    return seeded, service


def _hold(service: AutomationService, monkeypatch: pytest.MonkeyPatch) -> None:
    def held(_source: Path) -> tuple[Any, bool]:
        raise _FullAutoExpectedOutcome(
            outcome="manual_release_review",
            requires_attention=True,
            message="Nothing confident to write.",
            classification={"reason": "nothing_confident_to_write"},
        )

    monkeypatch.setattr(service, "_full_auto_review_selection", held)


def test_full_auto_settles_the_825_shape_as_verified_correct_as_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _va_seed(tmp_path, "v0769-va-825", inventory__date="1995-11-12")
    before = seeded.source_path.read_bytes()
    _use_artwork(monkeypatch, _Artwork(()))
    try:
        _hold(service, monkeypatch)
        run = _full_auto(service, seeded, monkeypatch, None)
        review = service._review_queue_item(seeded.source_path)
    finally:
        service.close()

    item = run["item"]
    assert item["outcome"] == "verified_as_is", item
    assert item["requires_attention"] is False
    assert run["result"]["verified_as_is_count"] == 1
    assert review is None  # decided; it does not come back to Review
    assert seeded.source_path.read_bytes() == before  # nothing written


# --- 8: pure rules ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("album", "series"),
    [
        ("Promo Only\N{RATIO} Urban Radio, August 2003", "Promo Only"),
        ("Billboard Top Hits\N{RATIO} 1980", "Billboard (Top/Hot 100 and other hits series)"),
        ("Jukebox Hits Of 1961, Volume 3", "Hits of the 50s-90s / Hits of 19xx"),
        ("200 Original Jukebox Hits", "Jukebox Hits"),
        (
            "Now That\N{RIGHT SINGLE QUOTATION MARK}s What I Call Christmas! 3",
            "Now That's What I Call...",
        ),
        ("Top of the Pops: 2002, Volume 3", "Top of the Pops"),
        ("Dance Mix USA Vol. 3", "Dance Mix USA"),
        ("Don\N{RIGHT SINGLE QUOTATION MARK}t Rock the Jukebox", None),
        (_EXHALE, None),
        ("Greatest Hits", None),
    ],
)
def test_the_series_list(album: str, series: str | None) -> None:
    found = compilation_series(album)
    assert (None if found is None else found[1]) == series
    assert (generic_sleeve_series(album) is None) is (series is None)


def test_compilation_album_reasons() -> None:
    assert compilation_album_reasons(album="Promo Only", album_artist="Eve") == (
        "compilation_series",
    )
    assert compilation_album_reasons(
        album="Rock Classics",
        album_artist="Various Artists",
        release_types=("album", "compilation"),
    ) == ("various_artists_compilation",)
    # A soundtrack or compilation research proved the song's original is allowed.
    assert (
        compilation_album_reasons(
            album="Rock Classics",
            album_artist="Various Artists",
            release_types=("album", "compilation"),
            proven_original=True,
        )
        == ()
    )
    assert compilation_album_reasons(album="Rock Classics", album_artist="Various Artists") == ()
    assert single_release(album="Only the Strong Survive", release_types=("single",))
    assert single_release(album="Only the Strong Survive - Single")
    assert not single_release(album="The Ice Man Cometh", release_types=("album",))


def test_research_stores_the_candidate_releases_type(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0769-types")
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory() as session:
            entry = candidate_release_entry(session, seeded.candidate_id)
        assert entry is not None and release_type(entry) == ("album",)
    finally:
        service.close()


# --- 8: the routes ---------------------------------------------------------------------------


def _decline(service: AutomationService, seeded: Any) -> dict[str, Any] | None:
    return service._full_auto_decline_reasons().get(normalize_path(seeded.source_path))


def test_the_identity_route_never_keeps_a_promo_only_album(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(
        tmp_path,
        "v0769-promo-only",
        inventory__album="Promo Only\N{RATIO} Urban Radio, August 2003",
        inventory__album_artist="Various Artists",
        candidate__album="Uncertain Provider Release",
        candidate__release_confidence_score=0.31,
    )
    try:
        _mode(service, monkeypatch, "apply_confident_fields")
        item, _preserved = service._full_auto_review_selection(seeded.source_path)
        decline = _decline(service, seeded)
    finally:
        service.close()

    assert item is None
    assert decline is not None and decline["reason"] == "compilation_album_automatic"
    assert decline["details"]["series"] == "Promo Only"
    assert decline["details"]["kept"] is True


def test_a_proven_route_never_writes_a_chart_series_album(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Example: Tony Di Bart "The Real Thing" was written to "Dance Mix USA Vol. 3".
    seeded, service = _seed(tmp_path, "v0769-dance-mix", candidate__album="Dance Mix USA Vol. 3")
    try:
        _mode(service, monkeypatch, "apply_confident_fields")
        item, _preserved = service._full_auto_review_selection(seeded.source_path)
        decline = _decline(service, seeded)
    finally:
        service.close()

    assert item is None
    assert decline is not None and decline["reason"] == "compilation_album_automatic"
    assert decline["details"]["kept"] is False
    assert decline["details"]["series"] == "Dance Mix USA"


@pytest.mark.parametrize("proven", [False, True], ids=["unproven", "va_original"])
def test_a_various_artists_compilation_release_needs_va_original_proof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, proven: bool
) -> None:
    # 0.7.77: researched under the release rules (a VA original saved before them is held).
    summary = _CANONICAL + (
        f" {VA_ORIGINAL_MARKER}. {RELEASE_RULES_POLICY_MARKER}." if proven else ""
    )
    seeded, service = _seed(
        tmp_path,
        f"v0769-va-{proven}",
        candidate__album="Midnight Radio",
        candidate__album_artist="Various Artists",
        candidate__query_summary=summary,
    )
    try:
        _mode(service, monkeypatch, "apply_confident_fields")
        monkeypatch.setattr(
            service, "_candidate_release_types", lambda _candidate: ("album", "compilation")
        )
        item, _preserved = service._full_auto_review_selection(seeded.source_path)
        decline = _decline(service, seeded)
        with service.session_factory() as session:
            row = session.scalar(select(IdentificationCandidateModel))
        assert row is not None
        guard = service._full_auto_album_guard(
            service._current_candidate(seeded.source_path, row.id),
            written_album="Midnight Radio",
            written_album_artist="Various Artists",
            current_album="Synthetic Source Album",
        )
    finally:
        service.close()

    if proven:
        # Research proved the compilation the song's original: the guard does not hold it
        # (the VA-original rules decide the route).
        assert guard is None
        assert decline is None or decline["reason"] != "compilation_album_automatic"
    else:
        assert item is None
        assert decline is not None
        assert decline["details"]["compilation_reasons"] == ["various_artists_compilation"]
        assert guard is not None


def test_a_single_as_album_needs_research_proof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(tmp_path, "v0769-single", candidate__album="Only the Strong Survive")
    try:
        _mode(service, monkeypatch, "apply_confident_fields")
        monkeypatch.setattr(service, "_candidate_release_types", lambda _candidate: ("single",))
        item, _preserved = service._full_auto_review_selection(seeded.source_path)
        decline = _decline(service, seeded)
        with service.session_factory() as session:
            candidate = session.scalar(select(IdentificationCandidateModel))
        assert candidate is not None
        record = service._current_candidate(seeded.source_path, candidate.id)
        proven = service._full_auto_album_guard(
            _with_summary(record, f"{_CANONICAL} {ORIGINAL_SINGLE_MARKER}."),
            written_album="Only the Strong Survive",
            written_album_artist="Jerry Butler",
            current_album="Synthetic Source Album",
        )
        _mode(service, monkeypatch, "apply_confident_fields", full_auto_single_album_proof=False)
        allowed, _ = service._full_auto_review_selection(seeded.source_path)
    finally:
        service.close()

    assert item is None
    assert decline is not None and decline["reason"] == "single_as_album_unproven"
    assert proven is None
    assert allowed is not None and allowed.proposed_album == "Only the Strong Survive"


def _with_summary(record: Any, summary: str) -> Any:
    from dataclasses import replace

    return replace(record, query_summary=summary)


def test_a_reviewers_approval_of_a_series_album_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0769-manual")
    _use_artwork(monkeypatch, _Artwork(()))
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve_values(
            seeded.source_path,
            album="Now That's What I Call Music! 34",
            evidence_note="The reviewer's own decision.",
        )
        run = _full_auto(service, seeded, monkeypatch, None)
    finally:
        service.close()

    item = run["item"]
    assert item["outcome"] == "applied", item
    target = Path(item.get("target_path") or seeded.source_path)
    assert inspect_media(target).metadata.album == "Now That's What I Call Music! 34"


def _series_seed(tmp_path: Path, name: str) -> tuple[Any, AutomationService]:
    """The file sits on a chart series album; research proves its original album."""

    seeded, service = _seed(
        tmp_path,
        name,
        inventory__album="Billboard Top Hits: 1972",
        inventory__album_artist="Various Artists",
    )
    return seeded, service


def test_an_album_change_that_keeps_the_series_sleeve_is_held(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _series_seed(tmp_path, "v0769-sleeve")
    before = seeded.source_path.read_bytes()
    _use_artwork(monkeypatch, _Artwork(()))  # no cover of the new album is offered
    try:
        run = _full_auto(service, seeded, monkeypatch, None)
    finally:
        service.close()

    item = run["item"]
    assert item["outcome"] == "manual_release_review", item
    assert item["recovery_classification"]["reason"] == "compilation_sleeve_kept"
    assert item["recovery_classification"]["series"].startswith("Billboard")
    assert seeded.source_path.read_bytes() == before


def test_an_album_change_with_a_new_cover_leaves_the_series_and_its_sleeve(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _series_seed(tmp_path, "v0769-sleeve-cover")
    _use_artwork(
        monkeypatch,
        _Artwork(
            (
                _image(
                    7,
                    "https://coverartarchive.org/release/87654321-4321-4321-8321-cba987654321/7.jpg",
                ),
            )
        ),
    )
    try:
        run = _full_auto(service, seeded, monkeypatch, None)
    finally:
        service.close()

    item = run["item"]
    assert item["outcome"] == "applied", item
    assert item["artwork_embedded"] is True
    target = Path(item.get("target_path") or seeded.source_path)
    assert inspect_media(target).metadata.album == "Canonical Original Album"
