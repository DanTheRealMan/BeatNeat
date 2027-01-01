"""0.9.11: Audio leveling inside the Sound workshop: every choice, group, pause and Undo of it."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.ui import test_v0910r_leveling_workbench as leveling
from tests.ui.measuring_pages import FakeRuns, settle
from tests.ui.sound_pages import FakeSound, open_shop, workshop
from tests.unit.automation.test_v0910r_leveling_review import _Run

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.domain.sound_chain import StepKind
from beatneat.ui import measuring_page as pages
from beatneat.ui.sound_workshop import SoundLeveling, SoundWorkshop


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in (("_POLL_MS", 10), ("_RETRY_MS", 10)):
        monkeypatch.setattr(pages, name, value)


@pytest.fixture
def run(tmp_path: Path) -> Iterator[_Run]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-sound-leveling")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        yield _Run(service, seeded.media_directory)


def _inside(qtbot: Any, service: FakeRuns, **options: Any) -> tuple[SoundWorkshop, SoundLeveling]:
    service.answers["library.sound.recipes"] = lambda _asked: {"recipes": []}
    service.answers["library.sound.plan"] = FakeSound()._plan
    shop = workshop(qtbot, service)  # type: ignore[arg-type]
    paths = [row.source for row in service.run.rows][:3]  # type: ignore[attr-defined]
    open_shop(qtbot, shop, paths, selection_count=len(paths), step=StepKind.LOUDNESS)
    page = shop.page
    assert isinstance(page, SoundLeveling)
    page._confirm = options.get("confirm", page._confirm)
    settle(qtbot, page, lambda: page._counted is not None)
    return shop, page


def test_leveling_measures_pauses_writes_and_undoes_inside_the_workshop(
    qtbot: Any, run: _Run
) -> None:
    leveling._songs(run)
    service = leveling._Leveling(run)
    shop, page = _inside(qtbot, service)
    before = {row.source: hashlib.sha256(row.source.read_bytes()).digest() for row in run.rows}
    page.summary.check_button.click()
    settle(qtbot, page, lambda: bool(page.run))
    service.measured(1)
    page.run_line.pause_button.click()
    settle(qtbot, page, lambda: page.stage == "paused")
    assert not shop.head.cards[StepKind.LOUDNESS].isEnabled()
    page.run_line.continue_button.click()
    settle(qtbot, page, lambda: bool(service.called("resume")) and page.stage == "measuring")
    service.measured(service.total)
    service.finish(run.run_id)
    settle(qtbot, page, lambda: page.stage == "review")
    counts = [page.group_chips.count(chip.value) for chip in page.group_chips.chips]
    assert counts == [3, 0, 0, 0, 0] and len(page.chosen) == 3
    assert page.summary.headline_label.text() == "3 songs checked"

    page.bar.apply_button.click()
    settle(qtbot, page, lambda: len(page.changes) == 3)
    assert shop.questions, "it asks here too"  # type: ignore[attr-defined]
    page.bar.undo_button.click()
    settle(qtbot, page, lambda: not page.changes)
    after = {row.source: hashlib.sha256(row.source.read_bytes()).digest() for row in run.rows}
    assert after == before


@pytest.mark.parametrize(
    "promise",
    [
        leveling.test_another_method_or_target_lists_the_same_readings_anew,
        leveling.test_reencode_asks_for_its_own_measurement,
        leveling.test_apply_writes_the_ticked_changes_and_says_what_it_left_out,
        leveling.test_the_list_goes_back_to_what_can_be_written,
        leveling.test_only_tracks_without_tags_counts_after_measuring_too,
        leveling.test_every_track_at_the_target_is_all_clear,
        leveling.test_an_undo_that_does_not_restore_says_why,
        leveling.test_a_file_in_doubt_is_named_as_such_and_keeps_its_undo,
        leveling.test_the_pane_says_what_is_heard_and_written,
        leveling.test_an_album_gain_names_both_gains,
        leveling.test_an_earlier_measurement_opens_with_its_choices,
    ],
    ids=lambda promise: promise.__name__.removeprefix("test_"),
)
def test_leveling_keeps_its_promises_inside_the_workshop(
    qtbot: Any, run: _Run, monkeypatch: pytest.MonkeyPatch, promise: Callable[..., None]
) -> None:
    """The tests of Audio leveling itself, with the page inside the workshop."""

    monkeypatch.setattr(
        leveling, "_page", lambda qtbot, service, **options: _inside(qtbot, service, **options)[1]
    )
    promise(qtbot, run)
