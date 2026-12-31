"""Synthetic concurrent writes and comparison continuity (T1166 review)."""

import pytest
from tests.unit.automation.test_changed_files import engine, replace, song
from tests.unit.automation.test_changed_files import library as _fixture

library = _fixture


@pytest.mark.parametrize("slow_first", [pytest.param(False, id=pytest.HIDDEN_PARAM), True])
@pytest.mark.parametrize("explicit", [False, True])
@pytest.mark.parametrize("successor", [False, True])
def test_acceptance_pages_survive_a_crash_before_the_run_flusher_catches_up(
    library, monkeypatch, explicit, successor, slow_first
):
    import time
    from types import SimpleNamespace

    from beatneat.application import comparison_reader
    from beatneat.automation import changed_files
    from beatneat.db import file_comparisons as db

    monkeypatch.setattr(db, "PAGE", 2)
    paths = [song(library, f"file{i}.mp3") for i in range(6)]
    check = engine(library)
    check.run(remember=True)
    for path in paths:
        if explicit:
            replace(path, b"other")
        else:
            path.write_bytes(b"musicTAG" + bytes(125))
    check.run()
    if explicit:
        arguments = dict(
            selected=[item["accept"] for item in check.results()["items"]], give_up=True
        )
    else:
        arguments = dict(accept=check.preview(use_filter="everything")["use_present"])
    saved = []
    checkpoints = []

    def crash_at_checkpoint(document):
        checkpoints.append(document["done"])
        if document["done"] >= 4:
            raise RuntimeError("lost the flusher")
        if document["done"] == 0:
            saved.append(document)

    first = SimpleNamespace(run_id="1" * 32) if successor else None
    # The first file may take a whole second. That flushes one row before
    # the two-row pages, so the first checkpoint at or past four is five.
    now = 0.0
    original = comparison_reader.read_file

    def first_read(path, *args):
        nonlocal now
        if slow_first:
            now = 1.1
        return original(path, *args)

    with monkeypatch.context() as patch:
        clock = SimpleNamespace(monotonic=lambda: now, time_ns=time.time_ns)
        patch.setattr(changed_files, "time", clock)
        patch.setattr(comparison_reader, "read_file", first_read)
        with pytest.raises(RuntimeError, match="lost the flusher"):
            check.run(**arguments, controls=first, save_checkpoint=crash_at_checkpoint)
    committed = 5 if slow_first else 4
    assert checkpoints == ([0, 1, 3, 5] if slow_first else [0, 2, 4])
    assert len(check.results(outcome="accepted")["items"]) == committed
    with pytest.raises(ValueError):
        check.run(**arguments, controls=SimpleNamespace(run_id="2" * 32))
    reads = []

    def read(path, *args):
        reads.append(path)
        return original(path, *args)

    monkeypatch.setattr(comparison_reader, "read_file", read)
    if successor:
        result = check.run(
            **arguments, controls=SimpleNamespace(run_id="3" * 32, resumed_from=first.run_id)
        )
    else:
        result = check.run(**arguments, checkpoint=saved[-1])
    assert result["counts"] == {"accepted": 6}
    assert result["processed"] == 6 and result["changed_during"] == 0
    assert reads == paths[committed:]


def test_another_check_while_paused_does_not_report_songs_as_removed(library, monkeypatch):
    from beatneat.db import file_comparisons as db

    monkeypatch.setattr(db, "PAGE", 2)
    paths = [song(library, f"file{i}.mp3") for i in range(5)]
    check = engine(library)
    check.run(remember=True)
    for path in paths:
        path.write_bytes(b"musicTAG" + bytes(125))
    check.run()
    agreement = check.preview(use_filter="everything")["use_present"]
    saved = []
    first = check.run(
        accept=agreement,
        save_checkpoint=saved.append,
        is_cancelled=lambda: bool(saved and saved[-1]["done"] >= 2),
    )
    assert first["processed"] == 2
    assert check.run()["counts"] == {"same": 2, "tags": 3}
    result = check.run(accept=agreement, checkpoint=saved[-1])
    assert result["counts"] == {"accepted": 2, "selection_changed": 3}
    assert result["processed"] == 5 and result["changed_during"] == 3
    assert check.preview(use_filter="everything")["use_count"] == 3


def test_filter_agreement_counts_only_saves_resumes_and_rechecks_each_file(library, monkeypatch):
    from beatneat.db import file_comparisons as db

    monkeypatch.setattr(db, "PAGE", 2)
    paths = [song(library, f"track{i}.mp3") for i in range(7)]
    check = engine(library)
    check.run(remember=True)
    for path in paths[:6]:
        path.write_bytes(b"musicTAG" + bytes(125))
    replace(paths[-1], b"other")
    check.run()
    preview = check.preview(use_filter="everything")
    assert preview["use_count"] == 6
    assert preview["confirmation"] == "Use the present files from now on"
    saved = []
    result = check.run(
        accept=preview["use_present"],
        save_checkpoint=saved.append,
        is_cancelled=lambda: bool(saved and saved[-1]["done"] >= 2),
    )
    assert result["cancelled"] and result["processed"] == 2
    replace(paths[4], b"xusicTAG" + bytes(125))
    done = check.run(accept=preview["use_present"], checkpoint=saved[-1])
    assert done["counts"]["accepted"] == 5
    assert done["processed"] == 6
    assert check.preview()["groups"]["needs_look"] >= 1
    assert check.run()["counts"] == {"same": 5, "sound_saved": 1, "different": 1}
    with pytest.raises(ValueError):
        check.run(accept=preview["use_present"])


def test_findings_need_explicit_selection_and_give_up_confirmation(library):
    from tests.unit.automation.test_changed_files import keep_manifest

    paths = [song(library, f"file{i}.mp3") for i in range(3)]
    keep_manifest(library, paths[0])
    folder = library.paths.data_dir
    from beatneat.application.manifest_check import check_folder

    first = check_folder(folder) / "check-file0.jsonl"
    second = first.with_name("check-second.jsonl")
    import hashlib

    second.write_text(
        first.read_text(encoding="utf8").replace(hashlib.sha256(b"music").hexdigest(), "c" * 64),
        encoding="utf8",
    )
    check = engine(library)
    check.run(remember=True)
    for path in paths[1:]:
        replace(path, b"other")
    check.run()
    results = check.results(outcome="needs_look")
    assert len(results["items"]) == 3
    assert (
        results["warning"] == "The earlier record is given up. BeatNeat can't tell any more "
        "whether this file was damaged before."
    )
    by_path = {row["path"]: row for row in results["items"]}
    selected = [by_path[str(p)]["accept"] for p in paths[:2]]
    assert all(selected)
    with pytest.raises(ValueError):
        check.run(accept=selected[0])
    with pytest.raises(ValueError):
        check.run(selected=selected)
    with pytest.raises(ValueError):
        check.run(selected=selected * 2, give_up=True)
    assert check.run(selected=selected, give_up=True)["counts"] == {"accepted": 2}
    assert check.run()["counts"] == {"different": 1, "same": 2}
    with pytest.raises(ValueError):
        check.run(selected=selected, give_up=True)


def test_changed_sound_cannot_be_accepted_with_all_saves(library):
    check = engine(library)
    path = song(library)
    check.run(remember=True)
    path.write_bytes(b"other audio")
    assert check.run()["counts"] == {"sound_saved": 1}
    preview = check.preview(use_filter="everything")
    assert preview["use_count"] == 0 and preview["use_present"] is None
    (row,) = check.results()["items"]
    assert row["accept"]
    with pytest.raises(ValueError, match="earlier record"):
        check.run(accept=row["accept"])
    assert check.run(selected=[row["accept"]], give_up=True)["counts"] == {"accepted": 1}
