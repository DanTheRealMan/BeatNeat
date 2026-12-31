from __future__ import annotations

from pathlib import Path

import pytest

from beatneat.application import format_conversion_preview
from beatneat.application.format_conversion_preview import (
    ConversionCandidate,
    ConversionLocation,
    ConversionPlacement,
    preview_format_conversion,
)
from beatneat.application.recovery_capacity import RecoveryCapacityAssessment
from beatneat.domain.format_conversion import (
    ConversionOptions,
    ConversionSourceAudio,
    ConversionTarget,
)


def _audio(_path: Path) -> ConversionSourceAudio:
    return ConversionSourceAudio(44_100, 2, 16, True)


def _capacity(
    allowed: bool, planned_file_count: int, planned_bytes: int
) -> RecoveryCapacityAssessment:
    return RecoveryCapacityAssessment(
        current_file_count=0,
        current_bytes=0,
        projected_file_count=planned_file_count,
        projected_bytes=planned_bytes,
        disk_total_bytes=10_000,
        disk_free_bytes=9_000,
        projected_disk_free_bytes=9_000 - planned_bytes,
        disk_free_percent=90,
        projected_disk_free_percent=89,
        minimum_free_percent=10,
        low_disk_warning=not allowed,
        allowed=allowed,
        message="Recovery space is available." if allowed else "Recovery space is insufficient.",
        planned_file_count=planned_file_count,
        planned_bytes=planned_bytes,
    )


@pytest.fixture
def source(tmp_path: Path) -> ConversionCandidate:
    root = tmp_path / "Library"
    audio = root / "Artist" / "Album" / "01 Song.wav"
    audio.parent.mkdir(parents=True)
    audio.write_bytes(b"synthetic preview source")
    return ConversionCandidate(audio, root, album_artist="Artist", album="Album")


@pytest.mark.parametrize(
    ("mode", "by_album", "relative_target"),
    [
        (ConversionLocation.BESIDE, False, "Library/Artist/Album/01 Song.flac"),
        (ConversionLocation.MIRROR_TREE, False, "Output/Artist/Album/01 Song.flac"),
        (ConversionLocation.EXPORT_ONLY, False, "Output/01 Song.flac"),
        (ConversionLocation.EXPORT_ONLY, True, "Output/Artist/Album/01 Song.flac"),
        (ConversionLocation.REPLACE, False, "Library/Artist/Album/01 Song.flac"),
    ],
)
def test_preview_resolves_each_location_without_creating_anything(
    tmp_path: Path, source: ConversionCandidate, mode, by_album, relative_target
):
    output = tmp_path / "Output"
    recovery = tmp_path / "Recovery"
    placement = ConversionPlacement(
        mode,
        output_root=output
        if mode in {ConversionLocation.MIRROR_TREE, ConversionLocation.EXPORT_ONLY}
        else None,
        export_by_album=by_album,
        recovery_root=recovery if mode is ConversionLocation.REPLACE else None,
    )
    preview = preview_format_conversion(
        (source,),
        ConversionOptions(ConversionTarget.FLAC),
        placement,
        intake_folders=(),
        probe=_audio,
        assess_recovery=lambda _root, count, size: _capacity(True, count, size),
    )

    (item,) = preview.items
    assert item.status == "ready"
    assert item.target == tmp_path / relative_target
    assert item.enter_library is (mode is not ConversionLocation.EXPORT_ONLY)
    assert item.retire_source is (mode is ConversionLocation.REPLACE)
    assert item.source_identity is not None
    assert item.source_identity.size_bytes == len(b"synthetic preview source")
    assert not item.target.exists() and not output.exists() and not recovery.exists()
    assert source.path.read_bytes() == b"synthetic preview source"


def test_conversion_refuses_to_ignore_a_wavpack_correction_file(tmp_path: Path) -> None:
    source = tmp_path / "Track.wv"
    source.write_bytes(b"synthetic WavPack stream")
    correction = source.with_suffix(".wvc")
    correction.write_bytes(b"synthetic correction stream")

    preview = preview_format_conversion(
        (ConversionCandidate(source),),
        ConversionOptions(ConversionTarget.FLAC),
        ConversionPlacement(),
        intake_folders=(),
        probe=_audio,
    )

    (item,) = preview.items
    assert item.status == "unsupported"
    assert item.reason is not None and ".wvc correction file" in item.reason
    assert correction.read_bytes() == b"synthetic correction stream"


def test_beside_collision_is_known_before_any_source_probe(source: ConversionCandidate):
    def unexpected(_path: Path) -> ConversionSourceAudio:
        pytest.fail("same path must be refused before reading audio")

    preview = preview_format_conversion(
        (source,),
        ConversionOptions(ConversionTarget.WAV),
        ConversionPlacement(),
        intake_folders=(),
        probe=unexpected,
    )

    (item,) = preview.items
    assert item.status == "collision"
    assert item.target == source.path
    assert item.source_identity is None


def test_same_suffix_beside_skips_per_item_destination_and_filesystem_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    def unexpected(*_args, **_kwargs):
        pytest.fail("a same-extension copy has no alternate destination to resolve")

    monkeypatch.setattr(format_conversion_preview, "_target_for", unexpected)
    monkeypatch.setattr(format_conversion_preview, "checked_source_status", unexpected)
    source = tmp_path / "Song.FLAC"
    result = preview_format_conversion(
        (ConversionCandidate(source),),
        ConversionOptions(ConversionTarget.FLAC),
        ConversionPlacement(),
        intake_folders=(),
        probe=unexpected,
    )

    (item,) = result.items
    assert item.status == "collision"
    assert item.target == item.source == source


@pytest.mark.parametrize("capacity_ok", [False, True])
def test_same_path_replace_binds_the_source_and_reserves_recovery(
    tmp_path: Path, source: ConversionCandidate, capacity_ok: bool
):
    recovery = tmp_path / "Recovery"
    calls = []

    def assess(root: Path, count: int, size: int) -> RecoveryCapacityAssessment:
        calls.append((root, count, size))
        return _capacity(capacity_ok, count, size)

    preview = preview_format_conversion(
        (source,),
        ConversionOptions(ConversionTarget.WAV, sample_rate_cap_hz=32_000),
        ConversionPlacement(ConversionLocation.REPLACE, recovery_root=recovery),
        intake_folders=(),
        probe=_audio,
        assess_recovery=assess,
    )

    (item,) = preview.items
    assert calls == [(recovery, 1, len(b"synthetic preview source"))]
    assert item.target == source.path
    assert item.source_identity is not None
    assert item.status == ("ready" if capacity_ok else "recovery_blocked")
    assert item.same_path_replacement
    assert item.notice == (
        "Replaces this file in place. The original is kept in recovery and can be restored."
    )


def test_replace_still_refuses_an_occupied_different_path(
    tmp_path: Path, source: ConversionCandidate
):
    occupied = source.path.with_suffix(".flac")
    occupied.write_bytes(b"existing library media")
    preview = preview_format_conversion(
        (source,),
        ConversionOptions(ConversionTarget.FLAC),
        ConversionPlacement(ConversionLocation.REPLACE, recovery_root=tmp_path / "Recovery"),
        intake_folders=(),
        probe=_audio,
        assess_recovery=lambda _root, count, size: _capacity(True, count, size),
    )
    assert preview.items[0].status == "collision"
    assert occupied.read_bytes() == b"existing library media"


def test_companions_copied_to_fresh_mirror_folder_are_bound_and_never_moved(
    tmp_path: Path, source: ConversionCandidate
):
    image = source.path.parent / "Folder.jpg"
    lyrics = source.path.with_suffix(".lrc")
    image.write_bytes(b"synthetic cover bytes")
    lyrics.write_text("[00:01.00] lyrics", encoding="utf-8")
    output = tmp_path / "Mirror"
    preview = preview_format_conversion(
        (source,),
        ConversionOptions(ConversionTarget.FLAC),
        ConversionPlacement(ConversionLocation.MIRROR_TREE, output_root=output),
        intake_folders=(),
        probe=_audio,
    )

    (item,) = preview.items
    assert item.status == "ready"
    (album_copy,) = preview.album_copies
    copies = (*item.lyrics_copies, *album_copy.moves)
    assert {move.target_path.name for move in copies} == {"Folder.jpg", lyrics.name}
    assert all(move.copy and move.source.sha256_hex for move in copies)
    assert not output.exists() and image.exists() and lyrics.exists()


def test_flat_export_reports_two_sources_competing_for_one_name(
    tmp_path: Path, source: ConversionCandidate
):
    second = tmp_path / "Other" / source.path.name
    second.parent.mkdir()
    second.write_bytes(b"another synthetic source")
    result = preview_format_conversion(
        (source, ConversionCandidate(second)),
        ConversionOptions(ConversionTarget.FLAC),
        ConversionPlacement(ConversionLocation.EXPORT_ONLY, output_root=tmp_path / "Export"),
        intake_folders=(),
        probe=_audio,
    )

    assert [item.status for item in result.items] == ["ready", "collision"]
    assert result.items[0].target == result.items[1].target


def test_probe_that_changes_a_file_leaves_no_ready_identity(source: ConversionCandidate):
    def change_during_probe(path: Path) -> ConversionSourceAudio:
        path.write_bytes(b"changed synthetic source with a different size")
        return _audio(path)

    preview = preview_format_conversion(
        (source,),
        ConversionOptions(ConversionTarget.FLAC),
        ConversionPlacement(),
        intake_folders=(),
        probe=change_during_probe,
    )

    (item,) = preview.items
    assert item.status == "unreadable"
    assert item.reason == "The audio changed during preview."
    assert item.source_identity is None


def test_recovery_assessment_of_only_one_original_does_not_allow_two_replacements(
    tmp_path: Path, source: ConversionCandidate
):
    second = source.path.with_name("02 Song.wav")
    second.write_bytes(b"another synthetic source")
    preview = preview_format_conversion(
        (source, ConversionCandidate(second)),
        ConversionOptions(ConversionTarget.WAV),
        ConversionPlacement(ConversionLocation.REPLACE, recovery_root=tmp_path / "Recovery"),
        intake_folders=(),
        probe=_audio,
        assess_recovery=lambda _root, _count, _size: _capacity(True, 1, source.path.stat().st_size),
    )

    assert [item.status for item in preview.items] == ["recovery_blocked", "recovery_blocked"]


def test_ambiguous_track_companion_is_reported_without_copying_or_dropping_it(
    tmp_path: Path, source: ConversionCandidate
):
    source.path.with_suffix(".mp3").write_bytes(b"another track with the same stem")
    lyric = source.path.with_suffix(".lrc")
    lyric.write_text("[00:01.00] lyrics", encoding="utf-8")
    preview = preview_format_conversion(
        (source,),
        ConversionOptions(ConversionTarget.FLAC),
        ConversionPlacement(ConversionLocation.MIRROR_TREE, output_root=tmp_path / "Mirror"),
        intake_folders=(),
        probe=_audio,
    )

    (item,) = preview.items
    assert item.status == "companions_blocked"
    assert not item.lyrics_copies and not preview.album_copies
    assert lyric.is_file()


def test_album_image_copy_refuses_existing_role_in_other_extension(
    tmp_path: Path, source: ConversionCandidate
):
    source.path.parent.joinpath("Folder.jpg").write_bytes(b"synthetic album image")
    mirror = tmp_path / "Mirror"
    destination_folder = mirror / "Artist" / "Album"
    destination_folder.mkdir(parents=True)
    existing_image = destination_folder / "Folder.png"
    existing_image.write_bytes(b"existing album image")
    result = preview_format_conversion(
        (source,),
        ConversionOptions(ConversionTarget.FLAC),
        ConversionPlacement(ConversionLocation.MIRROR_TREE, output_root=mirror),
        intake_folders=(),
        probe=_audio,
    )

    (item,) = result.items
    assert item.status == "companions_blocked"
    assert not result.album_copies
    assert existing_image.read_bytes() == b"existing album image"


def test_permission_denied_names_the_song_before_any_write(source, monkeypatch, tmp_path):
    import beatneat.application.format_conversion_preview as planning

    def denied(folder):
        raise PermissionError("[WinError 5] .convert-secret")

    monkeypatch.setattr(planning, "require_conversion_access", denied, raising=False)
    preview = preview_format_conversion(
        (source,),
        ConversionOptions(ConversionTarget.FLAC),
        ConversionPlacement(ConversionLocation.BESIDE),
        intake_folders=(),
        probe=_audio,
        assess_recovery=lambda _root, count, size: _capacity(True, count, size),
    )
    (item,) = preview.items
    assert item.source == source.path and item.status != "ready"
    assert "may not write" in item.reason and "Album" in item.reason
    assert "WinError" not in item.reason and ".convert-" not in item.reason
    assert list(source.path.parent.iterdir()) == [source.path]
