"""File selections must use the inventory's equality, even for look-alike names."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.naming_fixtures import named_library
from tests.unit.automation.test_v0761_duplicate_copies import _mp3

from beatneat.application.format_conversion_preview import (
    ConversionCandidate,
    ConversionPlacement,
    preview_format_conversion,
)
from beatneat.application.local_lyrics import plan_lyric_import
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.automation import service
from beatneat.automation.approved_contradiction_operations import ApprovedContradictionOperations
from beatneat.automation.lyrics_batch import LyricsBatchOperations
from beatneat.automation.plex_batch_memory import KeptDifferences
from beatneat.db.repositories import normalize_path
from beatneat.domain.duplicate_playlist_target import RetainedCopy, choose_playlist_target
from beatneat.domain.format_conversion import (
    ConversionOptions,
    ConversionSourceAudio,
    ConversionTarget,
)


def test_rename_selects_both_spellings_and_undo_brings_back_the_right_bytes(
    tmp_path: Path,
) -> None:
    with named_library(tmp_path) as library:
        songs = [
            library.song(f"Incoming/{name}.mp3", title=name, track=number)
            for number, name in enumerate(("Maße", "Masse"), start=1)
        ]
        before = {song: song.read_bytes() for song in songs}
        with pytest.raises(ValueError, match="Selection paths must be distinct"):
            library.service.preview_filename_rename([*songs, songs[0]])
        if os.name == "nt":
            with pytest.raises(ValueError, match="Selection paths must be distinct"):
                library.service.preview_filename_rename([songs[1], songs[1].with_name("MASSE.MP3")])

        renamed = library.rename(songs)
        assert {Path(change["source"]) for change in renamed["changes"]} == set(songs)
        for change in renamed["changes"]:
            assert Path(change["target"]).read_bytes() == before[Path(change["source"])]
        library.service.undo_filename_rename(renamed["operation_id"])
        assert {song: song.read_bytes() for song in songs} == before


def test_the_two_repairs_keep_their_own_authorized_fields(tmp_path: Path) -> None:
    first, second = tmp_path / "Maße.mp3", tmp_path / "Masse.mp3"
    lanes = {"reviewed": ([first], None), "restricted": ([second], {"title"})}
    assert service._full_auto_repair_first_chunks(
        lanes, order=[second, first], cohort_of=lambda _: None, chunk_tracks=1
    ) == [{"restricted": ([second], {"title"})}, {"reviewed": ([first], None)}]


def test_moving_one_song_leaves_the_other_in_the_stable_lane(tmp_path: Path) -> None:
    first, second = tmp_path / "Maße.mp3", tmp_path / "Masse.mp3"
    stable = [first, second]
    renamed: list[Path] = []
    target = tmp_path / "New.mp3"
    service._promote_plex_renamed_path(stable, renamed, source=first, target=target)
    assert stable == [second]
    assert renamed == [target]


def test_a_rewrite_binds_only_the_file_named_in_the_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with named_library(tmp_path, approved_copy_contradictions="rewrite_follow_up") as library:
        paths = [library.song(f"{name}.mp3", title=name) for name in ("Straße", "Strasse")]
        rewrite = ApprovedContradictionOperations(library.service)
        proposed = [{"path": str(path), "proposed": {"title": "New"}} for path in paths]
        monkeypatch.setattr(rewrite, "_contradictions", lambda: proposed)
        preview = rewrite.preview_rewrite(paths=[paths[1]], limit=1)
        assert preview["executable"]
        assert [item["path"] for item in preview["items"]] == [str(paths[1])]
        with pytest.raises(ValueError, match="confirmation"):
            rewrite.execute_rewrite(
                paths=[paths[0]], limit=1, confirmation_id=preview["confirmation_id"]
            )


def test_submit_and_settle_only_the_named_track(tmp_path: Path) -> None:
    first, second = tmp_path / "Maße.mp3", tmp_path / "Masse.mp3"
    waves = service._FullAutoPlexWaves(wave_size=1, run=lambda *_: None)
    try:
        waves.submit([first], restricted_fields_by_path=None)
        assert waves.pending([first, second]) == [second]
    finally:
        waves.close()


def test_another_tracks_repair_does_not_block_the_write(tmp_path: Path) -> None:
    first, second = tmp_path / "Maße.mp3", tmp_path / "Masse.mp3"
    repairs = service._FullAutoRepairFirst(
        [{"reviewed": ([first], None)}], run=lambda *_: None, workers=1
    )
    try:
        assert repairs.settled(second)
        assert not repairs.settled(first)
    finally:
        repairs.close()


def test_only_the_changed_track_can_skip_the_initial_lookup(tmp_path: Path) -> None:
    first, second = tmp_path / "Maße.mp3", tmp_path / "Masse.mp3"
    assert not service._plex_pending_discovery(
        {first}, paths=[second], scan_roots=[tmp_path], scan_required=True
    )


def test_a_change_of_pending_song_invalidates_the_preview(tmp_path: Path) -> None:
    songs = [tmp_path / "Maße.mp3", tmp_path / "Masse.mp3"]
    keys = {
        service.AutomationService._plex_preview_request_key(
            songs, scan_roots=[tmp_path], scan_required=True, pending_discovery=[path]
        )
        for path in songs
    }
    assert len(keys) == 2


def test_a_rescan_cannot_skip_a_neighbour_of_a_renamed_track(tmp_path: Path) -> None:
    first, second = tmp_path / "Maße.mp3", tmp_path / "Masse.mp3"
    assert service._full_auto_regroup_scope(
        [first], [second], scan_roots=None, library_scanned=True
    ) == [first, second]


def test_only_the_song_released_for_title_repair_can_change_title(tmp_path: Path) -> None:
    first, second = tmp_path / "Maße.mp3", tmp_path / "Masse.mp3"
    fields = {normalize_path(first): {"title"}, normalize_path(second): {"artist"}}
    items = [
        {"source_path": str(path), "status": "different", "differences": {"title": ("A", "B")}}
        for path in (first, second)
    ]
    assert service._plex_regroup_candidates({"items": items}, fields) == ([first], [])


def test_album_permissions_do_not_cross_paths(tmp_path: Path) -> None:
    first, second = tmp_path / "Maße.mp3", tmp_path / "Masse.mp3"
    fields = service._full_auto_plex_lane_fields(
        [first, second], {normalize_path(first): {"title"}}
    )
    assert fields is not None
    assert fields[normalize_path(first)] == {"title"}
    assert "album" in fields[normalize_path(second)]


def test_permission_to_set_the_title_stays_with_the_selected_file(tmp_path: Path) -> None:
    first, second = tmp_path / "Maße.mp3", tmp_path / "Masse.mp3"
    items = [
        {"source_path": str(path), "status": "different", "differences": {"title": ("A", "B")}}
        for path in (first, second)
    ]
    scoped = service._scope_plex_comparison_fields(
        {"items": items},
        allowed_fields={"title", "artist"},
        allowed_fields_by_path={
            normalize_path(first): {"title"},
            normalize_path(second): {"artist"},
        },
    )
    assert [item["verification_field_scope"] for item in scoped["items"]] == [["title"], ["artist"]]


def test_a_scan_for_a_different_folder_does_not_cover_this_song(tmp_path: Path) -> None:
    song = tmp_path / "Maße" / "A.mp3"
    assert not service._plex_pending_discovery(
        {song}, paths=[song], scan_roots=[tmp_path / "Masse"], scan_required=True
    )


def test_checking_one_file_leaves_the_other_pending(tmp_path: Path) -> None:
    first, second = tmp_path / "Maße.mp3", tmp_path / "Masse.mp3"
    probe = service._PlexConvergenceProbe([first, second], lambda _: {normalize_path(second)})
    assert not probe()
    assert probe.pending_count == 1


def test_verification_is_retained_for_both_files(tmp_path: Path) -> None:
    names = [str(tmp_path / f"{name}.mp3") for name in ("Maße", "Masse")]
    combined = service._combine_plex_lane_results(
        {
            name: {"verification": {"items": [{"source_path": name, "status": "synchronized"}]}}
            for name in names
        }
    )
    assert combined is not None
    assert [item["source_path"] for item in combined["verification"]["items"]] == names


def test_only_one_poster_was_verified(tmp_path: Path) -> None:
    first, second = tmp_path / "Maße.mp3", tmp_path / "Masse.mp3"
    sync = {"verification": {"items": [{"source_path": str(first), "status": "synchronized"}]}}
    assert service._plex_poster_recheck_paths([first, second], sync) == [second]


def test_the_file_without_a_verified_destination_still_needs_review(tmp_path: Path) -> None:
    first, second = tmp_path / "Maße.mp3", tmp_path / "Masse.mp3"
    sync = {"verification": {"items": [{"source_path": str(first), "status": "synchronized"}]}}
    items = [{"path": str(second), "outcome": "applied", "applied": True}]
    service._record_full_auto_plex_verification(items, sync)
    assert items[0]["plex_review_required"]


def test_kept_differences_belong_to_the_exact_song(tmp_path: Path) -> None:
    memory = KeptDifferences()
    item = {
        "source_path": str(tmp_path / "Maße.mp3"),
        "status": "different",
        "differences": {"title": ["New", "Old"]},
    }
    assert memory.note({"items": [item]}, attempted_fields=lambda _: ["title"]) == 1
    assert memory.kept(item, ["title"])
    assert not memory.kept({**item, "source_path": str(tmp_path / "Masse.mp3")}, ["title"])


def test_choosing_a_keeper_cannot_select_the_other_copy(tmp_path: Path) -> None:
    with named_library(tmp_path) as library:
        first = _mp3(library.root / "Straße.mp3", title="Song")
        second = library.root / "Strasse.mp3"
        second.write_bytes(first.read_bytes())
        songs = [first, second]
        library.service.scan(selected_files=songs)
        preview = library.service.preview_duplicate_copies_removal
        ranked = preview(paths=songs, synchronize_plex=False)
        (group,) = ranked["groups"]
        for keep, remove in (songs, songs[::-1]):
            choice = preview(paths=songs, synchronize_plex=False, keep={group["group_id"]: keep})
            (selected,) = choice["groups"]
            assert selected["kept_path"] == str(keep)
            assert selected["remove_paths"] == [str(remove)]


def test_the_named_playlist_successor_wins_over_its_lookalike(tmp_path: Path) -> None:
    first, second = [RetainedCopy(str(tmp_path / f"{x}.mp3"), "lossy") for x in ("Maße", "Masse")]
    result = choose_playlist_target("lossy", successor=second.path, retained=[first, second])
    assert result.path == second.path


def test_windows_share_spelling_preserves_case_insensitive_selection() -> None:
    # Pure path rules only. The spellings below never go to the filesystem.
    retained = [
        RetainedCopy(r"\\example.invalid\music\Other.mp3", "lossy"),
        RetainedCopy(r"\\example.invalid\music\a.mp3", "lossy"),
    ]
    result = choose_playlist_target(
        "lossy", successor="//EXAMPLE.INVALID/Music/A.MP3", retained=retained
    )
    assert result.path == retained[1].path


@pytest.mark.parametrize(
    ("one", "two"),
    [
        ("Straße", "Strasse"),
        ("ﬁle", "file"),
        ("\N{GREEK SMALL LETTER FINAL SIGMA}", "\N{GREEK SMALL LETTER SIGMA}"),
    ],
)
def test_conversion_accepts_distinct_sources_and_targets(
    tmp_path: Path, one: str, two: str
) -> None:
    paths = [tmp_path / f"{name}.wav" for name in (one, two)]
    for path in paths:
        path.write_bytes(b"synthetic source")
    preview = preview_format_conversion(
        [ConversionCandidate(path, tmp_path) for path in [*paths, paths[0]]],
        ConversionOptions(ConversionTarget.FLAC),
        ConversionPlacement(),
        intake_folders=(),
        probe=lambda _: ConversionSourceAudio(44_100, 2, 16, True),
    )
    assert [item.status for item in preview.items] == ["ready", "ready", "collision"]


@pytest.mark.parametrize("other", ["Masse.mp3", "Masse.lrc"])
def test_lyrics_match_the_exact_stem(tmp_path: Path, other: str) -> None:
    song = _mp3(tmp_path / "Maße.mp3", title="Song")
    path = song.with_suffix(".lrc")
    path.write_text("[00:01]Clouds", encoding="utf-8")
    (tmp_path / other).write_bytes(b"other")
    plan = plan_lyric_import(capture_source_identity(song), path)
    assert plan.ready and plan.path == path
    plan.require_current()


def test_distinct_lyrics_exports_do_not_share_a_destination(tmp_path: Path) -> None:
    with named_library(tmp_path) as library:
        batch = LyricsBatchOperations(library.service)
        writes = [
            SimpleNamespace(
                manifest=SimpleNamespace(
                    backup_path=tmp_path / "backups" / "copy" / f"{name}.mp3",
                    source=SimpleNamespace(size_bytes=100),
                ),
                sidecar=SimpleNamespace(target=tmp_path / f"{name}.lrc", size_bytes=10),
            )
            for name in ("Maße", "Masse")
        ]
        assert batch._capacity(writes, reserve=False)["planned_file_count"] == 4
        with pytest.raises(ValueError, match="same synced lyrics file"):
            batch._capacity([writes[0], writes[0]], reserve=False)
