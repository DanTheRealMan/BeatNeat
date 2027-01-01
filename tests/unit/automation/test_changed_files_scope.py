"""Synthetic concurrent writes and comparison continuity (T1166 review)."""

import pytest
from sqlalchemy import text
from tests.unit.automation.test_changed_files import engine, replace, song
from tests.unit.automation.test_changed_files import library as _fixture

from beatneat.db.repositories import RootRepository
from beatneat.domain.scope import ScanRoot

library = _fixture


@pytest.mark.parametrize("damaged", [b"music", b"other"])
def test_a_finding_stays_until_a_fresh_comparison_proves_the_original_sound(library, damaged):
    original = b"musicTAG" + bytes(125)
    path = song(library, data=original)
    check = engine(library)
    check.run(remember=True)
    replace(path, damaged + b"TAG" + b"x" * 125)
    assert check.run()["counts"] == {"different": 1}
    first = check.results()["items"][0]
    path.write_bytes(b"music")
    # The save alone must not retire the finding, even if the sound has been restored.
    assert check.preview(use_filter="everything")["use_count"] == 0
    assert check.results(outcome="needs_look")["items"] == [first]
    assert check.run(remember=True)["counts"] == {"tags": 1}
    assert check.preview(use_filter="everything")["use_count"] == 1
    assert not check.results(outcome="needs_look")["items"]
    now = check.results(outcome="tags")["items"][0]
    assert now["recorded_at"] == first["recorded_at"] and now["accept"] != first["accept"]
    with pytest.raises(ValueError):
        check.run(selected=[first["accept"]], give_up=True)
    path.write_bytes(original)
    assert check.run()["counts"] == {"same": 1}


def test_a_save_with_still_different_sound_cannot_clear_the_finding(library):
    path = song(library, data=b"musicTAG" + bytes(125))
    check = engine(library)
    check.run(remember=True)
    replace(path, b"otherTAG" + bytes(125))
    assert check.run()["counts"] == {"different": 1}
    path.write_bytes(b"other")
    assert check.run()["counts"] == {"sound_saved": 1}
    assert check.preview(use_filter="everything")["use_count"] == 0
    assert check.results(outcome="needs_look")["items"]


def test_external_move_keeps_a_finding_but_needs_a_fresh_comparison_to_give_up(library):
    from beatneat.db.inventory_scope import normalize_path

    path = song(library)
    check = engine(library)
    check.run(remember=True)
    replace(path, b"other")
    check.run()
    first = check.results(outcome="needs_look")["items"][0]
    moved = path.with_name("moved.mp3")
    path.rename(moved)
    with library.session_factory.begin() as session:
        session.execute(
            text("UPDATE inventory_records SET path=:name,normalized_path=:key"),
            dict(name=str(moved), key=normalize_path(moved)),
        )
    assert check.preview()["groups"]["needs_look"] == 1
    assert check.preview()["whole"] == 1
    item = check.results(outcome="needs_look")["items"][0]
    assert item["path"] == str(moved) and item["accept"] is None
    with pytest.raises(ValueError):
        check.run(selected=[first["accept"]], give_up=True)
    assert check.run()["counts"] == {"different": 1}
    item = check.results(outcome="needs_look")["items"][0]
    assert item["recorded_at"] == first["recorded_at"]
    assert check.run(selected=[item["accept"]], give_up=True)["counts"] == {"accepted": 1}


def test_continue_uses_original_roots_when_a_folder_was_added(library):
    song(library)
    song(library, "track.mp3", folder="Other")
    saved = []
    check = engine(library)
    check.run(remember=True, is_cancelled=lambda: True, save_checkpoint=saved.append)
    extra = library.paths.data_dir / "Another"
    extra.mkdir()
    with library.session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(extra), available=True)
    song(library, folder=extra.name)
    assert check.run(remember=True, checkpoint=saved[-1])["counts"] == {"remembered": 2}
    assert check.preview()["uncovered"] == 1


def test_beatneat_rename_and_undo_keep_proven_record(library):
    from tests.unit.application.test_filename_rename import _seed_track

    from beatneat.application.filename_rename import FilenameRenameService

    source = _seed_track(library.session_factory, library.paths.data_dir / "Music")
    check = engine(library)
    check.run(remember=True)
    rename = FilenameRenameService(library.session_factory)
    plan = rename.preview(
        (source,),
        naming_template="{title} - {artist}.mp3",
        include_disc_when_single=False,
        backup_root=library.paths.data_dir / "backups",
    ).plan
    receipt = rename.execute(plan, confirmation_id=plan.plan_id)
    assert check.preview()["whole"] == 1
    assert check.run()["counts"] == {"same": 1}
    rename.undo(receipt.operation_id)
    assert check.preview()["whole"] == 1
    assert check.run()["counts"] == {"same": 1}


def test_exact_paths_bind_checkpoints_results_and_review(library):
    a = song(library)
    b = song(library, "other.mp3")
    c = song(library, folder="Other")
    paths = [str(c), str(a)]
    check = engine(library)
    assert check.preview(paths=paths)["total"] == 2
    saved = []
    check.run(paths=paths, remember=True, is_cancelled=lambda: True, save_checkpoint=saved.append)
    with pytest.raises(ValueError):
        check.run(paths=[str(b), str(a)], remember=True, checkpoint=saved[-1])
    with pytest.raises(ValueError):
        check.run(remember=True, checkpoint=saved[-1])
    assert check.run(paths=paths, remember=True, checkpoint=saved[-1])["counts"] == {
        "remembered": 2
    }
    assert check.preview()["uncovered"] == 1
    check.run(remember=True)
    assert {item["path"] for item in check.results(paths=paths)["items"]} == set(paths)
    missing = check.preview(paths=[str(a), str(a.with_name("absent.mp3"))])
    assert missing["total"] == 1 and missing["out_of_reach_count"] == 1
    assert not missing["check_complete"]


def test_no_bad_selection_can_start_a_wider_check(library):
    a = song(library)
    for paths in ([], str(a), ["a.mp3"], [str(a), str(a)], [None]):
        for action in ("preview", "run", "results"):
            with pytest.raises(ValueError):
                library.invoke("library.changed_files." + action, {"paths": paths})
    with pytest.raises(ValueError):
        library.invoke("library.changed_files.run", {"paths": [str(a)], "folder": str(a.parent)})


def test_long_selection_is_resolved_once_and_reread_in_bounded_pages(library, monkeypatch):
    from beatneat.db import file_comparisons as db
    from beatneat.db.repositories import InventoryRepository

    folder = library.paths.data_dir / "Music"
    names = [folder / f"song{i}.mp3" for i in range(530)]
    with library.session_factory.begin() as session:
        repo = InventoryRepository(session)
        for path in names:
            repo.upsert_discovered_file(path=path, size_bytes=1, modified_time_ns=1, status="ok")
    chosen = [str(path) for i, path in enumerate(names) if i % 31]
    scope = db.Scope.read(library.session_factory, None, chosen)
    total, _, last = scope.counts(library.session_factory)
    assert total == len(chosen) > 500
    sizes = []
    original = db.Scope.named

    def named(self):
        sizes.append(len(self.paths))
        return original(self)

    monkeypatch.setattr(db.Scope, "named", named)
    batches = db.pages(library.session_factory, scope, after=0, last=last)
    assert [str(row.path) for batch in batches for row in batch] == chosen
    assert sum(size > db.PAGE for size in sizes) == 1
