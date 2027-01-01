"""Specialist writers stop before the first identity change after an unread move."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from tests.unit.automation import test_mood_operations as mood_tests
from tests.unit.automation.test_move_after_tags import library as library
from tests.unit.automation.test_tempo_key_write import _execute, _preview
from tests.unit.automation.test_v0746_artist_names import write_mp3
from tests.unit.automation.test_v0867_unread_moves import moved

from beatneat.audio import quality_analysis, tempo_signal
from beatneat.audio.id3_writer import ExactCredits, ManagedID3Values
from beatneat.automation import genre_repair_operations as genre
from beatneat.automation import lyrics_batch, lyrics_operations
from beatneat.automation.artist_name_operations import ArtistNameOperations
from beatneat.automation.comment_frame_operations import CommentFrameOperations
from beatneat.automation.credits_operations import CreditsOperations
from beatneat.automation.duplicate_copy_operations import DuplicateCopyOperations
from beatneat.automation.duplicate_user_data_operations import DuplicateUserDataOperations
from beatneat.automation.joint_credit_ids import JointCreditIdsOperations
from beatneat.automation.loudness_operations import LoudnessOperations
from beatneat.automation.plex_agent_file_ids import PlexAgentFileIdsOperations
from beatneat.automation.release_id_operations import ReleaseIdOperations
from beatneat.automation.tempo_key_batch_write import TempoKeyBatchWrite
from beatneat.config import UserSettings
from beatneat.domain.release_identity import MusicBrainzTags

_REASON = "Navidrome hasn't read the move yet. Try again in a minute"
_MBID = ("6bcacc58-99dd-4633-9505-551230b45e05",)
mood_library = mood_tests.library


class ReachedWriteStage(Exception):
    """End a synthetic execution after confirmation and before making a real reservation."""


@pytest.fixture
def group(tmp_path):
    service = MagicMock()
    service._settings.return_value = UserSettings(backup_directory=str(tmp_path / "backup"))
    service._recovery_capacity.side_effect = ReachedWriteStage
    values = ManagedID3Values(
        title="Song",
        artist="Solo",
        album_artist="Group",
        album="Record",
        track_number=3,
        track_total=9,
        disc_number=None,
        disc_total=None,
        date=None,
        genre=None,
    )
    files = []
    for folder in ("ready", "waiting"):
        path = write_mp3(
            tmp_path / folder / "song.mp3",
            title="Song",
            artist="Solo",
            album_artist="Group",
            album="Record",
        )
        files.append(SimpleNamespace(path=path, size_bytes=path.stat().st_size, values=values))
    service.unread_navidrome_moves.return_value = frozenset({files[1].path})
    yield service, files
    service.require_moves_read_by_navidrome.assert_not_called()
    service.let_navidrome_read_moves.assert_not_called()


def _repair(operation, service, files):
    repair = operation(service)
    tmp_path = files[0].path.parent.parent
    plan = {
        "confirmation_id": "confirmed",
        "files": files,
        "settings": service._settings(),
        "backup_root": tmp_path / "backup",
    }
    repair._plan = Mock(return_value=plan)
    options = {}
    if operation in (CreditsOperations, ReleaseIdOperations, ArtistNameOperations):
        repair._preview_document = Mock(return_value=plan)
    if operation is ArtistNameOperations:
        plan["playlists"] = None  # 0.9.9: no playlist names these songs
    if operation is PlexAgentFileIdsOperations:
        options.update(from_ids=["old"], to_id="new")
    repair.execute(paths=[file.path for file in files], confirmation_id="confirmed", **options)


@pytest.mark.parametrize(
    ("operation", "change"),
    [
        (CreditsOperations, {"album_artist": "Changed"}),
        (
            CreditsOperations,
            {"exact_credits": ExactCredits(id3_frames=(("TXXX:ALBUMVERSION", ("A", "B")),))},
        ),
        (ArtistNameOperations, {"album_artist": "Changed"}),
        (ReleaseIdOperations, {"musicbrainz": MusicBrainzTags(album_id=_MBID)}),
        (ReleaseIdOperations, {"musicbrainz": MusicBrainzTags(release_track_id=_MBID)}),
    ],
)
def test_unread_move_in_later_file_stops_the_group_before_reservation(group, operation, change):
    service, files = group
    files[1].values = replace(files[1].values, **change)
    with pytest.raises(ValueError, match=_REASON):
        _repair(operation, service, files)
    service.unread_navidrome_moves.assert_called_once_with([file.path for file in files])
    service._recovery_capacity.assert_not_called()
    service.unread_navidrome_moves.return_value = frozenset()
    with pytest.raises(ReachedWriteStage):
        _repair(operation, service, files)


@pytest.mark.parametrize(
    ("operation", "change"),
    [
        (CreditsOperations, {"exact_credits": ExactCredits(composer=("Other",))}),
        (ArtistNameOperations, {"artist": "Changed"}),
        (ReleaseIdOperations, {"musicbrainz": MusicBrainzTags(recording_id=_MBID)}),
        (PlexAgentFileIdsOperations, {"musicbrainz": MusicBrainzTags(artist_ids=_MBID)}),
        (JointCreditIdsOperations, {"musicbrainz": MusicBrainzTags(album_artist_ids=_MBID)}),
        (CommentFrameOperations, {"remove_copied_v1_comment": "Note"}),
    ],
)
def test_specialists_can_repair_unrelated_frames_without_waiting(group, operation, change):
    service, files = group
    files[0].values = replace(files[0].values, album_artist="Changed")
    files[1].values = replace(files[1].values, **change)
    with pytest.raises(ReachedWriteStage):
        _repair(operation, service, files)


def test_loudness_does_not_wait(group, tmp_path):
    service, files = group
    service._settings.return_value = service._settings().model_copy(
        update={"loudness_tags_enabled": True}
    )
    loudness = LoudnessOperations(service)
    plan = {"confirmation_id": "reviewed", "backup_bytes": 200}
    loudness._plan = Mock(return_value=(plan, [[file] for file in files], tmp_path / "backup"))
    with pytest.raises(ReachedWriteStage):
        loudness.execute([f.path for f in files], confirmation_id="reviewed")


def test_genre_does_not_wait(group, monkeypatch):
    service, files = group
    repair = genre.GenreRepairOperations(service)
    rows = [
        {
            "path": str(file.path),
            "source_identity": genre.jsonable(genre.capture_source_identity(file.path)),
        }
        for file in files
    ]
    plan = {"schema": 1, "plan_id": "current", "settings": {}, "rows": rows}
    repair._load = Mock(return_value=plan)
    repair._load_left_out = Mock(return_value={})
    repair._plan_batch = Mock(side_effect=ReachedWriteStage)
    monkeypatch.setattr(genre, "genre_policy", lambda *_: {})
    monkeypatch.setattr(genre.genre_repair, "settings_snapshot", lambda *_: {})
    with pytest.raises(ReachedWriteStage):
        repair.execute(confirmation_id=genre._digest(plan), batch_size=1, synchronize_plex=False)


def test_duplicate_metadata_carry_checks_only_identity_changes(group):
    service, files = group
    files[1].values = replace(files[1].values, title="New title")
    with pytest.raises(ValueError, match=_REASON):
        _duplicate_carry(service, files[1], files[0])
    with pytest.raises(ReachedWriteStage):
        _duplicate_carry(service, files[0], files[1])


def _duplicate_carry(service, metadata, rating):
    copies = DuplicateCopyOperations(service)
    local = Mock(choice_required=False)
    copies._plan = Mock(
        return_value={
            "confirmation_id": "confirmed",
            "authority": {"synchronize_plex": False},
            "local_playlists": local,
            "removal_refusal": None,
            "removable": [
                SimpleNamespace(carry=metadata, user_data=[SimpleNamespace(write_plan=rating)])
            ],
            "user_settings": service._settings(),
            "backup_root": metadata.path.parent,
            "companions": SimpleNamespace(refusal=None),
        }
    )
    copies._recovery_need = Mock(side_effect=ReachedWriteStage)
    copies.execute(paths=[], confirmation_id="confirmed", synchronize_plex=False)


def test_restored_ratings_do_not_wait(group):
    service, files = group
    service._duplicate_copies.side_effect = ReachedWriteStage
    carry = DuplicateUserDataOperations(service)
    targets = [SimpleNamespace(write_plan=f) for f in files]
    with pytest.raises(ReachedWriteStage):
        carry._write_frames(targets, service._settings(), None)


def test_batch_lyrics_do_not_wait(group):
    service, files = group
    operations = lyrics_batch.LyricsBatchOperations(service)
    expires = datetime.now(UTC)
    writes = [_lyrics_write(file.path, index) for index, file in enumerate(files, 1)]
    preview = SimpleNamespace(expires_at=expires, payload={"run_id": "scan", "batch": 1})
    operations.lyrics.cache = Mock()
    operations.lyrics.cache.get.return_value = preview
    settings = SimpleNamespace(lyrics_write_lrc=False, backup_strategy="full_file")
    operations._review = Mock(return_value=(settings, {}, writes))
    confirmation = lyrics_batch._confirmation(
        "scan", 1, expires, False, writes, settings.backup_strategy
    )
    with pytest.raises(ReachedWriteStage):
        operations.execute("scan", 1, confirmation)


def _lyrics_write(path, index):
    source = SimpleNamespace(path=path, size_bytes=100)
    manifest = SimpleNamespace(source=source, manifest_id=str(index), backup_path=path)
    return SimpleNamespace(manifest=manifest, inventory_id=index, record_id=index, sidecar=None)


def test_single_lyrics_do_not_wait(group):
    service, files = group
    path = files[1].path
    operation = lyrics_operations.LyricsOperations(service)
    expires = datetime.now(UTC)
    operation.cache = Mock()
    operation.cache.get.return_value = SimpleNamespace(expires_at=expires, payload={})
    operation.write_settings = Mock(
        return_value=SimpleNamespace(lyrics_write_lrc=False, backup_strategy="full_file")
    )
    operation.validate_write = Mock(return_value=_lyrics_write(path, 1))
    confirmation = lyrics_operations._confirmation(
        "1", 1, 1, expires, sidecar=None, write_lrc=False, strategy="full_file"
    )
    with pytest.raises(ReachedWriteStage):
        operation.execute(path, confirmation)


def test_tempo_batch_does_not_wait(group):
    service, files = group
    run = TempoKeyBatchWrite(service)
    plan = {
        "run_id": "run",
        "backup": service._settings().backup_directory,
        "items": [
            {"decision_id": "completed"},
            *[
                {"path": str(f.path), "decision_id": str(i), "size_bytes": f.size_bytes}
                for i, f in enumerate(files)
            ],
        ],
    }
    run._load = Mock(return_value=plan)
    run._already_written = Mock(return_value={"completed": {"status": "written"}})
    controls = SimpleNamespace(
        run_id="run",
        segment=2,
        resumed_from=None,
        should_stop=lambda: False,
        position_progress=Mock(),
    )
    with pytest.raises(ReachedWriteStage):
        run.execute("confirmation", controls)


def test_unread_tempo_write_does_not_delay_or_lose_plays(library, monkeypatch):
    service, path, server = moved(library)
    estimate = tempo_signal.TempoKeyMeasurement("measured", 123.7, "F# minor", 45.0)
    monkeypatch.setattr(quality_analysis, "resolve_ffmpeg", lambda _: "synthetic")
    monkeypatch.setattr(tempo_signal, "analyse_file", lambda *_a, **_kw: estimate)
    preview = _preview(service, path)
    assert _execute(service, path, preview["confirmation_id"])["status"] == "written"
    assert server.scans == 1
    server.away = False
    server.request_scan()
    assert server.plays(path) == 5


def test_mood_write_does_not_wait(mood_library, monkeypatch):
    service, seeded = mood_library
    path = seeded.source_path
    wait = Mock(side_effect=AssertionError("A mood change cannot affect play counts"))
    monkeypatch.setattr(service, "unread_navidrome_moves", lambda _: frozenset({path}))
    monkeypatch.setattr(service, "let_navidrome_read_moves", wait)
    preview = service.invoke("library.mood.preview", {"path": str(path)})
    result = service.invoke(
        "library.mood.execute", {"path": str(path), "confirmation_id": preview["confirmation_id"]}
    )
    assert result["written"] == {"mood": "Upbeat"}
    wait.assert_not_called()
