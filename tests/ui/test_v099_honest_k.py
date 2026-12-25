"""0.9.9: an honest end for Full decode check, Read cover facts, Missing albums and the tag read of
Plex playlists.

"Nothing found", "every file", "no album" and a green card stand only where every item of the
chosen scope was really checked. Each table below takes every way an item can go unchecked, times
each scope of its page: none may show the all-clear, and each one is counted in words. One case per
page shows that the all-clear still comes when it is earned.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import update
from tests.ui import test_v099k_cover_facts as facts
from tests.ui import test_v099k_decode_check as decode
from tests.ui import test_v099k_missing_albums as missing
from tests.ui.tool_pages import idle, open_page
from tests.unit.automation.test_v0837rp_decode_verify_runs import library

from beatneat.db.inventory_scope import UNREACHABLE_AT_SCAN_REASON
from beatneat.db.models import InventoryRecordModel
from beatneat.ui import plex_playlists_dialog
from beatneat.ui.cover_facts_dialog import (
    CoverFactsPage,
    coverage_text,
    every_cover_known,
    percent_covered,
)
from beatneat.ui.cover_facts_dialog import result_text as covers_result
from beatneat.ui.decode_verify_dialog import (
    DecodeVerifyPage,
    checked_all,
    result_text,
    unchecked_files,
)
from beatneat.ui.decode_verify_dialog import coverage_text as decode_coverage
from beatneat.ui.missing_albums_tool import MissingAlbumsTool
from beatneat.ui.plex_playlists_dialog import PlexPlaylistsDialog
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW

__all__ = ["library"]

FULL_SCOPES = ("missing", "not_verified_since", "all")
SCOPES = (*FULL_SCOPES, "stream_only")


# Full decode check --------------------------------------------------------------------------------


class _Decoder(decode._Service):
    """Ends a check with the result a test gives, or raises it; the list stays empty."""

    def __init__(self, result: Mapping[str, Any] | Exception, **summary: int) -> None:
        super().__init__(())
        self.result = result
        # What the list's own read counts, of the whole Library.
        self.summary = {"in_scope": 3, "current_results": 3, "verified_current": 3, **summary}

    def decode_findings(self, *, statuses: list[str], limit: int) -> dict[str, Any]:
        return {**super().decode_findings(statuses=statuses, limit=limit), "summary": self.summary}

    def audit_decodes(self, **options: Any) -> dict[str, Any]:
        self.audits.append(options)
        options["progress"](1, 3, "")
        if isinstance(self.result, Exception):
            raise self.result
        return {"mode": options["mode"], **self.result} if self.result else {}


def _ended(selected: int = 3, stored: int = 3, **more: Any) -> dict[str, Any]:
    """A finished check of three files, one of them the case of the test."""

    return {
        "status": "completed",
        "in_scope": 3,
        "selected": selected,
        "stored": stored,
        "by_status": {"verified": stored},
        **more,
    }


def _short(state: str, **more: Any) -> dict[str, Any]:
    return _ended(stored=2, by_status={"verified": 2, state: 1}, **more)


# What the check met: its result, and what the page has to say of it.
_FULL_WAYS: dict[str, tuple[Mapping[str, Any] | Exception, str]] = {
    "cancelled": (_ended(stored=1, status="stopped"), "2 more files were not checked"),
    "cancelled before the first": (_ended(stored=0, status="stopped"), "3 more files were not"),
    "failed": (OSError("The share does not answer."), "The share does not answer."),
    "no answer": ({}, "Activity"),
    "gone": (_short("unavailable", unavailable=1), "1 file could not be found"),
    "all gone": (
        _ended(stored=0, by_status={"unavailable": 3}, unavailable=3),
        "3 files could not be found",
    ),
    "changed meanwhile": (
        _short("changed_during_verification", changed=1),
        "1 file changed while it was checked",
    ),
    "not completed": (_short("not_completed", not_completed=1), "1 file could not be checked"),
    "earlier result kept": (
        _short("kept_earlier_result", kept_earlier=1),
        "1 file keeps its earlier result",
    ),
    "changed since the scan": (_short("needs_scan"), "1 file changed since the Library last"),
    "a newer result": (_short("superseded"), "1 file was not saved"),
    "not saved": (_short("not_saved"), "1 file was not saved"),
    "in part": (
        _ended(by_status={"verified": 2, "decoded_not_fully_checked": 1}, not_fully_checked=1),
        "1 file was decoded but not fully checked",
    ),
    "a reason this page does not know": (_short("asleep"), "1 more file was not checked"),
    "never reached": (_ended(stored=2), "1 more file was not checked"),
    "given up in an earlier part": (
        _ended(
            selected=1,
            stored=1,
            run_totals={"files": 2, "in_run": 3, "by_status": {"verified": 2}},
        ),
        "1 more file was not checked",
    ),
    "counted earlier, not checked again": (
        _ended(
            selected=1,
            stored=1,
            run_totals={"files": 2, "in_run": 3, "unchecked": 1, "by_status": {"verified": 2}},
        ),
        "1 file this check counted before could not be checked again",
    ),
    "the scan could not read it": (
        _ended(scan_errors=1, scan_error_note="Skipped 1 file the scan could not inspect."),
        "1 file could not be read by the last scan and was not checked",
    ),
    "the scan did not find it": (
        _ended(not_found=1),
        "1 file was not found at the last scan and was not checked",
    ),
    "nothing left, but one offline": (
        _ended(selected=0, stored=0, by_status={}, not_found=2),
        "2 files were not found at the last scan and were not checked",
    ),
    "nothing left, but one unreadable": (
        _ended(selected=0, stored=0, by_status={}, scan_errors=1),
        "1 file could not be read by the last scan",
    ),
    "every file offline": (
        _ended(selected=0, stored=0, by_status={}, in_scope=0, not_found=3),
        "3 files were not found at the last scan",
    ),
    "an empty Library": (
        _ended(selected=0, stored=0, by_status={}, in_scope=0),
        "There is no file to check.",
    ),
}
_STREAM_WAYS: dict[str, tuple[Mapping[str, Any] | Exception, str]] = {
    "cancelled": (
        _ended(stored=1, status="stopped", by_status={"checked": 1}),
        "2 more files were not checked",
    ),
    "cancelled before the first": (
        _ended(stored=0, status="stopped", by_status={}),
        "Cancelled. No glitch check was saved",
    ),
    "failed": (OSError("The share does not answer."), "The share does not answer."),
    "no answer": ({}, "Activity"),
    **{
        state: (
            _ended(stored=2, by_status={"checked": 2, state: 1}),
            "1 file could not be read as scanned",
        )
        for state in (
            "unavailable",
            "unreadable",
            "not_a_plain_file",
            "changed_since_scan",
            "changed_during_check",
        )
    },
    "all gone": (
        _ended(stored=0, by_status={"unavailable": 3}),
        "No glitch check was saved. 3 files could not be read as scanned",
    ),
    **{
        state: (
            _ended(by_status={"checked": 2, state: 1}),
            "1 file could be checked only in part",
        )
        for state in ("partial", "too_large", "too_slow", "unwalkable")
    },
    "not saved": (_ended(stored=2, by_status={"checked": 2, "not_saved": 1}), "1 MP3 was not"),
    "a reason this page does not know": (
        _ended(stored=2, by_status={"checked": 2, "asleep": 1}),
        "1 more file was not checked",
    ),
    "waits for a decode": (
        _ended(by_status={"checked": 3}, waiting_for_full_check=1),
        "1 MP3 waits for the next Full decode check",
    ),
    # Only the MP3s decoded before are looked at: the others may never have been checked.
    "no MP3 to look at": (
        _ended(selected=0, stored=0, by_status={}),
        "No MP3 to check for glitches now.",
    ),
}
_DECODE_TABLE = [
    pytest.param(scope, result, named, id=f"{scope}-{way}")
    for scope in SCOPES
    for way, (result, named) in (_STREAM_WAYS if scope == "stream_only" else _FULL_WAYS).items()
]


def _check_decodes(qtbot: Any, service: _Decoder, scope: str) -> DecodeVerifyPage:
    page = decode._page(qtbot, service)
    page.mode.set_value(scope)
    reads = len(service.asked)
    page.start_button.click()
    qtbot.waitUntil(lambda: bool(service.audits), timeout=8_000)
    decode._idle(qtbot, page)
    # The list is read again after the check ended.
    qtbot.waitUntil(lambda: len(service.asked) > reads and not page._reader.busy, timeout=8_000)
    assert service.audits[-1]["mode"] == scope
    return page


@pytest.mark.parametrize(("scope", "result", "named"), _DECODE_TABLE)
def test_a_decode_check_that_left_a_file_out_never_says_nothing_found(
    qtbot: Any, scope: str, result: Mapping[str, Any] | Exception, named: str
) -> None:
    page = _check_decodes(qtbot, _Decoder(result), scope)
    said = page.outcome.message_label.text()
    assert page.steps.current == PAGE_REVIEW
    assert page.steps.fact(PAGE_REVIEW) not in {"", "Nothing found"}, said
    assert page.outcome.tone != "ok" and PAGE_CHECK in page.steps.partial, said
    assert named in said
    assert not said.startswith(("Every file has a result", "Every MP3 is checked"))
    assert "none plays with glitches" not in said or " 0 " not in f" {said}"
    page.shutdown()


@pytest.mark.parametrize("scope", SCOPES)
def test_a_decode_check_of_every_file_is_green(qtbot: Any, scope: str) -> None:
    states = {"checked": 3} if scope == "stream_only" else {"verified": 3}
    page = _check_decodes(qtbot, _Decoder(_ended(by_status=states)), scope)
    assert page.outcome.tone == "ok" and not page.steps.partial
    assert page.steps.fact(PAGE_REVIEW) == "Nothing found"
    # The next check ends early: what the last one proved is no answer to this one.
    page._service.result = _ended(stored=1, status="stopped", by_status=dict.fromkeys(states, 1))
    page.start_button.click()
    qtbot.waitUntil(lambda: len(page._service.audits) == 2, timeout=8_000)
    decode._idle(qtbot, page)
    assert page.steps.fact(PAGE_REVIEW) == "Not finished" and page.outcome.tone == "neutral"
    page.shutdown()


@pytest.mark.parametrize("scope", SCOPES)
@pytest.mark.parametrize(
    "why",
    ["never_verified", "changed_since_verified", "not_fully_checked", "scan_errors", "not_found"],
)
def test_an_empty_list_is_of_the_whole_library(qtbot: Any, scope: str, why: str) -> None:
    """The check had a result for each of its files; another file of the Library has none (an
    earlier check read it in part, say). The list is of the Library, so it may not say "Nothing
    found"."""

    states = {"checked": 3} if scope == "stream_only" else {"verified": 3}
    page = _check_decodes(qtbot, _Decoder(_ended(by_status=states), **{why: 2}), scope)
    assert page.steps.fact(PAGE_REVIEW) == "2 not checked" and PAGE_CHECK in page.steps.partial
    page.shutdown()


def test_nothing_is_left_to_check_only_when_no_file_was_left_out() -> None:
    whole = _ended(selected=0, stored=0, by_status={}, not_found=0, scan_errors=0)
    assert checked_all(whole)
    assert result_text(whole).startswith("Every file has a result; nothing changed since.")


def test_a_list_nobody_could_read_is_not_an_empty_list(qtbot: Any) -> None:
    service = _Decoder(_ended())
    page = decode._page(qtbot, service)
    qtbot.waitUntil(lambda: page.list_note.text() != "", timeout=8_000)

    def refuse(**_options: Any) -> dict[str, Any]:
        raise OSError("The database is busy.")

    service.decode_findings = refuse  # type: ignore[method-assign]
    page.start_button.click()
    qtbot.waitUntil(lambda: "The database is busy." in page.coverage.text(), timeout=8_000)
    decode._idle(qtbot, page)
    assert page.steps.fact(PAGE_REVIEW) == "" and not page.list_note.isVisibleTo(page)
    page.shutdown()


def _mark(service: Any, status: str, paths: list[Path], reason: str | None = None) -> None:
    with service.session_factory() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.path.in_([str(path) for path in paths]))
            .values(status=status, error_message=reason)
        )
        session.commit()


@pytest.mark.parametrize("scope", SCOPES)
@pytest.mark.parametrize(
    ("status", "named", "beside"),
    [
        ("unavailable", "not found at the last scan", "2 not found at the last scan"),
        ("missing", "not found at the last scan", "2 not found at the last scan"),
        ("error", "could not be read by the last scan", "2 the scan could not read"),
    ],
)
def test_the_service_counts_the_files_the_scan_left_out(
    library: Any, scope: str, status: str, named: str, beside: str
) -> None:
    """One file verified; the scan did not find, or could not read, the two others."""

    service, _music, files, _decoder = library
    service.invoke("library.decode_verify.audit", {"paths": [str(files[0])]})
    _mark(service, status, files[1:3], UNREACHABLE_AT_SCAN_REASON)
    since = "2099-01-01T00:00:00+00:00" if scope == "not_verified_since" else None
    result = service.audit_decodes(mode=scope, since=since)
    text = result_text(result)
    assert not checked_all(result) and "Every file has a result" not in text, text
    if scope == "stream_only":
        assert text.startswith("No MP3 to check for glitches now.")
    else:
        assert "2 files " in text and named in text, text
    summary = service.decode_findings(statuses=["damaged"], limit=1)["summary"]
    assert beside in decode_coverage(summary) and summary["in_scope"] == 1
    # A named file or folder counts only its own.
    if status != "error":
        named_only = service.audit_decodes(paths=[files[0], files[1]], count_only=True)
        assert named_only["not_found"] == 1
        elsewhere = service.audit_decodes(roots=[files[0].parent / "Other"], count_only=True)
        assert elsewhere["not_found"] == 0


def test_a_file_beatneat_removed_itself_is_not_missing(library: Any) -> None:
    service, _music, files, _decoder = library
    service.invoke("library.decode_verify.audit", {})
    _mark(service, "unavailable", files[1:3], "Moved to the Recycle Bin from a review.")
    result = service.audit_decodes()
    assert result["not_found"] == 0 and checked_all(result)
    assert result_text(result).startswith("Every file has a result; nothing changed since.")


@pytest.mark.parametrize("scope", FULL_SCOPES)
def test_files_somebody_deleted_are_only_named(library: Any, scope: str) -> None:
    """After a scan has looked, nobody can check them and nobody has to."""

    service, music, files, _decoder = library
    service.invoke("library.decode_verify.audit", {})
    for path in files[1:3]:
        path.unlink()
    service.scan(roots=[music])
    since = "2099-01-01T00:00:00+00:00" if scope == "not_verified_since" else None
    result = service.audit_decodes(mode=scope, since=since)
    text = result_text(result)
    assert (result["not_found"], result["gone"], unchecked_files(result)) == (0, 2, 0)
    assert "2 files are no longer there." in text and "not checked" not in text, text
    assert checked_all(result), text
    summary = service.decode_findings(statuses=["damaged"], limit=1)["summary"]
    assert (summary["in_scope"], summary["not_found"], summary["gone"]) == (1, 0, 2)
    beside = decode_coverage(summary)
    assert "2 files are no longer there" in beside and "not found" not in beside
    # Named files that are gone are not "outside the Library" either.
    named = service.audit_decodes(paths=[files[0], files[1]])
    assert named["gone"] == 1 and checked_all(named)


# Read cover facts ---------------------------------------------------------------------------------


def test_the_cover_of_a_file_that_is_gone_is_no_open_question() -> None:
    gone, away = facts._coverage(4, 4) | {"gone": 2}, facts._coverage(4, 4) | {"not_found": 2}
    assert every_cover_known(gone) and not every_cover_known(away)
    assert percent_covered(gone) == 100
    ended = {"status": "completed", "selected": 4, "by_outcome": {"picture": 4}, "coverage": gone}
    for text in (coverage_text(gone), covers_result(ended)):
        assert "2 files are no longer there." in text and "left out" not in text, text
    assert "no longer there" not in coverage_text(away)


def _counts(total: int, covered: int, **more: int) -> dict[str, Any]:
    return {**facts._coverage(total, covered), **more}


# What the read met, and the Library's counts after it: tracks of this read, of an earlier one, and
# files the scan left out.
_COVER_WAYS: dict[str, tuple[dict[str, int], dict[str, Any], str]] = {
    "every tag unreadable": (
        {"tag_unreadable": 4},
        _counts(4, 4, tracks_unreadable=4),
        "4 tracks have a tag or a picture that can't be read",
    ),
    "a picture unreadable": (
        {"picture": 3, "picture_unreadable": 1},
        _counts(4, 4, tracks_unreadable=1),
        "1 track has a tag or a picture that can't be read",
    ),
    "unreadable since an earlier read": (
        {"picture": 1},
        _counts(4, 4, tracks_unreadable=2),
        "2 tracks have a tag or a picture that can't be read",
    ),
    "out of reach": ({"picture": 3, "unavailable": 1}, _counts(4, 3), "1 could not be read now"),
    "changed while it was read": (
        {"picture": 3, "changed_during_read": 1},
        _counts(4, 3),
        "1 could not be read now",
    ),
    "the read of it failed": (
        {"picture": 3, "failed": 1},
        _counts(4, 3),
        "1 could not be read now",
    ),
    "changed since the scan": (
        {"picture": 3, "changed_since_scan": 1},
        _counts(4, 3),
        "1 changed since the last scan",
    ),
    "the scan could not read it": (
        {"picture": 4},
        _counts(4, 4, scan_errors=1),
        "1 file was left out: the last scan could not read it",
    ),
    "the scan did not find it": (
        {"picture": 4},
        _counts(4, 4, not_found=2),
        "2 files were left out: the last scan did not find them",
    ),
}
_COVER_TABLE = [pytest.param(*case, id=way.replace(" ", "-")) for way, case in _COVER_WAYS.items()]


def _never_all_read(page: CoverFactsPage) -> None:
    texts = [
        page.outcome.message_label.text(),
        page.summary.headline_label.text(),
        page.steps.fact(PAGE_CHECK),
        page.card.headline_label.text(),
        page.card.accessibleName(),
    ]
    for claim in ("Every track", "every track", "No album has"):
        assert not any(claim in text for text in texts), texts
    assert PAGE_CHECK in page.steps.partial


@pytest.mark.parametrize(("outcomes", "coverage", "named"), _COVER_TABLE)
def test_a_cover_read_that_left_a_track_unread_never_says_every_track(
    qtbot: Any,
    monkeypatch: pytest.MonkeyPatch,
    outcomes: dict[str, int],
    coverage: dict[str, Any],
    named: str,
) -> None:
    service = facts._Service(coverage=coverage, small_albums=0, mixed_albums=0)
    page = facts._page(qtbot, monkeypatch, service=service)
    result = {"selected": sum(outcomes.values()), "by_outcome": outcomes, "coverage": coverage}
    page._run_ended({"status": "completed", "result": result})
    qtbot.waitUntil(lambda: service.asked == 1 and not page._albums_runner.busy, timeout=8_000)
    qtbot.waitUntil(lambda: page.steps.current == PAGE_REVIEW, timeout=8_000)
    assert named in page.outcome.message_label.text()
    assert page.outcome.tone == "neutral"
    _never_all_read(page)
    # The bar and the number: 100% only without a track nobody could read.
    if coverage.get("tracks_unreadable") or coverage.get("scan_errors"):
        assert percent_covered(coverage) < 100 and page.card.bar.value() < 100
        assert page.card.unreadable.number.text() != "0"
    page.shutdown()


@pytest.mark.parametrize(("outcomes", "coverage", "named"), _COVER_TABLE)
def test_the_cover_page_says_so_too_when_it_opens_later(
    qtbot: Any,
    monkeypatch: pytest.MonkeyPatch,
    outcomes: dict[str, int],
    coverage: dict[str, Any],
    named: str,
) -> None:
    """Without a read in this window: from the Library's counts alone."""

    page = facts._page(qtbot, monkeypatch)
    page._on_coverage("coverage", coverage)
    _never_all_read(page)
    if not coverage["tracks_without_facts"]:
        assert not page.start_button.isEnabled()
        assert named in page.summary.headline_label.text() and named in coverage_text(coverage)
        assert page.steps.fact(PAGE_CHECK).endswith("not checked")
    page.shutdown()


@pytest.mark.parametrize(
    "result",
    [
        {"selected": 4, "by_outcome": {"picture": 3}, "coverage": _counts(4, 4)},
        {"selected": 4, "by_outcome": {"picture": 4}},  # no counts: nobody knows
        {"selected": 0, "by_outcome": {}, "coverage": _counts(4, 4, tracks_unreadable=4)},
        {"selected": 0, "by_outcome": {}, "coverage": _counts(0, 0)},
    ],
)
def test_a_cover_read_without_proof_is_not_green(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, result: dict[str, Any]
) -> None:
    page = facts._page(qtbot, monkeypatch)
    page._run_ended({"status": "completed", "result": result})
    assert page.outcome.tone == "neutral"
    page.shutdown()


def test_a_read_of_every_cover_is_green(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    coverage = _counts(4, 4, tracks_unreadable=0, scan_errors=0, not_found=0)
    service = facts._Service(coverage=coverage, small_albums=0, mixed_albums=0)
    page = facts._page(qtbot, monkeypatch, service=service)
    outcomes = {"picture": 3, "no_picture": 1}
    result = {"selected": 4, "by_outcome": outcomes, "coverage": coverage}
    page._run_ended({"status": "completed", "result": result})
    qtbot.waitUntil(lambda: "No album has" in page.outcome.message_label.text(), timeout=8_000)
    assert page.outcome.tone == "ok" and page.steps.fact(PAGE_CHECK) == "Every track was read"
    assert not page.steps.partial
    assert page.card.headline_label.text().startswith("100%")
    page.shutdown()


# Missing albums -----------------------------------------------------------------------------------

_ALL_TYPES = ["album", "ep", "single", "live", "compilation", "other"]
# The filters of a check as its report names them, and as the page says them.
_ALBUM_SCOPES: dict[str, tuple[dict[str, Any], str]] = {
    "as in Settings": ({"types": ["album", "ep"], "official_only": True}, "Albums, EPs"),
    "every type": ({"types": _ALL_TYPES, "official_only": False}, "Other releases"),
    "years": (
        {"types": ["album"], "year_from": 1990, "year_to": 1999, "official_only": True},
        "Albums · 1990-1999 · Official only",
    ),
    "since a year": ({"types": ["album"], "year_from": 1990}, "Albums · 1990-"),
    "one year": ({"types": ["live"], "year_from": 1994, "year_to": 1994}, "Live · 1994"),
}
_OWNED = [missing._album("Glass Orchard", "album", "1994", matched_by="title")]
# How release groups went uncompared: the report, the heading, and the line above the results.
_ALBUM_WAYS: dict[str, tuple[dict[str, Any], str, str]] = {
    "more than one check reads": (
        {"albums": _OWNED, "read": 5_000, "total": 7_200, "limited": True},
        "Nothing missing for Mara Quill in the 1 release group compared · 2,200 not checked",
        "5,000 of 7,200 release groups read",
    ),
    "without a date": (
        {"albums": _OWNED, "read": 14, "total": 14, "undated": 2},
        "Nothing missing for Mara Quill in the 1 release group compared · "
        "2 without a date, so not compared with your years",
        "14 of 14 release groups read",
    ),
    "only ones without a date fit": (
        {"albums": [], "read": 14, "total": 14, "undated": 2},
        "No release group of Mara Quill fits what you chose: ",
        "14 of 14 release groups read",
    ),
    "nothing listed": (
        {"albums": [], "read": 0, "total": 0},
        "No release group of Mara Quill fits what you chose: ",
        "0 of 0 release groups read",
    ),
    "paused at 0": (
        {"albums": [], "read": 0, "total": 14, "status": "stopped", "next_offset": 0},
        "Nothing found so far",
        "Paused after 0 of 14",
    ),
    "paused at 3": (
        {"albums": _OWNED, "read": 3, "total": 14, "status": "stopped", "next_offset": 100},
        "Nothing found so far",
        "Paused after 3 of 14",
    ),
}


def _check_albums(qtbot: Any, report: dict[str, Any]) -> tuple[Any, list[tuple[Any, ...]]]:
    service = missing._Service(groups=[], **report)
    page, _specs = open_page(qtbot, service, MissingAlbumsTool())
    saved: list[tuple[Any, ...]] = []
    page.audited.connect(lambda *args: saved.append(args))
    page.set_filter_values({"artist": "Mara Quill"})
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None or page.audit_run.can_continue)
    return page, saved


@pytest.mark.parametrize("scope", _ALBUM_SCOPES)
@pytest.mark.parametrize("way", _ALBUM_WAYS)
def test_nothing_is_missing_only_of_what_was_compared(qtbot: Any, scope: str, way: str) -> None:
    report, heading, beside = _ALBUM_WAYS[way]
    filters, named = _ALBUM_SCOPES[scope]
    page, saved = _check_albums(qtbot, {**report, "filters": filters})
    shell = page._view.shell
    said = shell.summary.headline_label.text()
    assert said.startswith(heading) and beside in shell.summary.note_label.text()
    assert shell.steps.fact(PAGE_REVIEW) != "Nothing found"
    assert PAGE_CHECK in shell.steps.partial
    if report.get("status") != "stopped":
        assert named in f"{said} {shell.summary.note_label.text()}"
        assert len(saved) == 1 and not str(saved[0][2]).endswith("in the filters you chose")


@pytest.mark.parametrize("scope", _ALBUM_SCOPES)
def test_a_whole_report_names_its_filters(qtbot: Any, scope: str) -> None:
    filters, named = _ALBUM_SCOPES[scope]
    page, _saved = _check_albums(qtbot, {"albums": _OWNED, "filters": filters})
    shell = page._view.shell
    heading = shell.summary.headline_label.text()
    assert heading.startswith("Nothing missing for Mara Quill in what you chose: ")
    assert named in heading and shell.steps.fact(PAGE_REVIEW) == "Nothing found"


def test_a_filter_that_nothing_fits_is_said_so(qtbot: Any) -> None:
    report = {"albums": [], "read": 14, "total": 14, "filters": _ALBUM_SCOPES["years"][0]}
    page, _saved = _check_albums(qtbot, report)
    assert page._view.shell.summary.headline_label.text() == (
        "No release group of Mara Quill fits what you chose: Albums · 1990-1999 · Official only"
    )


# Plex playlists: the tag read ---------------------------------------------------------------------

_TAGS_READ = "Tag read complete."
_TAG_WAYS: dict[str, tuple[dict[str, Any], str]] = {
    "none of them": (
        {"read": 0, "unavailable": 40, "tried_before": 10, "total": 50},
        "The tags of 50 of 50 files could not be read.",
    ),
    "one unreadable": (
        {"read": 49, "unavailable": 1, "total": 50},
        "The tags of 1 of 50 files could not be read.",
    ),
    "one tried lately": (
        {"read": 49, "unavailable": 0, "tried_before": 1, "total": 50},
        "The tags of 1 of 50 files could not be read.",
    ),
    "the scan could not read it": (
        {"read": 50, "unavailable": 0, "total": 50, "scan_errors": 1},
        "1 file was left out: the last scan did not find it or could not read it.",
    ),
    "the scan did not find it": (
        {"read": 50, "unavailable": 0, "total": 50, "not_found": 2},
        "2 files were left out",
    ),
    "stopped": ({"read": 5, "unavailable": 0, "total": 50, "stopped": True}, "Tag read completed."),
    "no result": ({}, "Tag read completed."),
}


@pytest.fixture
def playlists(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> PlexPlaylistsDialog:
    def invoke(_operation: str, _arguments: dict[str, Any]) -> dict[str, Any]:
        return {"recipes": [], "targets": [], "changes": []}

    service: Any = SimpleNamespace(
        invoke=invoke, operation_runs=SimpleNamespace(background=False, stop=lambda: None)
    )
    monkeypatch.setattr(plex_playlists_dialog, "_selected_tracks", lambda *_args: ())
    page = PlexPlaylistsDialog(lambda: service)
    qtbot.addWidget(page)
    page.show()
    qtbot.waitUntil(lambda: page.available, timeout=30_000)
    return page


@pytest.mark.parametrize("way", _TAG_WAYS)
def test_a_tag_read_that_left_files_unread_is_not_green(
    qtbot: Any, playlists: PlexPlaylistsDialog, way: str
) -> None:
    result, named = _TAG_WAYS[way]
    playlists._show_run({"status": "completed", "run_id": "x", "result": {**result} or None})
    assert named in playlists.outcome.message_label.text()
    assert playlists.outcome.tone == "neutral"
    qtbot.waitUntil(lambda: playlists.available, timeout=10_000)


@pytest.mark.parametrize("status", ["paused", "cancelled", "failed", "interrupted"])
def test_a_tag_read_that_ended_early_never_says_complete(
    qtbot: Any, playlists: PlexPlaylistsDialog, status: str
) -> None:
    playlists._show_run({"status": status, "run_id": "x", "result": {"read": 5, "total": 50}})
    assert _TAGS_READ not in playlists.outcome.message_label.text()
    assert playlists.outcome.tone != "ok"
    qtbot.waitUntil(lambda: playlists.available, timeout=10_000)


def test_a_whole_tag_read_is_green(qtbot: Any, playlists: PlexPlaylistsDialog) -> None:
    result = {"read": 50, "unavailable": 0, "total": 50, "stopped": False}
    playlists._show_run({"status": "completed", "run_id": "x", "result": result})
    assert playlists.outcome.message_label.text().startswith(_TAGS_READ)
    assert playlists.outcome.tone == "ok"
    qtbot.waitUntil(lambda: playlists.available, timeout=10_000)
