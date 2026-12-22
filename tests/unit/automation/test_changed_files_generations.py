"""Comparison writes and whole-filter approvals must survive coarse or reversed clocks."""

import hashlib
import time
from unittest.mock import Mock

import pytest
from sqlalchemy import text
from tests.unit.automation.test_changed_files import engine, replace, song
from tests.unit.automation.test_changed_files import library as library

from beatneat.automation import changed_files
from beatneat.db import file_comparisons as db


@pytest.fixture
def clock(monkeypatch):
    frozen = Mock(wraps=time)
    frozen.time_ns.return_value = 1_800_000_000_000_000_000
    monkeypatch.setattr(changed_files, "time", frozen)
    return frozen


def test_an_older_comparison_is_rejected_without_losing_its_neighbor(library, clock, monkeypatch):
    first = song(library)
    song(library, "neighbor.mp3", folder="Other")
    check = engine(library)
    check.run(remember=True)
    pending = []

    def hold_page(session, rows):
        pending.extend(row.copy() for row in rows)
        raise RuntimeError("wait for the next comparison")

    with monkeypatch.context() as patch:
        patch.setattr(db, "save", hold_page)
        with pytest.raises(RuntimeError, match="wait for the next comparison"):
            check.run()

    assert len(pending) == 2
    replace(first, b"other")
    assert check.run(folder=str(first.parent))["counts"] == {"different": 1}
    with library.session_factory.begin() as session:
        assert db.save(session, pending) == {pending[0]["inventory_record_id"]}

    assert check.preview()["counts"] == {"different": 1, "same": 1}


def test_a_rejected_first_save_cannot_look_successful_at_the_same_time(library, clock, monkeypatch):
    song(library)
    check = engine(library)
    pending = []
    save = db.save

    def capture(session, rows):
        pending.extend(row.copy() for row in rows)
        return save(session, rows)

    monkeypatch.setattr(db, "save", capture)
    check.run(remember=True)
    with library.session_factory.begin() as session:
        assert save(session, pending) == {pending[0]["inventory_record_id"]}


@pytest.mark.parametrize("backwards", [False, True])
def test_a_paused_filter_never_accepts_the_next_comparison(library, clock, monkeypatch, backwards):
    monkeypatch.setattr(db, "PAGE", 2)
    paths = [song(library, f"file{i}.mp3") for i in range(4)]
    check = engine(library)
    check.run(remember=True)
    for path in paths:
        path.write_bytes(b"musicTAG" + bytes(125))
    check.run()
    approval = check.preview(use_filter="everything")["use_present"]
    saved = []
    check.run(
        accept=approval,
        save_checkpoint=saved.append,
        is_cancelled=lambda: bool(saved and saved[-1]["done"] >= 2),
    )
    assert saved[-1]["done"] == 2
    if backwards:
        clock.time_ns.return_value -= 1_000_000_000
    assert check.run()["counts"] == {"same": 2, "tags": 2}
    result = check.run(accept=approval, checkpoint=saved[-1])
    assert result["counts"] == {"accepted": 2, "selection_changed": 2}
    assert result["changed_during"] == 2
    assert check.preview(use_filter="everything")["use_count"] == 2


def test_an_identical_new_comparison_invalidates_a_single_approval(library, clock):
    path = song(library)
    check = engine(library)
    check.run(remember=True)
    path.write_bytes(b"musicTAG" + bytes(125))
    check.run()
    approval = check.results()["items"][0]["accept"]
    check.run()
    with pytest.raises(ValueError, match="comparison changed"):
        check.run(accept=approval)
    assert check.preview(use_filter="everything")["use_count"] == 1


@pytest.mark.parametrize("resume", [False, True])
def test_a_pending_clock_based_filter_requires_another_preview(library, clock, resume):
    path = song(library)
    check = engine(library)
    check.run(remember=True)
    path.write_bytes(b"musicTAG" + bytes(125))
    check.run()
    with library.session_factory.begin() as session:
        session.execute(text("UPDATE file_comparisons SET generation=0"))
        session.execute(
            text("UPDATE data_generations SET generation=0 WHERE name='comparison_saves'")
        )
    # A stored pre-upgrade approval carries a time and the digest of the reviewed rows.
    scope = db.Scope.read(library.session_factory, None)
    cutoff = clock.time_ns()
    digest = hashlib.sha256(repr((scope.roots, "everything", cutoff)).encode())
    digest.update((check.results()["items"][0]["accept"] + "\n").encode())
    old = f"filter-everything-{cutoff}-1-{digest.hexdigest()}"
    state = None
    if resume:
        key = hashlib.sha256(repr((scope.roots, False, old, None, False)).encode()).hexdigest()
        state = dict(scope=key, total=1, size=5, last=1, after=0)
    with pytest.raises(ValueError) as error:
        check.run(accept=old, checkpoint=state)
    assert str(error.value) == (
        "This approval was prepared by an earlier version of BeatNeat. "
        "Preview again to approve these songs."
    )
    preview = check.preview(use_filter="everything")
    assert preview["use_count"] == 1
    assert check.run(accept=preview["use_present"])["counts"] == {"accepted": 1}


@pytest.mark.parametrize("change", ["rename_and_undo", "deleted"])
def test_a_pending_save_cannot_restore_an_earlier_comparison(library, clock, monkeypatch, change):
    song(library)
    check = engine(library)
    check.run(remember=True)
    pending = []

    def hold_page(session, rows):
        pending.extend(row.copy() for row in rows)
        raise RuntimeError("wait for the next comparison")

    with monkeypatch.context() as patch:
        patch.setattr(db, "save", hold_page)
        with pytest.raises(RuntimeError, match="wait for the next comparison"):
            check.run()

    (row,) = pending
    number, key = row["inventory_record_id"], row["key"]
    with library.session_factory.begin() as session:
        if change == "deleted":
            session.execute(text("DELETE FROM file_comparisons"))
        else:
            db.carry_path(session, number, key, "renamed")
            db.carry_path(session, number, "renamed", key)
        assert db.save(session, pending) == {number}


@pytest.mark.parametrize("whole_filter", [False, True])
def test_a_racing_save_is_never_reported_as_an_acceptance(
    library, clock, monkeypatch, whole_filter
):
    path = song(library)
    check = engine(library)
    check.run(remember=True)
    path.write_bytes(b"musicTAG" + bytes(125))
    save = db.save
    prior = []

    def capture(session, rows):
        prior.extend(row.copy() for row in rows)
        return save(session, rows)

    monkeypatch.setattr(db, "save", capture)
    assert check.run()["counts"] == {"tags": 1}
    if whole_filter:
        approval = check.preview(use_filter="everything")["use_present"]
    else:
        approval = check.results()["items"][0]["accept"]

    def save_after_another_check(session, rows):
        # Reproduce the writer order after reading the approved file, before saving the page.
        if prior:
            version = rows[0]["previous"]
            assert not save(session, [dict(prior.pop(), previous=version)])
        return save(session, rows)

    monkeypatch.setattr(db, "save", save_after_another_check)
    checkpoints = []
    result = check.run(accept=approval, save_checkpoint=checkpoints.append)
    assert result["counts"] == {"tags": 1}
    assert result["changed_during"] == 1
    assert any(state["counts"] == {"unstable": 1} for state in checkpoints)
    assert all("accepted" not in state["counts"] for state in checkpoints)
    assert check.preview(use_filter="everything")["use_count"] == 1
