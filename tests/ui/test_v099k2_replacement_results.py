"""0.9.9: what Full decode check asks before Replace from backup, and says after it.

The question names each copy, both lengths and what the decoder and the MD5 signature say. The
result says Cancelled when it was, shows a file that stopped half-way as a problem with the way to
Activity, names the file of a failed Undo, and offers no Undo for what Activity undid. The results
have the service's own form: an Undo's name no file.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.ui import test_v099k_decode_check as page_tests
from tests.ui.test_v099k_decode_check import ITEMS, _choose, _idle, _page, _Service
from tests.unit.automation import test_v099k_server_runs as runs
from tests.unit.automation.test_v0837rp_backup_md5 import needs_ffmpeg

from beatneat.automation.desktop_server import DesktopServerUnavailable
from beatneat.automation.service import AutomationService
from beatneat.ui import lossless_repair_flow
from beatneat.ui.write_confirmation import StructuredWriteDialog

asked = page_tests.asked
damaged = runs.damaged
COPY = "N:\\Mirror\\Marla Voss\\Glass Harbor\\07 Salt Road.mp3"


def _ready(**item: Any) -> dict[str, Any]:
    facts = {
        "path": "M:\\Music\\Marla Voss\\Glass Harbor\\03 Salt Road.mp3",
        "status": "ready",
        "library_decode": {"seconds": 12.2, "error_lines": 3},
        "copies": [
            {"path": "N:\\Mirror\\other.mp3", "decode": {"seconds": 9.0, "error_lines": 9}},
            {"path": COPY, "decode": {"seconds": 221.4, "error_lines": 0}},
        ],
        "plan": {"copy": COPY, "errors_before": 3, "errors_after": 0},
    }
    return {**facts, **item}


def _asked(*items: dict[str, Any]) -> Any:
    return lossless_repair_flow.confirmation(
        "backup_replacement", {"items": list(items)}, undo_here=True
    )


def test_the_question_names_the_copy_both_lengths_and_the_errors() -> None:
    spec = _asked(_ready())
    (row,) = spec.rows
    assert (row.track, row.field) == ("03 Salt Road.mp3", f"Audio from {COPY}")
    assert row.before == "Decodes to 0:12 · 3 decoder errors"
    assert row.after == "Decodes to 3:41 · no decoder errors"
    assert "decodes with fewer errors" in spec.summary
    # What proves that the copy is the same recording stands below its path.
    for proof, text in (
        ("encoding", "Same recording: the copy holds the undamaged audio of this file"),
        ("fingerprint", "Same recording: the audio fingerprints match"),
    ):
        item = _ready()
        item["plan"]["same_recording"] = proof
        proven = _asked(item)
        assert proven.rows[0].field == f"Audio from {COPY}\n{text}"
        assert text in proven.plain_text()
    # A screen reader hears the same: the file's whole path, the copy, and both sides.
    for text in (_ready()["path"], COPY, row.before, row.after):
        assert text in spec.plain_text()


def test_a_flac_whose_only_damage_is_its_md5_never_reads_as_no_errors_to_no_errors() -> None:
    copy = {**_ready()["copies"][1], "md5": "match"}
    plan = {"copy": COPY, "errors_before": 0, "errors_after": 0, "md5_before": "mismatch"}
    whole = {"seconds": 221.4, "error_lines": 0}
    item = _ready(library_md5="mismatch", library_decode=whole, copies=[copy], plan=plan)
    spec = _asked(item)
    assert (spec.rows[0].before, spec.rows[0].after) == (
        "Decodes to 3:41 · sound differs from the original",
        "Decodes to 3:41 · sound matches the original",
    )
    assert "a match to the original sound" in spec.summary and "error" not in str(spec.rows)
    # Fewer errors, but a copy that has no checksum or fails its own: the question says so.
    del copy["md5"]
    unsigned = _ready(library_md5="mismatch", copies=[copy])
    assert _asked(unsigned).rows[0].after == (
        "Decodes to 3:41 · no decoder errors · no record of the original sound"
    )
    copy["md5"] = "mismatch"
    assert str(_asked(unsigned).rows[0].after).endswith("sound differs from the original")


def test_a_file_that_holds_no_audio_decodes_to_nothing() -> None:
    silent = _ready(library_decode={"seconds": 0.0, "error_lines": 1})
    assert str(_asked(silent).rows[0].before).startswith("Decodes to 0:00 · ")


@needs_ffmpeg
def test_the_question_of_a_real_comparison_shows_the_copy(
    qtbot: Any, damaged: tuple[AutomationService, list[Path], list[bytes]]
) -> None:
    service, songs, _before = damaged
    plan = service.preview_backup_replacement(songs)
    spec = lossless_repair_flow.confirmation("backup_replacement", plan, undo_here=True)
    for row, item in zip(spec.rows, plan["items"], strict=True):
        assert row.field == (
            f"Audio from {item['plan']['copy']}\n"
            "Same recording: the copy holds the undamaged audio of this file"
        )
        assert str(row.before).endswith("sound differs from the original")
        assert str(row.after).endswith("sound matches the original")
    dialog = StructuredWriteDialog(spec, None)
    qtbot.addWidget(dialog)
    assert str(plan["items"][0]["plan"]["copy"]) in dialog.panel.spec.plain_text()


def _results(*states: str) -> dict[str, Any]:
    """An execute's document in the service's own form."""

    results: list[dict[str, Any]] = []
    for item, state in zip((ITEMS[0], ITEMS[2]), states, strict=True):
        entry: dict[str, Any] = {"path": item["path"], "state": state}
        if state == "not_started":
            entry["cancelled"] = True
        else:
            entry["repair_id"] = f"repair-{Path(item['path']).stem}"
        if state == "ORIGINAL_RECOVERED":
            entry["error"] = "The drive stopped answering."
        results.append(entry)
    return {
        "run_id": "a" * 32,
        "results": results,
        "repaired_count": states.count("REPAIRED"),
        "failed_count": states.count("FAILED"),
        "kept_in_recovery_count": states.count("ORIGINAL_RECOVERED"),
    }


def _replaced(
    qtbot: Any, asked: Any, monkeypatch: pytest.MonkeyPatch, *states: str
) -> tuple[Any, _Service, list[str]]:
    service = _Service()
    page = _page(qtbot, service)
    told: list[str] = []
    page._window.tools_wiring = SimpleNamespace(after_tool_write=told.append)
    monkeypatch.setattr(
        service, "execute_backup_replacement", lambda _paths, **_options: _results(*states)
    )
    _choose(page, 0, 2)
    asked.answers = [True, True]
    page.replace_button.click()
    _idle(qtbot, page)
    return page, service, told


def _buttons(page: Any) -> list[str]:
    return [button.text() for button in page.outcome.buttons]


def test_a_cancelled_replacement_says_so_and_counts_the_rest(
    qtbot: Any, asked: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page, _service, told = _replaced(qtbot, asked, monkeypatch, "REPAIRED", "not_started")
    assert page.status_text == (
        "Cancelled · 1 repaired, 1 not started · Undo is on this page and in Activity"
    )
    assert page.outcome.tone == "neutral" and _buttons(page) == ["View in Activity"]
    assert page.undo_button.text() == "Undo 1 replacement…" and told == ["decode_verify"]
    page.shutdown()
    # Cancelled before the first file: nothing changed, and Activity has nothing to show.
    page, _service, _told = _replaced(qtbot, asked, monkeypatch, "not_started", "not_started")
    assert page.status_text == "Replacement cancelled · nothing changed"
    assert page.outcome.tone == "neutral" and _buttons(page) == []
    assert not page.bar.done.isVisible()
    page.shutdown()


def test_a_file_that_stopped_half_way_is_a_problem_that_activity_explains(
    qtbot: Any, asked: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page, _service, _told = _replaced(
        qtbot, asked, monkeypatch, "ORIGINAL_RECOVERED", "not_started"
    )
    first, reason = page.status_text.split("\n")
    assert first.startswith("Cancelled · 0 repaired, 1 not finished (the reason is in Activity)")
    assert ", 1 not started" in first
    assert reason == "01 Low Tide.flac: The drive stopped answering."
    assert page.outcome.tone == "danger" and _buttons(page) == ["View in Activity"]
    page.shutdown()
    page, _service, _told = _replaced(qtbot, asked, monkeypatch, "REPAIRED", "ORIGINAL_RECOVERED")
    assert page.outcome.tone == "danger" and _buttons(page) == ["View in Activity"]
    page.shutdown()


@pytest.mark.parametrize("step", ["replace", "undo"])
def test_a_write_that_ends_failed_refreshes_the_other_pages(
    qtbot: Any, asked: Any, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """The run can have written files before it was interrupted."""

    lost = DesktopServerUnavailable("The background server run ended with status interrupted.")

    def fails(*_paths: Any, **_options: Any) -> dict[str, Any]:
        raise lost

    page, service, told = _replaced(qtbot, asked, monkeypatch, "REPAIRED", "REPAIRED")
    told.clear()
    if step == "undo":
        monkeypatch.setattr(service, "undo_lossless_repairs", fails)
        page.undo_button.click()
    else:
        monkeypatch.setattr(service, "execute_backup_replacement", fails)
        asked.answers = [True]
        page.replace_button.click()
    _idle(qtbot, page)
    assert told == ["decode_verify"] and page.outcome.tone == "danger"
    assert "status interrupted" in page.status_text and _buttons(page) == ["View in Activity"]
    page.shutdown()


def test_a_failed_undo_names_its_file(
    qtbot: Any, asked: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page, service, _told = _replaced(qtbot, asked, monkeypatch, "REPAIRED", "REPAIRED")

    def undo(*, repair_ids: list[str], **_options: Any) -> dict[str, Any]:
        failed = {"state": "UNDO_FAILED", "error": "The file changed since.", "journaled": True}
        back = {"repair_id": repair_ids[0], "state": "UNDONE"}
        return {"results": [back, {"repair_id": repair_ids[1], **failed}], "undone_count": 1}

    monkeypatch.setattr(service, "undo_lossless_repairs", undo)
    page.undo_button.click()
    _idle(qtbot, page)
    assert page.status_text == (
        "Put back the original of 1 file.\n03 Salt Road.mp3: The file changed since."
    )
    assert page.outcome.tone == "danger" and page.undo_button.text() == "Undo 1 replacement…"
    page.shutdown()


def test_what_activity_undid_is_not_offered_or_counted_again(
    qtbot: Any, asked: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page, service, _told = _replaced(qtbot, asked, monkeypatch, "REPAIRED", "REPAIRED")
    first, second = [receipt.repair_id for receipt in page._receipts]
    # The person goes to Activity, undoes one of the two there and comes back.
    page.hide()
    service.undone_elsewhere = {first}
    page.show()
    _idle(qtbot, page)
    assert service.journal_asked == ["a" * 32] * len(service.journal_asked)
    assert page.undo_button.text() == "Undo 1 replacement…"
    assert page.status_text == "1 original was already back."
    # The other is undone there while this page shows: the Undo here changes nothing, and says so.
    monkeypatch.setattr(
        service,
        "undo_lossless_repairs",
        lambda *, repair_ids, **_options: {
            "results": [
                {"repair_id": one, "state": "UNDONE", "already_undone": True} for one in repair_ids
            ],
            "undone_count": 0,
        },
    )
    page.undo_button.click()
    _idle(qtbot, page)
    assert asked.specs[-1].rows[0].tooltip == ITEMS[2]["path"]
    assert page.status_text == "1 original was already back."
    assert not page.bar.done.isVisible() and second not in page.status_text
    page.shutdown()


def test_an_undo_cancelled_before_the_first_file_changed_nothing(
    qtbot: Any, asked: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page, service, _told = _replaced(qtbot, asked, monkeypatch, "REPAIRED", "REPAIRED")
    monkeypatch.setattr(
        service, "undo_lossless_repairs", lambda **_options: {"results": [], "cancelled": True}
    )
    page.undo_button.click()
    _idle(qtbot, page)
    assert page.status_text == "Undo cancelled. Nothing changed."
    assert page.outcome.tone == "neutral" and page.undo_button.text() == "Undo 2 replacements…"
    page.shutdown()


def test_an_undo_counts_what_it_put_back_itself(
    qtbot: Any, asked: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page, service, _told = _replaced(qtbot, asked, monkeypatch, "REPAIRED", "REPAIRED")

    def undo(*, repair_ids: list[str], **_options: Any) -> dict[str, Any]:
        back = [{"repair_id": one, "state": "UNDONE"} for one in repair_ids]
        return {"results": [{**back[0], "already_undone": True}, back[1]], "undone_count": 1}

    monkeypatch.setattr(service, "undo_lossless_repairs", undo)
    page.undo_button.click()
    _idle(qtbot, page)
    assert page.status_text == "Put back the original of 1 file.\n1 original was already back."
    assert page.outcome.tone == "ok" and not page.bar.done.isVisible()
    page.shutdown()
