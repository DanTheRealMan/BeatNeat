"""A name refused by the move core is unsafe for either whole-library Rename choice."""

import os
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.naming_fixtures import named_library
from tests.unit.automation.test_whole_rename import EXECUTE, ITEMS, _preview

from beatneat.application import move_without_copy as core
from beatneat.application import whole_rename
from beatneat.application.filename_rename import FilenameRenamePreview, _with_own_id

PATTERN = "{album_artist}/{album}/{title}.mp3"


def test_reserved_files_and_rewritten_folders_are_held_before_any_capture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with named_library(
        tmp_path,
        naming_template=PATTERN,
        move_folder_rest=False,
        playlist_files_follow_changes=False,
    ) as library:
        # Simulate the renderer handing back unsafe names. No such file or folder is opened.
        names = ["Up/../Song.mp3", "Bad\x01/Song.mp3"]
        if os.name == "nt":
            names += [
                "One/NUL.mp3",
                "Two/COM1.mp3",
                "CON/Song.mp3",
                "End./Song.mp3",
                "End /Song.mp3",
            ]
        targets = {
            library.song(f"In/{index}.mp3", title="Song", album=f"Album {index}"): library.root
            / name
            for index, name in enumerate(names)
        }
        expected = {
            problem.target: problem.message
            for problem in core.target_name_problems(
                tuple(targets.values()), library_root=library.root
            )
        }
        assert set(expected) == set(targets.values())
        original = whole_rename._PreviewPlanner.preview

        def unsafe(*args: Any, **kwargs: Any) -> FilenameRenamePreview:
            preview = original(*args, **kwargs)
            (member,) = preview.plan.members
            changed = replace(member, target_path=targets[member.source.path])
            return replace(preview, plan=_with_own_id(replace(preview.plan, members=(changed,))))

        monkeypatch.setattr(whole_rename._PreviewPlanner, "preview", unsafe)
        monkeypatch.setattr(core, "capture_member_quick", lambda *a, **kw: pytest.fail("captured"))
        service = library.service
        preview = _preview(service)
        assert preview["albums"]["held"] == preview["songs"]["held"] == len(targets)
        assert preview["confirmation_id"] is preview["copy_confirmation_id"] is None
        query = {"preview_id": preview["preview_id"], "kind": "held"}
        rows = service.invoke(ITEMS, query)["items"]
        assert {Path(row["target"]): row["reason"] for row in rows} == expected


def test_refused_companion_holds_the_album_before_the_copy_route(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with named_library(tmp_path, naming_template=PATTERN, move_folder_rest=False) as library:
        first, second = library.album("Incoming", 2)
        first.with_suffix(".lrc").write_bytes(b"[00:01]Hello")
        library.approve(first, date="1971")
        reason = "The new lyrics name cannot be opened on Windows."

        def problems(targets: Sequence[Path], *, library_root: Path) -> tuple[core.Ineligible, ...]:
            assert library_root == library.root
            target = next(path for path in targets if path.suffix == ".lrc")
            return (core.Ineligible(target, target, "unsafe_name", reason),)

        # The album needs copies anyway, even on a volume that supports simple moves.
        monkeypatch.setattr(core, "MAX_MEMBERS", 2)
        monkeypatch.setattr(core, "target_name_problems", problems)
        service = library.service
        preview = _preview(service)
        assert preview["albums"]["held"] == 1 and preview["songs"]["held"] == 2
        assert preview["albums"]["move"] == preview["songs"]["move"] == 0
        assert preview["read_bytes"] == preview["approvals_reopened"] == 0
        assert preview["copy_albums"] == 0
        assert preview["recovery"]["files"] == preview["copy_recovery"]["files"] == 0
        assert preview["confirmation_id"] is preview["copy_confirmation_id"] is None
        rows = service.invoke(ITEMS, {"preview_id": preview["preview_id"], "kind": "held"})
        assert rows["total"] == 2
        assert {Path(row["source"]) for row in rows["items"]} == {first, second}
        assert all(row["reason"] == reason and not row["copy_reason"] for row in rows["items"])


def test_copy_recheck_honours_a_new_name_refusal_before_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        (song,) = library.album("Incoming", 1)
        service = library.service
        before = song.read_bytes()
        preview = _preview(service)
        reason = "This destination folder has conflicting spellings."

        def refuse(targets: Sequence[Path], *, library_root: Path) -> tuple[core.Ineligible, ...]:
            return (core.Ineligible(targets[0], targets[0], "two_folder_spellings", reason),)

        monkeypatch.setattr(core, "target_name_problems", refuse)
        monkeypatch.setattr(service, "_rename_album", lambda *a, **kw: pytest.fail("wrote"))
        run = service.invoke(
            EXECUTE, {"confirmation_id": preview["copy_confirmation_id"], "keep_copies": True}
        )
        assert run["result"]["failed_albums"] == 1
        assert song.read_bytes() == before
        (row,) = service.invoke(ITEMS, {"preview_id": preview["preview_id"]})["items"]
        assert row["route"] == "held" and reason in row["reason"]


@pytest.mark.skipif(os.name != "nt", reason="Windows folder spelling rules")
@pytest.mark.parametrize("copies", [False, True])
def test_new_folder_spelling_holds_every_contributor_and_their_dependents(
    tmp_path: Path, copies: bool
) -> None:
    with named_library(tmp_path, naming_template=PATTERN, move_folder_rest=False) as library:
        waiting = library.song("Incoming/wait.mp3", title="Wait", album_artist="Old", album="Pier")
        first = library.song("Old/Pier/one.mp3", title="One", album="Sea")
        second = library.song(
            "Second/two.mp3", title="Two", album="Land", album_artist="The alders"
        )
        third = library.song("Third/three.mp3", title="Three", album="Mist")
        other = library.song("Other/four.mp3", title="Four", album_artist="The Oaks", album="Sea")
        before = {path: path.read_bytes() for path in (waiting, first, second, third)}
        service = library.service
        preview = _preview(service)
        assert preview["albums"]["held"] == preview["songs"]["held"] == 4
        assert preview["albums"]["move"] == preview["songs"]["move"] == 1
        assert preview["read_bytes"] == other.stat().st_size
        assert preview["copy_recovery"]["files"] == 1
        query = {"preview_id": preview["preview_id"], "kind": "held"}
        held = {Path(row["source"]): row for row in service.invoke(ITEMS, query)["items"]}
        assert set(held) == set(before)
        reasons = {held[path]["reason"] for path in (first, second, third)}
        assert len(reasons) == 1
        reason = reasons.pop()
        assert "The Alders" in reason and "The alders" in reason
        assert "cannot leave" in held[waiting]["reason"]
        choice = "copy_confirmation_id" if copies else "confirmation_id"
        run = service.invoke(EXECUTE, {"confirmation_id": preview[choice], "keep_copies": copies})
        assert run["status"] == "completed" and run["result"]["renamed_count"] == 1
        assert before == {path: path.read_bytes() for path in before}
        assert not other.exists()
        assert all(row["operation_id"] is None for row in service.invoke(ITEMS, query)["items"])
