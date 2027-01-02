"""A pattern and Step through must honour the choices still in Duplicates."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from tests.unit.automation.test_v0761_duplicate_copies import _mp3, _network, _scan
from tests.unit.automation.test_v0761_duplicate_copies import library as library
from tests.unit.automation.test_v0766_duplicate_whole_albums import _track

from beatneat.ui.duplicates_controller import (
    DuplicatesController,
    DuplicatesHooks,
    _pattern_files_left,
)
from beatneat.ui.duplicates_workspace import DuplicatesCallbacks, DuplicatesWorkspace


@pytest.fixture
def page(library, qtbot, monkeypatch):
    service, music = library
    _network(monkeypatch)
    service.update_settings({"duplicate_copies_pattern_pilot_groups": 1})
    workspace = DuplicatesWorkspace(service.session_factory, DuplicatesCallbacks())
    qtbot.addWidget(workspace)
    hooks = DuplicatesHooks(
        service_factory=lambda: service,
        confirm=Mock(return_value=True),
        announce=Mock(),
        after_write=Mock(),
        open_settings=Mock(),
        play=Mock(),
        format_duration=str,
        write_refusal=lambda *_a, **_k: None,
    )
    controller = DuplicatesController(workspace, hooks)
    monkeypatch.setattr(controller.pattern_job, "start", Mock(return_value=True))
    monkeypatch.setattr(service, "execute_duplicate_copies_removal", Mock(return_value={}))
    # Run the worker and its queued callback separately, without any file writes.
    pending = []

    def run(kind, work, done, failed):
        if kind != "write":
            return False
        pending.append((work, done))
        return True

    monkeypatch.setattr(controller, "_run", run)
    yield controller, service, music, pending
    controller.shutdown()


def compare(page, *, album=False, copies=("Device Copies", "Spare")):
    controller, service, music, _ = page
    for i in range(1, 7 if album else 4):
        title = f"Track {i}"
        path = music / "Main Library" / f"{title}.mp3"
        tags = dict(title=title, artist="Band", album="Songs", frames=370 + i * 20)
        if album:
            _track(path, **tags, number=i, album_artist="Band")
        else:
            _mp3(path, **tags)
        for folder in copies if not album else ("Device Copies",):
            other = music / folder / path.name
            other.parent.mkdir(exist_ok=True)
            shutil.copyfile(path, other)
    _scan(service, music)
    result = service.audit_duplicate_copies(patterns="compare")
    controller._pattern = result["items"][0]["pattern"]
    controller._audit_done(result, replace=True, saved=True)
    assert all(item["removable"] for item in controller._items)
    return controller._items


def finish(page):
    controller, _, _, pending = page
    work, done = pending.pop(0)
    preview = work()
    done(preview)
    slot = controller._slots["write"]
    queued, slot.queued = slot.queued, None
    queued()
    return preview


def paths(item: dict[str, Any]) -> set[str]:
    return {member["path"] for member in item["members"]}


def losing(item):
    return [member["path"] for member in item["members"] if not member["kept"]]


def select(controller, item):
    workspace = controller._workspace
    for row in range(len(controller._items)):
        workspace.group_list.setCurrentIndex(workspace.group_list.model().index(row, 0))
        if workspace.selected_group_id() == item["group_id"]:
            return
    pytest.fail("Group missing from the list")


@pytest.mark.parametrize("edit", ["clear", "clear_all", "choose", "own", "saved"])
@pytest.mark.parametrize("pilot", [True, False])
def test_pattern_leaves_a_changed_group_out_before_counting_the_pilot(page, edit, pilot):
    controller, _, _, _ = page
    first, second, third = compare(page)
    select(controller, first)
    one, two = losing(first)
    if edit == "own":
        next(m for m in first["members"] if m["path"] == one)["own_copy_of"] = two
        controller.set_remove(one, True)
    elif edit in {"choose", "saved"}:
        controller.choose_keep(one)
        if edit == "saved":
            # The keeper is still saved on another page.
            controller._items = [second, third]
            controller._choices.clear()
    else:
        controller.set_remove(one, False)
        if edit == "clear_all":
            controller.set_remove(two, False)
    controller.remove_pattern(pilot)
    preview = finish(page)
    batches, token = controller.pattern_job.start.call_args.args
    assert token == preview["confirmation_id"]
    sent = {path for batch in batches for path in batch["paths"]}
    assert sent == (paths(second) if pilot else paths(second) | paths(third))
    question = controller._hooks.confirm.call_args.args[0]
    assert "1 group stays as it is because of your choices." in question.scope
    assert question.revise_label == "Show these groups" and callable(question.revise)
    assert first["members"][0]["title"] in question.scope
    assert all(path in preview["_edited"][0] for path in paths(first))
    assert sent <= {row.tooltip for row in question.rows}
    if edit != "saved":
        assert controller.item(first["group_id"]) is first


def test_only_changed_groups_stay_in_the_list(page):
    controller, _, _, _ = page
    groups = compare(page)
    for item in groups:
        select(controller, item)
        controller.set_remove(losing(item)[0], False)
    controller.remove_pattern(False)
    finish(page)
    assert (
        "3 groups stay as they are because of your choices."
        in controller._workspace.status_label.text()
    )
    controller._hooks.confirm.assert_not_called()
    controller.pattern_job.start.assert_not_called()
    assert controller._items == groups


def test_taking_choices_back_restores_the_full_pattern(page):
    controller, _, _, _ = page
    first, *_ = compare(page)
    select(controller, first)
    one, two = losing(first)
    controller.set_remove(one, False)
    controller.set_remove(one, True)
    controller.choose_keep(two)
    controller.choose_keep("")
    controller.remove_pattern(False)
    assert finish(page)["group_count"] == 3
    controller.pattern_job.start.assert_called_once()
    assert "your choices" not in controller._hooks.confirm.call_args.args[0].scope


@pytest.mark.parametrize("when", ["preview", "question"])
@pytest.mark.parametrize("take_back", [True, False])
def test_edit_voids_the_preview_even_if_the_group_was_already_out(page, when, take_back):
    controller, _, _, _ = page
    first, *_ = compare(page)
    select(controller, first)
    one, two = losing(first)
    controller.set_remove(one, False)
    if take_back:
        controller.set_remove(two, False)

    def edit():
        controller.set_remove(two, take_back)
        return True

    controller.remove_pattern(False)
    if when == "question":
        controller._hooks.confirm.side_effect = lambda _: edit()
    else:
        edit()
    finish(page)
    assert controller._hooks.confirm.call_count == int(when == "question")
    controller.pattern_job.start.assert_not_called()
    assert "changed" in controller._workspace.status_label.text()


def test_second_comparison_releases_ticks_but_still_honours_a_saved_keeper(page):
    controller, service, _, _ = page
    first, second, third = compare(page)
    select(controller, first)
    controller.set_remove(losing(first)[0], False)
    select(controller, second)
    controller.choose_keep(losing(second)[0])
    result = service.audit_duplicate_copies(patterns="compare")
    controller._audit_done(result, replace=True)
    controller.remove_pattern(False)
    finish(page)
    batches, _ = controller.pattern_job.start.call_args.args
    assert {p for b in batches for p in b["paths"]} == paths(first) | paths(third)


def test_an_album_cannot_take_a_changed_copy_through_a_different_group(page):
    controller, service, _, _ = page
    groups = compare(page, album=True)
    assert len(groups) == 6 and groups[0]["album_cluster_id"]
    select(controller, groups[-1])
    controller.set_remove(losing(groups[-1])[0], False)
    plan = controller._plan_for(groups[0]["group_id"])
    if plan:
        preview = service.preview_duplicate_copies_removal(
            paths=list(map(Path, plan.paths)), group_ids=plan.group_ids
        )
        assert not any(g["album_extended"] for g in preview["groups"])
    controller.remove_pattern(True)
    finish(page)
    controller._hooks.confirm.assert_not_called()
    controller.pattern_job.start.assert_not_called()
    assert "6 groups" in controller._workspace.status_label.text()


@pytest.mark.parametrize("when", ["collected", "question"])
def test_step_through_checks_the_current_ticks_again(page, when):
    controller, service, _, pending = page
    compare(page)
    controller.start_step()
    first = controller.item(controller._workspace.selected_group_id())
    one, two = losing(first)
    controller.set_remove(one, False)
    controller.step_action("keep")
    select(controller, first)

    def change():
        controller.set_remove(two, False)
        return True

    if when == "collected":
        change()
    else:
        controller._hooks.confirm.side_effect = lambda _: change()
    controller.step_action("apply")
    if pending:
        finish(page)
    assert controller._hooks.confirm.call_count == int(when == "question")
    assert not pending
    service.execute_duplicate_copies_removal.assert_not_called()


def test_step_through_only_sends_the_copies_named_in_the_question(page):
    controller, service, _, pending = page
    compare(page)
    controller.start_step()
    first = controller.item(controller._workspace.selected_group_id())
    one, _ = losing(first)
    controller.set_remove(one, False)
    controller.step_action("keep")
    controller.step_action("apply")
    finish(page)
    work, _ = pending.pop()
    work()
    question = controller._hooks.confirm.call_args.args[0]
    sent = {str(p) for p in service.execute_duplicate_copies_removal.call_args.kwargs["paths"]}
    kept = {str(p) for p in service.execute_duplicate_copies_removal.call_args.kwargs["kept_paths"]}
    assert kept == {one}
    assert sent - kept == paths(first) - {one}
    assert sent <= {row.tooltip for row in question.rows}


def test_edit_then_undo_during_the_question_still_requires_a_fresh_preview(page):
    controller, _, _, _ = page
    first, *_ = compare(page)
    select(controller, first)
    path = losing(first)[0]

    def change(_question):
        controller.set_remove(path, False)
        controller.set_remove(path, True)
        return True

    controller._hooks.confirm.side_effect = change
    controller.remove_pattern(False)
    finish(page)
    controller.pattern_job.start.assert_not_called()
    assert "changed" in controller._workspace.status_label.text()


@pytest.mark.parametrize("gone", [True, False])
def test_a_file_that_changed_since_the_comparison_does_not_stop_the_others(page, gone):
    controller, _, _, _ = page
    changed, *others = compare(page, copies=("Device Copies",))
    victim = Path(losing(changed)[0])
    if gone:
        victim.unlink()
    else:
        victim.write_bytes(victim.read_bytes() + b"later")
    controller.remove_pattern(False)
    preview = finish(page)
    assert changed["group_id"] not in {
        group["group_id"] for part in preview["pattern_details"] for group in part["groups"]
    }
    spec = controller._hooks.confirm.call_args.args[0]
    assert any("2 files changed since the comparison" in line for line in spec.problems)
    controller.pattern_job.start.assert_called_once()
    removed = {
        path
        for part in preview["pattern_details"]
        for group in part["groups"]
        for path in group["remove_paths"]
    }
    assert removed == {path for item in others for path in losing(item)}


def test_step_through_goes_on_when_one_file_changed_since_the_comparison(page):
    controller, _, _, _ = page
    compare(page, copies=("Device Copies",))
    controller.start_step()
    first = controller.item(controller._workspace.selected_group_id())
    controller.step_action("keep")
    controller.step_action("keep")
    victim = Path(losing(first)[0])
    victim.write_bytes(victim.read_bytes() + b"later")
    controller.step_action("apply")
    finish(page)
    controller._hooks.confirm.assert_called_once()


def test_a_refused_or_held_group_is_not_counted_as_changed():
    part = {
        "groups": [{"kept_paths": ["a"], "remove_paths": ["b"]}],
        "refused": [{"refused": [{"code": "unavailable"}], "paths": ["c", "d"]}],
    }
    batch = {"paths": ["a", "b", "c", "d", "e", "f"], "held_paths": ["f"]}
    assert _pattern_files_left({"batches": [batch], "pattern_details": [part]}) == 1
    # A file in the question that no batch names, or a question without files: no removal.
    batch["paths"] = ["a", "c", "d"]
    assert _pattern_files_left({"batches": [batch], "pattern_details": [part]}) is None
    assert _pattern_files_left({"batches": [batch], "pattern_details": [{}]}) is None
    assert _pattern_files_left({"batches": [], "pattern_details": []}) is None


def test_a_file_that_nobody_named_cannot_be_removed(page, monkeypatch):
    controller, service, music, _ = page
    compare(page)
    original = service.preview_duplicate_copies_batches

    def extra(**kwargs):
        result = original(**kwargs)
        group = result["pattern_details"][0]["groups"][0]
        group["remove_paths"] = [*group["remove_paths"][1:], str(music / "Unnamed.mp3")]
        return result

    monkeypatch.setattr(service, "preview_duplicate_copies_batches", extra)
    controller.remove_pattern(False)
    finish(page)
    controller._hooks.confirm.assert_not_called()
    controller.pattern_job.start.assert_not_called()


def test_continue_does_not_restart_a_batch_after_a_new_choice(page, monkeypatch):
    controller, _, _, _ = page
    first, second, _ = compare(page)
    select(controller, first)
    controller.set_remove(losing(first)[0], False)
    controller.remove_pattern(False)
    finish(page)
    job = controller.pattern_job
    job.start.assert_called_once()
    job.run = {
        "run_id": "paused",
        "status": "paused",
        "controls": {"resume": True},
        "arguments": {"batches": job.start.call_args.args[0]},
    }
    submit = Mock(return_value=True)
    monkeypatch.setattr(job, "_task", submit)
    select(controller, second)
    controller.set_remove(losing(second)[0], False)
    assert not job.resume()
    submit.assert_not_called()
    controller.set_remove(losing(second)[0], True)
    assert job.resume()
    submit.assert_called_once()
