"""0.8.65: what the app says about a saved cover once its Apply is undone.

The cover stays saved for the song and nothing writes it: an undone Apply has no next Apply. So
the row, the Undo's result and the guide say one true thing: it is used only if a new approval
chooses it. Invented names only; the fixtures are the part's own.
"""

from __future__ import annotations

import re
from pathlib import Path
from shutil import copyfile
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.automation.test_v0861_repair_on_apply import _second_track
from tests.unit.automation.test_v0865_saved_cover_confirmations import _execute
from tests.unit.automation.test_v0865_saved_cover_server_writes import (
    _ORIGINAL,
    _PNG,
    _apply_without_embedding,
    _approve_with_cover,
    _cover,
    seeded,  # noqa: F401 - the part's fixture
    service,  # noqa: F401 - the part's fixture
)

from beatneat.application.saved_covers import kept_after_undo_sentence, saved_cover_for
from beatneat.automation.service import AutomationService
from beatneat.db import undone_applies

_ONE = (
    "The cover stays saved for this song, but nothing writes it. It is used only if you choose it "
    "in a new approval."
)


def _states(service: AutomationService) -> list[str]:  # noqa: F811
    page = service.invoke("review.queue.page", {"state": "all", "limit": 10})
    # The time of the Undo is another one in each run.
    return [re.sub(r"^Undone at \d\d:\d\d", "Undone", str(row["state"])) for row in page["rows"]]


@pytest.mark.parametrize("written", [True, False])
def test_the_row_and_the_undos_result_say_the_cover_is_kept(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    written: bool,
) -> None:
    """Whether the Apply had written its cover or the cover still waited."""

    if written:
        _approve_with_cover(service, seeded)
        result = _execute(service, seeded)
        operation, target = result["operation_id"], Path(result["target_path"])
        assert _states(service) == ["Applied · Undo available"]
    else:
        _decision, target = _apply_without_embedding(service, seeded)
        with service.session_factory() as session:
            from beatneat.application.saved_cover_writes import owed_saved_covers

            (owed,) = owed_saved_covers(session)
        operation = str(owed.apply_operation_id)
        assert _states(service) == ["Applied · Cover waiting"]
    assert _cover(target) == (_PNG if written else _ORIGINAL)

    undone = service.invoke("review.undo", {"operation_id": operation})

    assert undone["saved_covers_note"] == _ONE == kept_after_undo_sentence()
    assert len(undone["saved_covers_undone"]) == (1 if written else 0)
    assert _states(service) == ["Undone · Cover kept"]
    assert _cover(seeded.source_path) == _ORIGINAL
    with service.session_factory() as session:
        assert saved_cover_for(session, seeded.source_path) is not None


def test_an_undo_without_a_saved_cover_says_nothing_about_one(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    service.approve(seeded.source_path, seeded.candidate_id)
    applied = _execute(service, seeded)

    undone = service.invoke("review.undo", {"operation_id": applied["operation_id"]})

    assert "saved_covers_note" not in undone


@pytest.mark.parametrize("one_by_one", [True, False])
def test_an_undone_row_without_a_saved_cover_offers_no_undo(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    one_by_one: bool,
) -> None:
    """Its Apply's Undo is used (a second one is refused), so the row says only "Undone".
    Read row by row, or from the journal's Undos."""

    if not one_by_one:
        monkeypatch.setattr(undone_applies, "_READ_BY_PROPOSAL", 0)
    service.approve(seeded.source_path, seeded.candidate_id)
    applied = _execute(service, seeded)
    assert _states(service) == ["Applied · Undo available"]

    service.invoke("review.undo", {"operation_id": applied["operation_id"]})

    assert _states(service) == ["Undone"]
    with pytest.raises(Exception, match="undo"):
        service.invoke("review.undo", {"operation_id": applied["operation_id"]})


def test_the_undone_rows_are_found_from_the_undos_by_their_indexes(
    service: AutomationService,  # noqa: F811
) -> None:
    """However many applied tracks a library has, none of them is read for this."""

    with service.session_factory() as session:
        plan = [
            str(row[3])
            for row in session.execute(
                text(f"EXPLAIN QUERY PLAN {undone_applies._UNDONE_CANDIDATES_SQL}")
            )
        ]
    scans = [step for step in plan if step.startswith("SCAN")]
    assert all("ix_file_event_undo_parent" in step or "undone" in step for step in scans), plan
    assert any("ix_file_event_operation_sequence (operation_id=?" in step for step in plan), plan
    assert any(step.startswith("SEARCH decision") for step in plan), plan


@pytest.mark.parametrize("with_run", [False, True])
def test_a_batch_undo_says_it_too(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    with_run: bool,
) -> None:
    _approve_with_cover(service, seeded)
    if with_run:
        second = seeded.source_path.with_name("Second Source.mp3")
        copyfile(seeded.source_path, second)
        service.scan(selected_files=[second])
        candidate = service.approve_values(
            second, title="Second Title", evidence_note="Synthetic second song"
        )["candidate_id"]
    else:
        second, candidate = _second_track(service, seeded, "Second Source.mp3", "Second Title")
    selections = [
        {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
        {"path": str(second), "candidate_id": candidate},
    ]
    preview = service.invoke("review.apply.bulk_preview", {"selections": selections})
    arguments = {"selections": selections, "confirmation_id": preview["confirmation_id"]}
    for key in ("source_removal_confirmation_id", "playlist_exception_confirmation_id"):
        if preview.get(key):
            arguments[key] = preview[key]
    applied = service.invoke("review.apply.bulk_execute", arguments)

    undone = service.invoke("review.bulk_undo", {"operation_id": applied["operation_id"]})

    assert undone["saved_covers_note"] == _ONE
    assert sorted(_states(service)) == ["Undone", "Undone · Cover kept"]


def test_several_covers_are_counted() -> None:
    assert kept_after_undo_sentence(2) == (
        "2 covers stay saved for their songs, but nothing writes them. Each is used only if you "
        "choose it in a new approval."
    )


def test_the_guide_the_changelog_and_the_help_say_the_same() -> None:
    root = Path(__file__).resolve().parents[3]
    for name in (
        "docs/user-guide/review-and-apply.md",
        "docs/changelog/0.8.60-0.8.69.md",
        "src/beatneat/ui/documentation_workspace.py",
    ):
        words = " ".join((root / name).read_text(encoding="utf-8").replace('"', " ").split())
        assert "It is used only if you choose it in a new approval." in words, name
        assert "Undone at 14:05 · Cover kept" in words or "Undone · Cover kept" in words, name
