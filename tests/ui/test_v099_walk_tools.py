"""0.9.9: faults a walk through every tool found.

* Research ended for good at the first track it can't research, although others were left.
* Plex playlist repeats kept asking for a test that had passed, and the test took the tick off.
* Duplicate albums named a web address of Plex in its question.

Synthetic records and a fake Plex; no provider, no network and no file."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.ui.test_v099e_playlist_repeats import Service, checked
from tests.ui.test_v099l_research import _finish, _window, factory, held  # noqa: F401
from tests.ui.tool_pages import apply, idle, run_menu_action
from tests.unit.application.test_v099l_research_outcomes import _track

from beatneat.application.identification_service import IdentificationService
from beatneat.application.research_outcomes import ResearchState, read_scope
from beatneat.automation.plex_album_duplicate_operations import UNDO_NOTE
from beatneat.automation.plex_playlist_repeats import UNVERIFIED
from beatneat.db.engine import SessionFactory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.providers.acoustid import AcoustIdLookup
from beatneat.ui.background_workers import IdentificationWorker, ScanCancellationToken
from beatneat.ui.plex_details import undo_note
from beatneat.ui.research_page import NEED

_NOW = datetime(2026, 12, 24, tzinfo=UTC)
_REASON = "The clip is too short for a fingerprint."


def _tags_only(factory: SessionFactory, path: Path, *, state: Any = "failed") -> Path:  # noqa: F811
    """A track whose audio the fingerprint program could not read."""

    _track(factory, path, fingerprint=False, fingerprint_state="running")
    with factory() as session:
        model = session.scalars(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
        ).one()
        assert IdentificationWorkRepository(session).attach_unavailable_fingerprint(
            inventory_record_id=model.id,
            duration_seconds=14.0,
            reason=_REASON,
            generated_at=_NOW,
            expected_size_bytes=1,
            expected_modified_time_ns=1,
            state=state,
        )
        session.commit()
    return path


class _NoMatch:
    """AcoustID knows nothing; ``then`` is what happens to the Library during the lookup."""

    def __init__(self, then: Callable[[], None] = lambda: None) -> None:
        self.then = then

    def lookup(self, **_facts: Any) -> AcoustIdLookup:
        self.then()
        return AcoustIdLookup(matches=(), retrieved_at=_NOW, from_cache=True)


def _research(factory: SessionFactory, acoustid: Any) -> IdentificationService:  # noqa: F811
    return IdentificationService(
        session_factory=factory, acoustid=acoustid, musicbrainz=object(), now=lambda: _NOW
    )


def _rescan(factory: SessionFactory, path: Path) -> None:  # noqa: F811
    """The file has another size and time than at its fingerprint."""

    with factory() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=path, size_bytes=2, modified_time_ns=2, status="ok"
        )
        session.commit()


# ---- which tracks can start -----------------------------------------------------------------


@pytest.mark.parametrize("state", ["failed", "too_short"])
def test_research_counts_a_track_without_readable_audio_apart(
    factory: SessionFactory,  # noqa: F811
    tmp_path: Path,
    state: str,
) -> None:
    """The count and the run have one rule: a track identification refuses is not counted."""

    ready = _track(factory, tmp_path / "ready.mp3")
    broken = _tags_only(factory, tmp_path / "broken.mp3", state=state)

    scope = read_scope(factory, (broken, ready))

    assert (scope.ready, scope.without, scope.tags_only) == ((ready,), (), (broken,))
    assert scope.total == 2 and scope.paths == (ready, broken)
    service = _research(factory, _NoMatch())
    assert service.identify(ready).disposition == "unresolved"
    with pytest.raises(ValueError, match="current fingerprint"):
        service.identify(broken)


def test_a_file_repaired_before_its_first_fingerprint_can_be_researched(
    factory: SessionFactory,  # noqa: F811
    tmp_path: Path,
) -> None:
    """The repair stores the fingerprint on the record. Research refused it for good."""

    path = _track(factory, tmp_path / "mended.flac", fingerprint=False)
    with factory() as session:
        InventoryRepository(session).project_repaired_audio_facts(
            path=path,
            duration_seconds=14.0,
            header_duration_seconds=None,
            bitrate=None,
            sample_rate=None,
            channels=None,
            fingerprint="synthetic",
            fingerprint_duration_seconds=14.0,
        )
        session.commit()
    assert read_scope(factory, (path,)).ready == (path,)
    assert _research(factory, _NoMatch()).identify(path).disposition == "unresolved"


# ---- the run --------------------------------------------------------------------------------


def test_a_track_that_cannot_be_researched_never_ends_the_run(
    qtbot: Any,
    factory: SessionFactory,  # noqa: F811
    tmp_path: Path,
) -> None:
    """Every way a track can fall out while research runs: rescanned after a change, gone from
    the Library, and an error nobody expected. The others are researched, each is named."""

    names = ("first", "changed", "gone", "odd", "last")
    first, changed, gone, odd, last = (_track(factory, tmp_path / f"{n}.mp3") for n in names)

    def meanwhile() -> None:
        _rescan(factory, changed)
        with factory() as session:
            InventoryRepository(session).mark_source_unavailable(path=gone, reason="Moved.")
            session.commit()

    class Odd(IdentificationService):
        def identify(self, path: Path, **options: Any) -> Any:
            if path == odd:
                raise RuntimeError("The disk is asleep.")
            return super().identify(path, **options)

    window = _window(qtbot, factory)
    window._identification_service_factory = lambda _settings: Odd(  # type: ignore[assignment]
        session_factory=factory,
        acoustid=_NoMatch(meanwhile),
        musicbrainz=object(),  # type: ignore[arg-type]
        now=lambda: _NOW,
    )
    window.identification_controller._open_with((first, changed, gone, odd, last))
    window.tools_wiring.show_research_page()
    page = window.research_workspace
    real = IdentificationWorker.__init__

    def one_by_one(self: Any, *args: Any, **options: Any) -> None:
        real(self, *args, **{**options, "maximum_parallel_tracks": 1})

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(IdentificationWorker, "__init__", one_by_one)
        page.research_button.click()
    qtbot.waitUntil(lambda: not page._active() and page._finished is not None, timeout=30_000)

    assert "Research stopped" not in page.outcome.message_label.text()
    assert window._resumable_identification_paths == ()
    states = {track.path: track.state for track in page.report.tracks}
    assert states == {
        first: ResearchState.UNPLACED,
        changed: ResearchState.FINGERPRINT,
        gone: ResearchState.GONE,
        odd: ResearchState.FAILED,
        last: ResearchState.UNPLACED,
    }
    reasons = {track.path: track.detail for track in page.report.tracks}
    assert "The disk is asleep." in reasons[odd]
    assert page.card.isVisibleTo(page)
    left = page._left_text()
    assert "1 track has no answer yet" in left and "1 needs a fingerprint first" in left
    # The reason stays when the page reads its list again.
    window.identification_controller.refresh_research_results()
    assert page.report.count(ResearchState.FAILED) == 1


def test_the_worker_goes_through_every_track(qtbot: Any, tmp_path: Path) -> None:
    """Three at a time, in this window's worker: the first of each three can't be researched."""

    paths = tuple(tmp_path / f"{index}.mp3" for index in range(7))

    class Processor:
        def identify(self, path: Path, *, is_cancelled: Any) -> Any:
            del is_cancelled
            raise ValueError(f"No fingerprint: {path.name}")

    worker = IdentificationWorker(
        Processor,  # type: ignore[arg-type]
        paths,
        ScanCancellationToken(),
        maximum_parallel_tracks=3,
    )
    ended: list[tuple[Any, ...]] = []
    named: dict[str, str] = {}
    done: list[str] = []
    worker.finished.connect(lambda *numbers: ended.append(numbers))
    worker.failed.connect(lambda message: ended.append((message,)))
    worker.left_out.connect(named.__setitem__)
    worker.progress.connect(lambda _index, _total, path: done.append(path))
    worker.run()
    assert ended == [(0, 0, 0, 0, 7, "completed")]
    assert done == [str(path) for path in paths]
    qtbot.waitUntil(lambda: len(named) == len(paths))
    assert named == {str(path): f"No fingerprint: {path.name}" for path in paths}


# ---- the page -------------------------------------------------------------------------------


def test_the_page_names_the_tracks_it_can_only_look_up_by_tags(
    qtbot: Any,
    factory: SessionFactory,  # noqa: F811
    tmp_path: Path,
    held: list[Any],  # noqa: F811
) -> None:
    ready = _track(factory, tmp_path / "ready.mp3")
    broken = _tags_only(factory, tmp_path / "broken.mp3")
    window = _window(qtbot, factory)
    page = window.research_workspace
    window.tools_wiring.show_research_page()
    assert page.summary.headline_label.text() == "1 track can be researched"
    assert (
        "1 could not be fingerprinted and is left out. Deep research can use its tags."
        in page.summary.note_label.text()
    )

    page.research_button.click()

    assert [worker._paths for worker in held] == [(ready,)]
    _track(factory, ready, identification_state="unresolved")
    _finish(window, ready)
    assert "1 could not be fingerprinted" in page._left_text()
    assert page.chips.value() == NEED
    listed = {track.path: track for track in page.results_model.tracks}
    assert listed[broken].state is ResearchState.TAGS_ONLY
    assert listed[broken].detail == _REASON
    # The next step for both of them is one click away.
    assert page.deep_button.text() == "Deep research on 2 tracks"
    page.deep_button.click()
    assert set(held[1]._paths) == {ready, broken}


def test_deep_research_is_the_button_when_only_such_tracks_are_left(
    qtbot: Any,
    factory: SessionFactory,  # noqa: F811
    tmp_path: Path,
    held: list[Any],  # noqa: F811
) -> None:
    broken = _tags_only(factory, tmp_path / "broken.mp3")
    window = _window(qtbot, factory)
    page = window.research_workspace
    window.tools_wiring.show_research_page()
    assert page.summary.headline_label.text() == "No track can be researched now"
    assert page.research_button.text() == "Deep research on 1 track"
    page.research_button.click()
    assert [worker._paths for worker in held] == [(broken,)]
    assert window.identification_controller._identification_mode == "deep_research"
    assert window._research_paths == (broken,)


def test_the_ticked_deep_research_takes_them_after_the_run(
    qtbot: Any,
    factory: SessionFactory,  # noqa: F811
    tmp_path: Path,
    held: list[Any],  # noqa: F811
) -> None:
    ready = _track(factory, tmp_path / "ready.mp3")
    broken = _tags_only(factory, tmp_path / "broken.mp3")
    window = _window(qtbot, factory)
    page = window.research_workspace
    window.tools_wiring.show_research_page()
    page.deep_box.setChecked(True)
    page.research_button.click()
    _track(factory, ready, identification_state="identified")
    _finish(window, ready)
    qtbot.waitUntil(lambda: len(held) == 2)
    assert held[1]._paths == (broken,)


# ---- Plex playlist repeats ------------------------------------------------------------------


class _Testable(Service):
    """A Plex server that nobody tested yet; the test passes."""

    passes = True

    def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if operation.endswith("verify.preview"):
            self.calls.append(("verify.preview", arguments))
            return {
                "scratch_title": "Scratch",
                "source_entry_count": 6,
                "tracks": (),
                "actions": ["Create the scratch playlist."],
                "confirmation_id": "token",
            }
        if operation.endswith("verify.execute"):
            self.calls.append(("verify.execute", arguments))
            if not self.passes:
                return {"status": "failed", "scratch_title": "Scratch", "scratch_deleted": True}
            self.reason = None
            return {"status": "verified"}
        return super().invoke(operation, arguments)


@pytest.mark.parametrize("changed", [False, True])
def test_one_question_tests_then_removes_only_the_reviewed_repeats(
    qtbot: Any, changed: bool
) -> None:
    class Changing(_Testable):
        def invoke(self, operation, arguments):
            result = super().invoke(operation, arguments)
            if changed and operation.endswith("verify.execute"):
                self.orders["10"][1].append("a")
            return result

    service = Changing(reason=UNVERIFIED)
    page, specs = checked(qtbot, service)
    apply(qtbot, page, ["10"])
    assert len(specs) == 1 and "test playlist" in specs[0].summary
    assert service.called("verify.execute")
    assert bool(service.called("execute")) is not changed


_WAITS = "Test Plex"


def _said(page: Any) -> str:
    shell = page._view.shell
    return (
        f"{shell.summary.note_label.text()} {shell.bar.why_label.text()} {page.apply_button.text()}"
    )


@pytest.mark.parametrize("passes", [True, False])
def test_the_test_keeps_the_tick_and_ends_the_wait(qtbot: Any, passes: bool) -> None:
    service = _Testable(reason=UNVERIFIED)
    service.passes = passes
    page, specs = checked(qtbot, service)
    assert _WAITS in _said(page)  # before anything is ticked
    page.set_checked(["10"])
    assert page.select_key("10")
    assert _WAITS in _said(page)
    assert page.apply_button.isEnabled()

    run_menu_action(qtbot, page, "verify")
    idle(qtbot, page)

    assert service.called("verify.execute")
    assert [row.key for row in page.checked_rows()] == ["10"]
    assert "without its tick" not in _said(page)
    assert (_WAITS in _said(page)) is not passes
    assert page.apply_button.isEnabled()
    from beatneat.ui.tool_steps import PAGE_REVIEW

    assert page.current_step() == PAGE_REVIEW
    if not passes:
        return
    specs.clear()
    apply(qtbot, page, ["10"])
    assert specs and "Removed 3 repeats" in page.message_label.text()
    assert _WAITS not in _said(page)
    page._view.chips["show"].buttons["none"].click()
    assert page.select_key("10")
    page.undo_button.click()
    idle(qtbot, page)
    assert "Put 3 repeats back" in page.message_label.text()
    assert _WAITS not in _said(page)
    page._view.chips["show"].buttons["repeats"].click()
    page.set_checked(["20"])  # the test counts for every playlist of the server
    assert page.apply_button.isEnabled()


# ---- Duplicate albums -----------------------------------------------------------------------


def test_the_album_question_says_in_plain_words_that_there_is_no_undo() -> None:
    said = undo_note({"undo": {"available": False, "note": UNDO_NOTE}})
    assert "no automatic Undo" in said and "Plex Web" in said
    for code in ("PUT", "/library", "{id}", "plexapi", "guid", "rating key", "journal"):
        assert code not in said
