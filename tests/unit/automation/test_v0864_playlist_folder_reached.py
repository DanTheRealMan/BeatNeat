"""0.8.64 review fix (T1014b): only a playlist the rebuilt search could not reach is left out.

When Apply repairs a damaged file first, it builds the write again and compares it with the
confirmed one. A confirmed playlist edit is left out only when the rebuilt search could not reach
that playlist. A library folder above it that could not be listed is not enough: when the
playlist's own saved library folder was searched, its change is compared exactly, and a
difference refuses (single and bulk Apply on the server).
"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0861_repair_on_apply import (
    _mixed_batch,
    _seeded,
    _truncate_seeded,
)
from tests.unit.automation.test_v0864_playlist_folder_problems import _save_root

from beatneat.application import playlist_file_updates as updates
from beatneat.application import playlist_index as index_module
from beatneat.application.playlist_file_updates import (
    GONE_FOLDER_REASON,
    UNREADABLE_FOLDER_REASON,
    PlaylistProblem,
)
from beatneat.application.write_readiness import WriteRefusedError
from beatneat.automation.apply_repairs import RepairRefused, require_same_write


@pytest.mark.parametrize("use_index", [False, True], ids=["walk", "index"])
@pytest.mark.parametrize("bulk", [False, True], ids=["single", "bulk"])
@pytest.mark.parametrize("case", ["removed-edit", "changed-edit", "asking-problem"])
def test_a_folder_above_a_searched_playlist_root_never_waives_its_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str, bulk: bool, use_index: bool
) -> None:
    from beatneat.automation import service as service_module

    settings = {
        "path_update_mode": "standardized",
        "playlist_files_follow_changes": True,
        "playlist_index_enabled": use_index,
        "playlist_index_check_mode": "each_apply",
    }
    if bulk:
        seeded, service, selections, _originals = _mixed_batch(tmp_path, "reached", **settings)
    else:
        seeded, service = _seeded(tmp_path, "reached", **settings)
        _truncate_seeded(service, seeded)

    with closing(service):
        parent = tmp_path / "List root"
        reachable = parent / "Separately saved folder"
        reachable.mkdir(parents=True)
        _save_root(service, parent)
        _save_root(service, reachable)
        listed = reachable / "Confirmed.m3u8"
        listed.write_bytes((seeded.source_path.as_posix() + "\n").encode())
        damaged = seeded.source_path.read_bytes()
        execute: Any
        if bulk:
            preview = service.preview_bulk_review_apply(selections)
            args: tuple[Any, ...] = (selections,)
            execute = service.execute_bulk_review_apply
            repair_name = "run_repair_batch"
        else:
            preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
            args = (seeded.source_path, seeded.candidate_id)
            execute = service.execute_review_apply
            repair_name = "run_repairs"

        assert "Confirmed.m3u8" in str(preview["playlist_edits"])
        assert preview["playlist_problems"] == []
        run_repairs = getattr(service_module, repair_name)
        index = index_module.playlist_index_for(service.session_factory)
        folder = index._lister
        old_read = updates.read_sidecar_file
        traversed: list[Path] = []
        observed: list[Path] = []

        def visit(path: Any, *inner: Any, **kwargs: Any) -> Any:
            traversed.append(Path(path))
            if Path(path) == parent:
                raise PermissionError("Synthetic listing-only failure")
            return folder(path, *inner, **kwargs)

        def read(path: Any, *inner: Any, **kwargs: Any) -> Any:
            if path == listed:
                observed.append(path)
                if case == "asking-problem":
                    raise PermissionError("Synthetic playlist read failure")
            return old_read(path, *inner, **kwargs)

        def repair(*inner: Any, **kwargs: Any) -> Any:
            result = run_repairs(*inner, **kwargs)
            if case == "removed-edit":
                listed.write_bytes(b"Another Song.mp3\n")
            elif case == "changed-edit":
                with listed.open("ab") as playlist:
                    playlist.write(b"Another Song.mp3\n")
            monkeypatch.setattr(index, "_lister", visit)
            monkeypatch.setattr(updates, "read_sidecar_file", read)
            return result

        monkeypatch.setattr(service_module, repair_name, repair)
        with pytest.raises((ValueError, WriteRefusedError)) as refused:
            execute(
                *args,
                confirmation_id=preview["confirmation_id"],
                source_removal_confirmation_id=preview["source_removal_confirmation_id"],
                synchronize_plex=False,
            )
        assert parent in traversed and reachable in traversed
        if not (use_index and case == "removed-edit"):
            # (the index reads only the playlists that name a moving song)
            assert listed in observed
        expected = (
            "problem the confirmation did not include" if case == "asking-problem" else "differs"
        )
        assert expected in str(refused.value)
        assert seeded.source_path.read_bytes() == damaged


# -- the comparison itself -----------------------------------------------------------------------


class _Manifest:
    def __init__(self, source: Path, edits: tuple[str, ...]) -> None:
        self.source = type("Source", (), {"path": source, "sha256_hex": "0" * 64})()
        self.library_root = source.parent
        self.playlists = edits


def _intent(manifest: _Manifest, _repaired: Any) -> dict[str, Any]:
    document: dict[str, Any] = {"source": str(manifest.source.path)}
    if manifest.playlists:
        document["playlist_edits"] = [
            {"original": {"identity": {"path": path}}} for path in manifest.playlists
        ]
    return document


@pytest.fixture
def comparison(monkeypatch: pytest.MonkeyPatch) -> None:
    from beatneat.automation import apply_repairs

    monkeypatch.setattr(apply_repairs, "manifest_intent", _intent)
    monkeypatch.setattr(apply_repairs, "_playlist_edit_paths", lambda item: item.playlists)


def _compare(*problems: PlaylistProblem) -> tuple[Path, ...]:
    song = Path("C:/Music/Song.mp3")
    confirmed = [_Manifest(song, ("C:/Lists/Kept/Road Trip.m3u8", "C:/Music/Ready.m3u8"))]
    rebuilt = [_Manifest(song, ("C:/Music/Ready.m3u8",))]
    return require_same_write(
        confirmed,  # type: ignore[arg-type]
        rebuilt,  # type: ignore[arg-type]
        {},
        unreachable=problems,
    )


@pytest.mark.usefixtures("comparison")
def test_the_search_says_which_playlists_it_could_not_reach() -> None:
    lists = Path("C:/Lists")
    # Nothing below the folder was reached: the playlist is left out.
    gone = PlaylistProblem(lists, GONE_FOLDER_REASON, "folder", reached_below=())
    assert _compare(gone) == (Path("C:/Lists/Kept/Road Trip.m3u8"),)
    # A saved library folder that holds the playlist was searched: its change is compared.
    for root, recursive in (("C:/Lists/Kept", False), ("C:/Lists/Kept", True)):
        reached = PlaylistProblem(
            lists, UNREADABLE_FOLDER_REASON, "folder", reached_below=((root, recursive),)
        )
        with pytest.raises(RepairRefused, match="differs"):
            _compare(reached)
    # A root that does not hold it (not including subfolders) reaches nothing of it.
    shallow = PlaylistProblem(
        Path("C:/"), UNREADABLE_FOLDER_REASON, "folder", reached_below=(("C:/Lists", False),)
    )
    assert _compare(shallow) == (Path("C:/Lists/Kept/Road Trip.m3u8"),)
    # ...nor does one with a folder between it and the playlist that could not be listed.
    above = PlaylistProblem(
        Path("C:/"), UNREADABLE_FOLDER_REASON, "folder", reached_below=(("C:/Lists", True),)
    )
    with pytest.raises(RepairRefused, match="differs"):
        _compare(above)
    blocked = PlaylistProblem(
        Path("C:/Lists/Kept"), UNREADABLE_FOLDER_REASON, "folder", reached_below=()
    )
    assert _compare(above, blocked) == (Path("C:/Lists/Kept/Road Trip.m3u8"),)
    # A notice without the search's evidence never waives the exact plan.
    with pytest.raises(RepairRefused, match="differs"):
        _compare(PlaylistProblem(lists, GONE_FOLDER_REASON, "folder"))


def test_the_walk_gives_each_folder_it_could_not_list_the_roots_it_searched_below(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.domain.scope import ScanRoot

    parent = tmp_path / "List root"
    child = parent / "Kept"
    child.mkdir(parents=True)
    (child / "Road Trip.m3u8").write_text("Song.mp3\n", encoding="utf-8")
    original = updates._playlist_folder

    def folder(path: str, *args: Any, **kwargs: Any) -> Any:
        if Path(path) == parent:
            raise updates._DirectoryListingError(UNREADABLE_FOLDER_REASON, 0)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(updates, "_playlist_folder", folder)
    problems: list[PlaylistProblem] = []
    found = list(
        updates._playlist_paths(
            [ScanRoot(parent), ScanRoot(child, recursive=False)], problems=problems
        )
    )
    assert found == [(child, child / "Road Trip.m3u8")]
    [problem] = problems
    assert problem.path == parent
    assert problem.reached_below == ((str(child), False),)
