"""0.9.10: after an Undo no list calls the song Applied any more."""

from __future__ import annotations

from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TIT2
from sqlalchemy import update
from tests.unit.application.test_v0910_hand_own_writes import _cover
from tests.unit.automation.test_v0861_repair_on_apply import (
    _apply,
    _candidate,
    _library_service,
    _seeded,
)
from tests.unit.automation.test_v0910_broken_restores import _no_record
from tests.unit.automation.test_v0910_repair_undo import _removed, _restore
from tests.unit.automation.test_v092_rename_recording import _rename
from tests.unit.db.test_media_server_receipts import _conversion

from beatneat.application.home_files import written_songs
from beatneat.application.uat_seed import _write_synthetic_mp3
from beatneat.automation.browser_review.projection import row_facts
from beatneat.automation.service import AutomationService
from beatneat.automation.tag_editor import TagEditorOperations, TagEditTrack
from beatneat.config import AppPaths, UserSettings
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import InventoryRecord, InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.reviewer_decision_repository import ReviewerDecisionRepository
from beatneat.domain.identification import ReviewQueueItem
from beatneat.domain.plugin_provider import plugin_provider
from beatneat.ui.design_system import STATE_BY_KEY, review_state_parts
from beatneat.ui.inventory_table_model import inventory_state_key
from beatneat.ui.main_window import MainWindow
from beatneat.ui.review_queue_index import build_review_queue_index


@pytest.fixture
def written(tmp_path: Path):
    seed, service = _seeded(tmp_path, "undone", path_update_mode="keep_current")
    with closing(service):
        path = seed.source_path
        before = path.read_bytes()
        preview = service.preview_review_apply(path, seed.candidate_id)
        receipt = service.execute_review_apply(
            path,
            seed.candidate_id,
            confirmation_id=preview["confirmation_id"],
            synchronize_plex=False,
        )
        assert path.read_bytes() != before
        yield service, receipt["operation_id"], path, before


def _library(setup) -> tuple[InventoryRecord, int]:
    with setup.session_factory() as session:
        inventory = InventoryRepository(session)
        (row,) = inventory.list_page(limit=10, offset=0)
        return row, inventory.pipeline_counts().summary.applied


def _review(setup) -> tuple[ReviewQueueItem, dict[str, int]]:
    with setup.session_factory() as session:
        (item,) = IdentificationReviewRepository(session).list_full_queue()
    index = build_review_queue_index([item], settings=UserSettings(), roots=())
    return item, index.counts


def _check_applied(service, path, candidate):
    row, count = _library(service)
    assert row.applied and row.path == path
    item, counts = _review(service)
    assert item.top_candidate_id == candidate and not item.apply_undone
    assert counts["applied"] == counts["all"] - counts["decide"] == count == 1
    with service.session_factory() as session:
        review = IdentificationReviewRepository(session)
        assert review.count_applied() == 1
        (page,) = review.list_queue_page(limit=10, state="applied")
        assert page.top_candidate_id == candidate
        assert review.list_current_candidates(path, limit=1)[0].id == candidate
        assert review.leading_candidates([row.id])[row.id].status == "applied"
    assert written_songs(service.session_factory, 7) == 1


@pytest.mark.parametrize("outside_edit", [False, True], ids=["undo", "outside-edit"])
def test_plugin_apply_before_any_research(tmp_path: Path, outside_edit: bool) -> None:
    path = tmp_path / "Music" / "Sample.mp3"
    path.parent.mkdir()
    _write_synthetic_mp3(path)
    before = path.read_bytes()
    with closing(_library_service(tmp_path, path_update_mode="keep_current")) as service:
        with service.session_factory.begin() as session:
            review = IdentificationReviewRepository(session)
            candidate = review.add_plugin_candidate(
                path,
                provider=plugin_provider("sample"),
                summary="Sample",
                values={"title": "New title", "artist": "New artist"},
                evidence=(),
                retrieved_at=datetime.now(UTC),
            ).candidate_id
            assert candidate is not None
            proposal = session.get_one(IdentificationCandidateModel, candidate)
            assert proposal.identification_run_id is None
            song_id = proposal.inventory_record_id
        service.approve(path, candidate)
        preview = service.preview_review_apply(path, candidate)
        receipt = service.execute_review_apply(
            path, candidate, confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
        assert path.read_bytes() != before
        assert _review(service)[1]["applied"] == 1
        # An older version could record a different time after its own writes.
        with service.session_factory() as session:
            song = session.get_one(InventoryRecordModel, song_id)
            assert song.outside_change_observed_at_ns is None
            song.modified_time_ns += 1
            session.flush()
            review = IdentificationReviewRepository(session)
            assert review.count_applied() == 1
            assert review.leading_candidates([song_id])[song_id].status == "applied"
            assert review.get_queue_item(path).top_candidate_id == candidate
            assert InventoryRepository(session).pipeline_summary().applied == 1

    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as service:
        service.scan(selected_files=[path])
        _check_applied(service, path, candidate)
        page = service.invoke("review.queue.page", {"state": "applied", "limit": 10})
        assert page["rows"][0]["state"] == "Applied · Undo available"

        if outside_edit:
            tags = ID3(path)
            tags.add(TIT2(encoding=3, text=["Outside title"]))
            tags.save(path)
            service.scan(selected_files=[path])
            with service.session_factory() as session:
                review = IdentificationReviewRepository(session)
                assert review.list_queue_page(limit=10, state="all") == []
                assert review.list_queue_page(limit=10, state="applied") == []
                assert review.list_current_candidates(path, limit=1) == []
                (decision,) = review.list_decision_history(limit=10, offset=0)
                assert decision.candidate_id == candidate
                assert review.changed_since_approval([decision]) == {decision.id}
            service.update_settings({"tag_editor_enabled": True})
            editor = TagEditorOperations(service)
            track = TagEditTrack.model_validate(
                {
                    "inventory_id": song_id,
                    "path": str(path),
                    "actions": [{"action": "set", "field": "composer", "value": "Evening"}],
                }
            )
            plan = editor.preview_tracks([track], source="editor")
            edit = editor.execute(plan["confirmation_id"], source="editor")
            assert str(ID3(path)["TIT2"]) == "Outside title"
            assert _library(service)[1] == 0
            with service.session_factory() as session:
                review = IdentificationReviewRepository(session)
                assert review.list_queue_page(limit=10, state="applied") == []
                assert review.changed_since_approval([decision]) == {decision.id}
            service.invoke(edit["undo_operation"], {"operation_id": edit["operation_id"]})
            assert _library(service)[1] == 0
        else:
            service.update_settings({"tag_editor_enabled": True, "embed_artwork": True})
            editor = TagEditorOperations(service)
            track = TagEditTrack.model_validate(
                {
                    "inventory_id": song_id,
                    "path": str(path),
                    "actions": [{"action": "set", "field": "composer", "value": "Evening"}],
                }
            )
            plan = editor.preview_tracks([track], source="editor")
            edit = editor.execute(plan["confirmation_id"], source="editor")
            _check_applied(service, path, candidate)
            renamed, operation = _rename(service, path)
            _check_applied(service, renamed, candidate)
            cover = _cover(service, renamed, candidate)
            _check_applied(service, renamed, candidate)
            service.undo_artwork(cover)
            _check_applied(service, renamed, candidate)
            service.undo_filename_rename(operation)
            _check_applied(service, path, candidate)
            service.invoke(edit["undo_operation"], {"operation_id": edit["operation_id"]})
            _check_applied(service, path, candidate)
            service.undo_review_apply(receipt["operation_id"])
            assert path.read_bytes() == before
            assert _review(service)[0].apply_undone
        with service.session_factory() as session:
            assert IdentificationReviewRepository(session).count_applied() == 0
        row, count = _library(service)
        assert not row.applied and count == written_songs(service.session_factory, 7) == 0


@pytest.mark.parametrize("outside", [False, True])
def test_scan_after_the_file_commit_before_inventory_is_saved(written, monkeypatch, outside):
    from beatneat.application.file_projection import FileProjectionService

    service, _, path, _ = written
    service.update_settings({"tag_editor_enabled": True})
    editor = TagEditorOperations(service)
    track = TagEditTrack.model_validate(
        {
            "inventory_id": _library(service)[0].id,
            "path": str(path),
            "actions": [{"action": "set", "field": "composer", "value": "Morning"}],
        }
    )
    plan = editor.preview_tracks([track], source="editor")

    class PowerCut(BaseException):
        pass

    def stop(self, event):
        raise PowerCut

    with monkeypatch.context() as patch:
        patch.setattr(FileProjectionService, "_project_atomically", stop)
        with pytest.raises(PowerCut):
            editor.execute(plan["confirmation_id"], source="editor")
    assert str(ID3(path)["TCOM"]) == "Morning"
    if outside:
        tags = ID3(path)
        tags.add(TIT2(encoding=3, text=["Another name"]))
        tags.save(path)
    service.scan(selected_files=[path])
    assert _library(service)[1] == int(not outside)
    with service.session_factory() as session:
        assert IdentificationReviewRepository(session).count_applied() == int(not outside)


@pytest.mark.parametrize("restore", [True, False], ids=["original", "other-title"])
def test_scan_moves_an_outside_change_out_of_applied(written, restore) -> None:
    service, _, path, before = written
    assert _review(service)[1]["applied"] == 1
    service.scan(selected_files=[path])
    assert written_songs(service.session_factory, 7) == 1
    if restore:
        path.write_bytes(before)
    else:
        tags = ID3(path)
        tags.add(TIT2(encoding=3, text=["A different title"]))
        tags.save(path)
    service.scan(selected_files=[path])

    row, applied = _library(service)
    assert not row.applied and applied == 0
    with service.session_factory() as session:
        review = IdentificationReviewRepository(session)
        assert review.count_applied() == 0
        items = review.list_full_queue()
        index = build_review_queue_index(items, settings=UserSettings(), roots=())
        assert index.counts["applied"] == 0
        assert index.counts["all"] - index.counts["decide"] == 0
        assert review.list_queue_page(limit=10, state="applied") == []
        assert review.list_current_candidates(path, limit=1) == []
    assert written_songs(service.session_factory, 7) == 0

    # Another verified write to this destination after the scan counts again.
    _conversion(
        service.session_factory,
        path,
        path,
        path.parent / "Recovery",
        retire_source=True,
        write_kind="audio_leveling",
    )
    assert written_songs(service.session_factory, 7) == 1


@pytest.mark.parametrize("new_run", [False, True], ids=["cleared", "newer-without-proposals"])
def test_earlier_apply_survives_a_different_research_run(written, new_run) -> None:
    service, operation, path, before = written
    candidate = _review(service)[0].top_candidate_id
    with service.session_factory.begin() as session:
        proposal = session.get_one(IdentificationCandidateModel, candidate)
        assert proposal.identification_run_id is not None
        song = session.get_one(InventoryRecordModel, proposal.inventory_record_id)
        if new_run:
            work = IdentificationWorkRepository(session)
            run = work.begin_identification_run(
                inventory_record_id=song.id,
                resolver_version="test",
                scoring_policy_version="test",
                now=datetime.now(UTC),
            )
            work.finish_identification_run(
                run.id,
                status="completed",
                final_disposition="no_match",
                summary="No proposals.",
                now=datetime.now(UTC),
            )
        else:
            song.current_identification_run_id = None
        assert song.current_identification_run_id != proposal.identification_run_id
    _check_applied(service, path, candidate)
    service.undo_review_apply(operation)
    assert path.read_bytes() == before
    assert _review(service)[0].apply_undone
    assert _library(service)[1] == 0
    assert written_songs(service.session_factory, 7) == 0


def _outside_edit(service: AutomationService, path: Path) -> bytes:
    tags = ID3(path)
    tags.add(TIT2(encoding=3, text=["Outside title"]))
    tags.save(path)
    service.scan(selected_files=[path])
    assert _library(service)[1] == 0
    return path.read_bytes()


@pytest.mark.parametrize("outside_edit", [False, True], ids=["standing", "outside-edit"])
def test_two_applies_show_the_latest_standing_change_once(written, outside_edit) -> None:
    service, _, path, _ = written
    first = _review(service)[0].top_candidate_id
    before_second = _outside_edit(service, path) if outside_edit else path.read_bytes()
    with service.session_factory.begin() as session:
        session.execute(update(InventoryRecordModel).values(current_identification_run_id=None))
        second = (
            IdentificationReviewRepository(session)
            .add_plugin_candidate(
                path,
                provider=plugin_provider("sample"),
                summary="Sample",
                values={"title": "Newer title"},
                evidence=(),
                retrieved_at=datetime.now(UTC),
            )
            .candidate_id
        )
        assert second is not None
    service.approve(path, second)
    with service.session_factory() as session:
        review = IdentificationReviewRepository(session)
        decisions = review.list_decision_history(limit=10, offset=0)
    plan = service.preview_review_apply(path, second)
    receipt = service.execute_review_apply(
        path, second, confirmation_id=plan["confirmation_id"], synchronize_plex=False
    )
    _check_applied(service, path, second)
    service.undo_review_apply(receipt["operation_id"])
    assert path.read_bytes() == before_second
    if not outside_edit:
        _check_applied(service, path, first)
        return
    with closing(AutomationService.open(service.paths)) as reopened:
        row, applied = _library(reopened)
        assert row.undone and not row.applied and applied == 0
        item, counts = _review(reopened)
        assert item.top_candidate_id == second and item.apply_undone
        assert counts["applied"] == written_songs(reopened.session_factory, 7) == 0
        page = reopened.invoke("review.queue.page", {"state": "applied", "limit": 10})
        assert page["rows"] == []
        with reopened.session_factory() as session:
            review = IdentificationReviewRepository(session)
            assert review.count_applied() == 0
            assert review.list_current_candidates(path, limit=1)[0].id == second
            assert review.list_decision_history(limit=10, offset=0) == decisions
            assert not ReviewerDecisionRepository(session).track(row.id).rejected_release_ids


def test_new_apply_after_an_outside_edit_leaves_another_song_applied(written) -> None:
    service, _, path, _ = written
    _outside_edit(service, path)
    other = path.with_name("Other.mp3")
    _write_synthetic_mp3(other)
    service.scan(selected_files=[other])
    original = _candidate(service, other, "Another song")
    _apply(service, other, original)
    _apply(service, path, _candidate(service, path, "New title"))
    with service.session_factory() as session:
        review = IdentificationReviewRepository(session)
        assert review.count_applied() == 2
        assert review.get_queue_item(other).top_candidate_id == original


@pytest.mark.parametrize("mode", ["standing", "normal", "interrupted"])
def test_removal_restore_does_not_revive_an_apply_before_an_outside_edit(written, mode) -> None:
    service, _, path, _ = written
    candidate = _review(service)[0].top_candidate_id
    before = path.read_bytes() if mode == "standing" else _outside_edit(service, path)
    removed = _removed(service, path)
    assert not path.exists()
    with pytest.MonkeyPatch.context() as patch:
        if mode == "interrupted":
            _no_record(patch)
        _restore(service, removed)
    assert path.read_bytes() == before
    if mode == "standing":
        _check_applied(service, path, candidate)
        return
    assert _library(service)[1] == 0
    with service.session_factory() as session:
        review = IdentificationReviewRepository(session)
        assert review.count_applied() == 0
        assert review.list_queue_page(limit=10, state="applied") == []
    assert written_songs(service.session_factory, 7) == 0


def test_applied_count_tracks_other_connections_and_rollback(written, monkeypatch) -> None:
    from beatneat.db import review_repository

    service, _, _, _ = written
    reads = 0
    original = review_repository.applied_record_ids

    def counted(session):
        nonlocal reads
        reads += 1
        return original(session)

    monkeypatch.setattr(review_repository, "applied_record_ids", counted)
    with service.session_factory() as session:
        review = IdentificationReviewRepository(session)
        assert review.count_applied() == review.count_applied() == 1
        assert reads == 2
        session.execute(update(InventoryRecordModel).values(status="unavailable"))
        assert review.count_applied() == 0
        session.rollback()
        assert review.count_applied() == 1
        with service.session_factory.begin() as writer:
            writer.execute(update(InventoryRecordModel).values(status="unavailable"))
        assert review.count_applied() == 0


def test_journal_explains_a_rescanned_change_beside_the_original_decision(written, qtbot) -> None:
    service, _, path, before = written
    window = MainWindow(service.session_factory)
    qtbot.addWidget(window)
    workspace = window.review_workspace
    applied = workspace.state_segment.buttons["applied"]
    assert applied.text() == "Applied 1"
    assert workspace.progress.decided_label.text() == "1 of 1 decided"
    applied.click()
    assert window.review_page.review_model.rowCount() == 1
    window.job_surface_controller.activity_strip_button.click()
    window.activity_workspace.journal_button.click()
    history = window.history_controller
    history._reload_review_history()
    model = history.review_history_model
    assert model.rowCount() == 1
    original = model.item(0, 0).text()
    proposal = model.item(0, 3).text()
    path.write_bytes(before)
    service.scan(selected_files=[path])
    window.review_queue_controller.reload_review_queue()
    assert applied.text() == "Applied 0"
    assert workspace.progress.decided_label.text() == "0 of 0 decided"
    assert window.review_page.review_model.rowCount() == 0
    history._reload_review_history()
    assert model.rowCount() == 1
    assert model.item(0, 3).text() == proposal
    assert model.item(0, 0).text() == original + " · The file has changed since then."


def test_library_and_review_say_undone_after_an_undo(written) -> None:
    setup, operation_id, path, before = written
    row, applied = _library(setup)
    assert (inventory_state_key(row), applied) == ("applied", 1)
    assert _review(setup)[1]["applied"] == 1

    setup.undo_review_apply(operation_id)
    assert path.read_bytes() == before
    assert written_songs(setup.session_factory, 7) == 0

    row, applied = _library(setup)
    assert (inventory_state_key(row), applied) == ("undone", 0)
    with setup.session_factory() as session:
        assert IdentificationReviewRepository(session).count_applied() == 0
    item, counts = _review(setup)
    # It waits for a new decision under To decide.
    assert (counts["applied"], counts["decide"], counts["all"]) == (0, 1, 1)
    facts = row_facts(
        item, path_kind="none", confidence_routing="automatic", confidence_threshold=95
    )
    assert not facts.applied and facts.decide and facts.tone != "success"


def test_undone_has_a_badge_of_its_own() -> None:
    assert STATE_BY_KEY["undone"].word == "Undone"
    assert review_state_parts("Undone")[0].key == "undone"
