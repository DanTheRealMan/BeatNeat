"""0.8.64 review fix: a confirmed playlist whose folder can't be searched after the repairs.

One folder read error must not prevent the other playlists' updates.
When Apply repairs a damaged file first, it builds the write again on the repaired bytes and
compares it with the confirmed one. A confirmed playlist edit that is missing only because its
folder can no longer be searched is left out with a note in the Apply's History line, and the
rest is written; every other difference still refuses (single and bulk Apply on the server).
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

from beatneat.application.playlist_file_updates import GONE_FOLDER_REASON, PlaylistProblem
from beatneat.automation.apply_repairs import (
    RepairRefused,
    require_same_write,
    unreached_playlists_words,
)

_SETTINGS = {"path_update_mode": "standardized", "playlist_files_follow_changes": True}


@pytest.mark.parametrize("bulk", [False, True], ids=["single", "bulk"])
def test_a_confirmed_playlist_whose_folder_goes_away_after_the_repair_is_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bulk: bool
) -> None:
    from beatneat.automation import service as service_module

    if bulk:
        seed, service, selections, _originals = _mixed_batch(
            tmp_path, "folder-after-repair", **_SETTINGS
        )
    else:
        seed, service = _seeded(tmp_path, "folder-after-repair", **_SETTINGS)
        _truncate_seeded(service, seed)
    with closing(service):
        folder = tmp_path / "Separate playlist root"
        folder.mkdir()
        listed = folder / "Road Trip.m3u8"
        listed.write_text(seed.source_path.as_posix() + "\n", encoding="utf-8")
        _save_root(service, folder)
        local = seed.source_path.with_name("Ready.m3u8")
        local.write_text(seed.source_path.name + "\n", encoding="utf-8")
        execute: Any
        if bulk:
            preview = service.preview_bulk_review_apply(selections)
            execute = service.execute_bulk_review_apply
            args: tuple[Any, ...] = (selections,)
            repair_name = "run_repair_batch"
        else:
            preview = service.preview_review_apply(seed.source_path, seed.candidate_id)
            execute = service.execute_review_apply
            args = (seed.source_path, seed.candidate_id)
            repair_name = "run_repairs"
        assert "Road Trip.m3u8" in str(preview.get("playlist_edits", []))
        assert not preview["playlist_problems"]
        real = getattr(service_module, repair_name)
        moved: list[Path] = []

        def run_then_move(*inner: Any, **kwargs: Any) -> Any:
            repair = real(*inner, **kwargs)
            moved.append(folder.rename(tmp_path / "Moved playlist root"))
            return repair

        monkeypatch.setattr(service_module, repair_name, run_then_move)
        receipt = execute(
            *args,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            synchronize_plex=False,
        )
        assert moved
        note = receipt["playlist_folder_note"]
        assert "Road Trip.m3u8 wasn't changed" in note
        assert not seed.source_path.exists()
        # The playlist beside the song was updated; the one out of reach was not touched.
        assert local.read_text(encoding="utf-8") != seed.source_path.name + "\n"
        assert (moved[0] / listed.name).read_text(encoding="utf-8") == (
            seed.source_path.as_posix() + "\n"
        )


# -- the comparison itself -----------------------------------------------------------------------


class _Manifest:
    """The parts of a manifest :func:`require_same_write` reads, for the rules below."""

    def __init__(self, source: Path, edits: tuple[str, ...], *, extra: str = "") -> None:
        self.source = type("Source", (), {"path": source, "sha256_hex": "0" * 64})()
        self.library_root = source.parent
        self.playlists = edits
        self.extra = extra


def _intent(manifest: _Manifest, _repaired: Any) -> dict[str, Any]:
    document: dict[str, Any] = {"source": str(manifest.source.path), "extra": manifest.extra}
    if manifest.playlists:
        document["playlist_edits"] = [
            {"original": {"identity": {"path": path}}} for path in manifest.playlists
        ]
        document["playlist_bulk_undo"] = len(manifest.playlists) > 1
    return document


@pytest.fixture
def comparison(monkeypatch: pytest.MonkeyPatch) -> None:
    from beatneat.automation import apply_repairs

    monkeypatch.setattr(apply_repairs, "manifest_intent", _intent)
    monkeypatch.setattr(apply_repairs, "_playlist_edit_paths", lambda item: item.playlists)


def _folder(path: str) -> PlaylistProblem:
    # 0.8.64 (T1014b): the search found nothing below it (its evidence).
    return PlaylistProblem(Path(path), GONE_FOLDER_REASON, "folder", reached_below=())


@pytest.mark.usefixtures("comparison")
def test_only_an_edit_inside_a_folder_out_of_reach_is_left_out() -> None:
    song = Path("C:/Music/Song.mp3")
    confirmed = [_Manifest(song, ("C:/Lists/Road Trip.m3u8", "C:/Music/Ready.m3u8"))]
    rebuilt = [_Manifest(song, ("C:/Music/Ready.m3u8",))]
    left_out = require_same_write(
        confirmed,  # type: ignore[arg-type]
        rebuilt,  # type: ignore[arg-type]
        {},
        unreachable=(_folder("C:/Lists"),),
    )
    assert left_out == (Path("C:/Lists/Road Trip.m3u8"),)
    # Without the folder problem, the same difference refuses.
    with pytest.raises(RepairRefused, match="differs"):
        require_same_write(confirmed, rebuilt, {})  # type: ignore[arg-type]
    # A playlist problem that asks never makes an edit go quietly.
    asking = PlaylistProblem(Path("C:/Lists"), "The playlist is not valid UTF-8.", "playlist")
    with pytest.raises(RepairRefused, match="differs"):
        require_same_write(confirmed, rebuilt, {}, unreachable=(asking,))  # type: ignore[arg-type]


@pytest.mark.usefixtures("comparison")
def test_any_other_difference_still_refuses() -> None:
    song = Path("C:/Music/Song.mp3")
    confirmed = [_Manifest(song, ("C:/Lists/Road Trip.m3u8", "C:/Music/Ready.m3u8"))]
    # A new edit, a changed value, or an accessible edit gone.
    for rebuilt in (
        [_Manifest(song, ("C:/Music/Ready.m3u8", "C:/Music/New.m3u8"))],
        [_Manifest(song, ("C:/Music/Ready.m3u8",), extra="other")],
        [_Manifest(song, ())],
    ):
        with pytest.raises(RepairRefused, match="differs"):
            require_same_write(
                confirmed,  # type: ignore[arg-type]
                rebuilt,  # type: ignore[arg-type]
                {},
                unreachable=(_folder("C:/Lists"),),
            )


def test_the_note_names_the_playlists_left_out() -> None:
    one = unreached_playlists_words((Path("C:/Lists/Road Trip.m3u8"),))
    assert one == (
        "Playlists: Road Trip.m3u8 wasn't changed because its folder couldn't be searched by "
        "the time of the write."
    )
    many = unreached_playlists_words(tuple(Path(f"C:/Lists/{n}.m3u8") for n in "ABCD"))
    assert many == (
        "Playlists: A.m3u8, B.m3u8, C.m3u8 and 1 more weren't changed because their folders "
        "couldn't be searched by the time of the write."
    )
    assert unreached_playlists_words(()) == ""


def test_a_manifests_playlist_edits_are_named_by_their_playlists() -> None:
    from beatneat.automation.apply_repairs import _playlist_edit_paths

    edit = type("Edit", (), {"path": Path("C:/L/A.m3u8")})()
    manifest = type("Manifest", (), {"playlist_edits": (edit,)})()
    assert _playlist_edit_paths(manifest) == (str(Path("C:/L/A.m3u8")),)
