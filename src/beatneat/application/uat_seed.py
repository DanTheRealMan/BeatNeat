"""Guarded synthetic state for writable desktop acceptance testing."""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from mutagen.id3 import APIC, ID3, TALB, TCON, TIT2, TPE1, TPE2, TPOS, TRCK, TXXX

from beatneat.application.fingerprint_service import FingerprintService
from beatneat.application.identification_service import IdentificationService
from beatneat.application.scan_service import ScanService
from beatneat.audio.fingerprint import FingerprintAvailability, FingerprintResult
from beatneat.audio.media import inspect_media
from beatneat.audio.synthetic_media import (
    mpeg_frames,
    picture_block,
    write_ape,
    write_flac,
    write_ogg_opus,
    write_ogg_vorbis,
    write_wma,
)
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.providers.acoustid import AcoustIdLookup, AcoustIdMatch
from beatneat.providers.musicbrainz import MusicBrainzRecording, MusicBrainzRelease

UAT_ROOT_PREFIX = "beatneat-uat-"
# Practice folders made by earlier versions, and by the scripts that check this name, still open.
_UAT_ROOT_PREFIXES = (UAT_ROOT_PREFIX, "mp3-cleaner-uat-")
UAT_EVIDENCE_NAME = "uat-sandbox.json"
_INCOMPLETE_MARKER_NAME = ".uat-seed-incomplete"
_FIXED_TIME = datetime(2026, 1, 1, tzinfo=UTC)
_FINGERPRINT = "AQAD-synthetic-mp3-cleaner-uat-fingerprint"
_ACOUSTID_ID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
_RECORDING_ID = "12345678-1234-4234-9234-123456789abc"
_RELEASE_ID = "87654321-4321-4321-8321-cba987654321"
_RELEASE_GROUP_ID = "bbbbbbbb-cccc-4ddd-8eee-ffffffffffff"
_EVIDENCE_TOP_LEVEL_KEYS = frozenset(
    {
        "schema_version",
        "kind",
        "root",
        "application",
        "media",
        "backup_directory",
        "identification",
        "authority",
    }
)
_MEDIA_KEYS = frozenset({"directory", "source_path", "size_bytes", "modified_time_ns", "sha256"})
_IDENTIFICATION_KEYS = frozenset(
    {"run_id", "candidate_id", "expected_current_title", "expected_proposed_title"}
)
_SOURCE_STEM = "Synthetic Source"
_SYNTHETIC_COVER = b"\x89PNG\r\n\x1a\nsynthetic-original-artwork"
# 0.7.41: the sandbox's one source can be any natively written format (``seed-uat --format``).
_SYNTHETIC_VORBIS_COMMENTS = {
    "TITLE": "Synthetic Source",
    "ARTIST": "MP3 Cleaner UAT",
    "ALBUMARTIST": "MP3 Cleaner UAT",
    "ALBUM": "Synthetic Source Album",
    "TRACKNUMBER": "1",
    "TRACKTOTAL": "1",
    "DISCNUMBER": "1",
    "DISCTOTAL": "1",
    "GENRE": "Synthetic",
    "MP3-CLEANER-UAT": "owned-synthetic-fixture",
}


@dataclass(frozen=True, slots=True)
class UatSeedResult:
    """Exact evidence for one completed isolated synthetic UAT sandbox."""

    root: Path
    app_paths: AppPaths
    media_directory: Path
    backup_directory: Path
    source_path: Path
    evidence_path: Path
    source_size_bytes: int
    source_modified_time_ns: int
    source_sha256: str
    identification_run_id: str
    candidate_id: str

    def as_evidence(self) -> dict[str, object]:
        """Return the canonical JSON-ready evidence document."""

        return {
            "schema_version": 1,
            "kind": "mp3-cleaner-synthetic-uat",
            "root": str(self.root),
            "application": {
                "data_dir": str(self.app_paths.data_dir),
                "cache_dir": str(self.app_paths.cache_dir),
                "log_dir": str(self.app_paths.log_dir),
                "database_path": str(self.app_paths.database_path),
            },
            "media": {
                "directory": str(self.media_directory),
                "source_path": str(self.source_path),
                "size_bytes": self.source_size_bytes,
                "modified_time_ns": self.source_modified_time_ns,
                "sha256": self.source_sha256,
            },
            "backup_directory": str(self.backup_directory),
            "identification": {
                "run_id": self.identification_run_id,
                "candidate_id": self.candidate_id,
                "expected_current_title": "Synthetic Source",
                "expected_proposed_title": "Synthetic Verified Title",
            },
            "authority": {
                "review_decision_created": False,
                "file_execution_snapshot_created": False,
                "artwork_execution_snapshot_created": False,
            },
        }


class _SyntheticFingerprintAdapter:
    """Deterministic local double used only by the explicit UAT seeder."""

    def __init__(self, expected_path: Path) -> None:
        self._expected_path = expected_path

    @staticmethod
    def availability() -> FingerprintAvailability:
        return FingerprintAvailability(True, "synthetic-uat-adapter", "Synthetic UAT adapter")

    def fingerprint(self, path: Path) -> FingerprintResult:
        if path != self._expected_path:
            raise ValueError("Synthetic fingerprint scope changed unexpectedly.")
        return FingerprintResult(_FINGERPRINT, 3.0)


class _SyntheticAcoustId:
    """Offline normalized AcoustID evidence for one owned fixture."""

    def lookup(
        self,
        *,
        fingerprint: str,
        duration_seconds: float,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> AcoustIdLookup:
        if is_cancelled is not None and is_cancelled():
            raise RuntimeError("Synthetic UAT identification was cancelled.")
        if fingerprint != _FINGERPRINT or duration_seconds != 3.0:
            raise ValueError("Synthetic fingerprint evidence changed unexpectedly.")
        return AcoustIdLookup(
            matches=(
                AcoustIdMatch(
                    acoustid_id=_ACOUSTID_ID,
                    score=0.97,
                    recording_ids=(_RECORDING_ID,),
                ),
            ),
            retrieved_at=_FIXED_TIME,
            from_cache=False,
        )


class _SyntheticMusicBrainz:
    """Offline normalized MusicBrainz evidence for one owned fixture."""

    def recording(
        self,
        recording_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> MusicBrainzRecording:
        if is_cancelled is not None and is_cancelled():
            raise RuntimeError("Synthetic UAT identification was cancelled.")
        if recording_id != _RECORDING_ID:
            raise ValueError("Synthetic recording identity changed unexpectedly.")
        return MusicBrainzRecording(
            recording_id=_RECORDING_ID,
            title="Synthetic Verified Title",
            artist_credit="MP3 Cleaner UAT",
            duration_ms=3000,
            releases=(
                MusicBrainzRelease(
                    release_id=_RELEASE_ID,
                    title="Synthetic Verified Album",
                    date="2026-01-01",
                    country="US",
                    status="Official",
                    release_group_id=_RELEASE_GROUP_ID,
                    release_group_title="Synthetic Verified Album",
                    release_group_first_release_date="2026-01-01",
                    secondary_types=(),
                    primary_type="Album",
                ),
            ),
            retrieved_at=_FIXED_TIME,
            from_cache=False,
        )


def seed_synthetic_uat(root: Path, *, media_format: str = "mp3") -> UatSeedResult:
    """Create one new isolated sandbox and a legitimate unapproved Review proposal.

    ``media_format`` (0.7.41) chooses the synthetic source's container: one of
    :data:`UAT_MEDIA_FORMATS`.
    """

    writer = _SYNTHETIC_WRITERS.get(media_format)
    if writer is None:
        raise ValueError(
            "Synthetic UAT media format must be one of: " + ", ".join(UAT_MEDIA_FORMATS) + "."
        )
    sandbox_root = _validate_new_root(root)
    app_paths = AppPaths.from_base(sandbox_root)
    media_directory = sandbox_root / "media"
    backup_directory = sandbox_root / "backups"
    source_path = media_directory / f"{_SOURCE_STEM}.{media_format}"
    evidence_path = sandbox_root / UAT_EVIDENCE_NAME
    incomplete_path = sandbox_root / _INCOMPLETE_MARKER_NAME

    sandbox_root.mkdir()
    incomplete_path.write_text(
        "Synthetic UAT seed did not complete. Do not launch this sandbox.\n",
        encoding="utf-8",
    )
    for directory in (
        app_paths.data_dir,
        app_paths.cache_dir,
        app_paths.log_dir,
        media_directory,
        backup_directory,
    ):
        directory.mkdir(parents=True, exist_ok=False)
    writer(source_path)

    engine = create_database(app_paths.database_path)
    try:
        session_factory = create_session_factory(engine)
        with session_factory.begin() as session:
            UserSettingsRepository(session).save(
                UserSettings(
                    backup_directory=str(backup_directory),
                    path_update_mode="keep_current",
                    embed_artwork=True,
                    # 0.7.72: the synthetic sandbox stays offline; updates only on request.
                    update_check_schedule="on_request",
                )
            )

        scan = ScanService(session_factory, inspector=inspect_media, batch_size=1, progress_every=1)
        scan_result = scan.scan(OperationScope(roots=(ScanRoot(media_directory, recursive=True),)))
        if scan_result.cancelled or scan_result.errors or scan_result.files_seen != 1:
            raise RuntimeError("Synthetic UAT scan did not persist exactly one healthy fixture.")

        fingerprint = FingerprintService(
            session_factory,
            _SyntheticFingerprintAdapter(source_path),
        ).fingerprint_file(source_path)
        if fingerprint.fingerprint != _FINGERPRINT:
            raise RuntimeError("Synthetic UAT fingerprint did not become current.")

        outcome = IdentificationService(
            session_factory=session_factory,
            acoustid=_SyntheticAcoustId(),
            musicbrainz=_SyntheticMusicBrainz(),
            now=lambda: _FIXED_TIME,
        ).identify(source_path)
        if outcome.disposition != "review_required" or outcome.candidate_count != 1:
            raise RuntimeError("Synthetic UAT identification did not create one Review proposal.")
        with session_factory() as session:
            queue = IdentificationReviewRepository(session).list_queue(limit=2, offset=0)
        if len(queue) != 1:
            raise RuntimeError("Synthetic UAT Review queue is not exact.")

        source_stat = source_path.stat()
        source_sha256 = _sha256_file(source_path)
        result = UatSeedResult(
            root=sandbox_root,
            app_paths=app_paths,
            media_directory=media_directory,
            backup_directory=backup_directory,
            source_path=source_path,
            evidence_path=evidence_path,
            source_size_bytes=source_stat.st_size,
            source_modified_time_ns=source_stat.st_mtime_ns,
            source_sha256=source_sha256,
            identification_run_id=outcome.run_id,
            candidate_id=queue[0].top_candidate_id,
        )
        evidence_path.write_text(
            json.dumps(result.as_evidence(), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        incomplete_path.unlink()
        return result
    finally:
        engine.dispose()


def load_synthetic_uat(root: Path) -> AppPaths:
    """Validate a completed sandbox marker and return its isolated application paths."""

    sandbox_root = _validate_existing_root(root)
    if (sandbox_root / _INCOMPLETE_MARKER_NAME).exists():
        raise ValueError("Synthetic UAT sandbox is still marked incomplete.")
    evidence_path = sandbox_root / UAT_EVIDENCE_NAME
    if not evidence_path.is_file():
        raise ValueError("Synthetic UAT sandbox has no completed marker.")
    try:
        document: Any = json.loads(evidence_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Synthetic UAT completed marker is unreadable.") from exc
    if not isinstance(document, dict) or frozenset(document) != _EVIDENCE_TOP_LEVEL_KEYS:
        raise ValueError("Synthetic UAT completed marker has an invalid shape.")
    if document.get("schema_version") != 1 or document.get("kind") != "mp3-cleaner-synthetic-uat":
        raise ValueError("Synthetic UAT completed marker has an unsupported identity.")
    if document.get("root") != str(sandbox_root):
        raise ValueError("Synthetic UAT completed marker is bound to a different root.")

    expected_paths = AppPaths.from_base(sandbox_root)
    application = document.get("application")
    if not isinstance(application, dict) or application != {
        "data_dir": str(expected_paths.data_dir),
        "cache_dir": str(expected_paths.cache_dir),
        "log_dir": str(expected_paths.log_dir),
        "database_path": str(expected_paths.database_path),
    }:
        raise ValueError("Synthetic UAT completed marker has invalid application paths.")
    if not expected_paths.database_path.is_file():
        raise ValueError("Synthetic UAT application database is unavailable.")

    media = document.get("media")
    backup = document.get("backup_directory")
    if (
        not isinstance(media, dict)
        or frozenset(media) != _MEDIA_KEYS
        or media.get("directory") != str(sandbox_root / "media")
        or not _is_synthetic_source_path(media.get("source_path"), sandbox_root)
        or not _positive_int(media.get("size_bytes"))
        or not _nonnegative_int(media.get("modified_time_ns"))
        or not _sha256_hex(media.get("sha256"))
        or backup != str(sandbox_root / "backups")
        or not (sandbox_root / "media").is_dir()
        or not (sandbox_root / "backups").is_dir()
    ):
        raise ValueError("Synthetic UAT completed marker has invalid fixture paths.")
    authority = document.get("authority")
    if authority != {
        "review_decision_created": False,
        "file_execution_snapshot_created": False,
        "artwork_execution_snapshot_created": False,
    }:
        raise ValueError("Synthetic UAT marker must not claim write authority.")
    identification = document.get("identification")
    if (
        not isinstance(identification, dict)
        or frozenset(identification) != _IDENTIFICATION_KEYS
        or not _bounded_identifier(identification.get("run_id"))
        or not _bounded_identifier(identification.get("candidate_id"))
        or identification.get("expected_current_title") != "Synthetic Source"
        or identification.get("expected_proposed_title") != "Synthetic Verified Title"
    ):
        raise ValueError("Synthetic UAT completed marker has invalid Review evidence.")
    return expected_paths


def _validate_new_root(root: Path) -> Path:
    if not root.is_absolute():
        raise ValueError("Synthetic UAT root must be absolute.")
    parent = root.parent.resolve(strict=True)
    sandbox_root = parent / root.name
    if not sandbox_root.name.startswith(_UAT_ROOT_PREFIXES):
        raise ValueError(f"Synthetic UAT root name must start with '{UAT_ROOT_PREFIX}'.")
    if sandbox_root.exists():
        raise ValueError("Synthetic UAT root must not already exist.")
    return sandbox_root


def _validate_existing_root(root: Path) -> Path:
    if not root.is_absolute():
        raise ValueError("Synthetic UAT root must be absolute.")
    sandbox_root = root.resolve(strict=True)
    if not sandbox_root.is_dir() or not sandbox_root.name.startswith(_UAT_ROOT_PREFIXES):
        raise ValueError("Synthetic UAT root is not a supported sandbox directory.")
    return sandbox_root


def _write_synthetic_mp3(path: Path) -> None:
    _write_synthetic_id3(path, b"\xff\xfb\x90\x64" + b"MP3-CLEANER-SYNTHETIC-AUDIO-PAYLOAD" * 64)


def _write_synthetic_id3(path: Path, audio: bytes) -> None:
    id3_factory = cast(Any, ID3)
    title_frame = cast(Any, TIT2)
    artist_frame = cast(Any, TPE1)
    album_artist_frame = cast(Any, TPE2)
    album_frame = cast(Any, TALB)
    track_frame = cast(Any, TRCK)
    disc_frame = cast(Any, TPOS)
    genre_frame = cast(Any, TCON)
    private_frame = cast(Any, TXXX)
    artwork_frame = cast(Any, APIC)
    tags = id3_factory()
    tags.add(title_frame(encoding=3, text=["Synthetic Source"]))
    tags.add(artist_frame(encoding=3, text=["MP3 Cleaner UAT"]))
    tags.add(album_artist_frame(encoding=3, text=["MP3 Cleaner UAT"]))
    tags.add(album_frame(encoding=3, text=["Synthetic Source Album"]))
    tags.add(track_frame(encoding=3, text=["1/1"]))
    tags.add(disc_frame(encoding=3, text=["1/1"]))
    tags.add(genre_frame(encoding=3, text=["Synthetic"]))
    tags.add(private_frame(encoding=3, desc="MP3-CLEANER-UAT", text=["owned-synthetic-fixture"]))
    tags.add(
        artwork_frame(
            encoding=3,
            mime="image/png",
            type=3,
            desc="Synthetic original artwork",
            data=b"\x89PNG\r\n\x1a\nsynthetic-original-artwork",
        )
    )
    tags.save(path, v2_version=3)
    with path.open("ab") as stream:
        stream.write(audio)


def _write_synthetic_flac(path: Path) -> None:
    write_flac(
        path,
        comments=_SYNTHETIC_VORBIS_COMMENTS,
        seconds=3.0,
        sample_rate=44_100,
        picture=(_SYNTHETIC_COVER, "image/png"),
    )


def _write_synthetic_ogg(path: Path) -> None:
    cover = base64.b64encode(
        picture_block(_SYNTHETIC_COVER, "image/png", description="Synthetic original artwork")
    ).decode("ascii")
    write_ogg_vorbis(
        path,
        comments={**_SYNTHETIC_VORBIS_COMMENTS, "METADATA_BLOCK_PICTURE": cover},
        seconds=3.0,
    )


def _write_synthetic_opus(path: Path) -> None:
    cover = base64.b64encode(
        picture_block(_SYNTHETIC_COVER, "image/png", description="Synthetic original artwork")
    ).decode("ascii")
    write_ogg_opus(path, comments={**_SYNTHETIC_VORBIS_COMMENTS, "METADATA_BLOCK_PICTURE": cover})


def _write_synthetic_ape(path: Path) -> None:
    write_ape(
        path,
        tags={
            "Title": "Synthetic Source",
            "Artist": "MP3 Cleaner UAT",
            "Album Artist": "MP3 Cleaner UAT",
            "Album": "Synthetic Source Album",
            "Track": "1/1",
            "Disc": "1/1",
            "Genre": "Synthetic",
            "MP3-CLEANER-UAT": "owned-synthetic-fixture",
        },
        cover=(_SYNTHETIC_COVER, "Synthetic original artwork.png"),
        seconds=3.0,
    )


def _write_synthetic_mp2(path: Path) -> None:
    # 115 MPEG-1 Layer II frames of 1,152 samples at 44.1 kHz: about three seconds of silence.
    _write_synthetic_id3(path, mpeg_frames(layer=2, frames=115))


def _write_synthetic_wma(path: Path) -> None:
    write_wma(
        path,
        tags={
            "Title": "Synthetic Source",
            "Author": "MP3 Cleaner UAT",
            "WM/AlbumArtist": "MP3 Cleaner UAT",
            "WM/AlbumTitle": "Synthetic Source Album",
            "WM/TrackNumber": "1",
            "WM/PartOfSet": "1/1",
            "WM/Genre": "Synthetic",
            "MP3-CLEANER-UAT": "owned-synthetic-fixture",
        },
        seconds=3.0,
    )


_SYNTHETIC_WRITERS: dict[str, Callable[[Path], None]] = {
    "mp3": _write_synthetic_mp3,
    "flac": _write_synthetic_flac,
    "ogg": _write_synthetic_ogg,
    "opus": _write_synthetic_opus,
    "ape": _write_synthetic_ape,
    "mp2": _write_synthetic_mp2,
    "wma": _write_synthetic_wma,
}
UAT_MEDIA_FORMATS: tuple[str, ...] = tuple(_SYNTHETIC_WRITERS)


def _is_synthetic_source_path(value: object, sandbox_root: Path) -> bool:
    return isinstance(value, str) and value in {
        str(sandbox_root / "media" / f"{_SOURCE_STEM}.{extension}")
        for extension in UAT_MEDIA_FORMATS
    }


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(64 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _bounded_identifier(value: object) -> bool:
    return isinstance(value, str) and 1 <= len(value) <= 128 and "\x00" not in value


def _positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _nonnegative_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _sha256_hex(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and value == value.lower()
        and all(character in "0123456789abcdef" for character in value)
    )
