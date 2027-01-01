"""Plan an exact Plex music sidecar from the current tags in one physical folder."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Final, Literal

from beatneat.application.companion_files import CompanionFileError, is_audio_name
from beatneat.application.intake_inbox import is_manual_lane, saved_intake_folders
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
    _open_stable_source_handle,
    capture_source_identity,
)
from beatneat.application.mutation_plan import (
    PathIdentity,
    SourceIdentity,
    _identity_from_document,
    _path_identity_document,
    _require_exact_dict,
    _require_int,
    _require_text,
)
from beatneat.audio.album_frames import read_album_frames
from beatneat.audio.media import inspect_media, is_supported_media_path
from beatneat.audio.release_identity import read_musicbrainz_identifiers
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.placeholder_tags import album_folder, folder_artist, placeholder_value
from beatneat.domain.plex_music_nfo import AlbumNfo, ArtistNfo
from beatneat.domain.release_identity import MusicBrainzIdentifiers

type NfoKind = Literal["artist", "album"]

_MAX_ENTRIES: Final = 4096
_MAX_TRACKS: Final = 512
MAX_EXISTING_NFO_BYTES: Final = 1024 * 1024
MAX_NFO_PLAN_LENGTH: Final = 65_536


@dataclass(frozen=True, slots=True)
class NfoFileSnapshot:
    identity: PathIdentity
    device: int
    inode: int

    def document(self) -> dict[str, object]:
        return {
            "identity": _path_identity_document(self.identity),
            "device": self.device,
            "inode": self.inode,
        }

    @classmethod
    def from_document(cls, value: object) -> NfoFileSnapshot:
        fields = _require_exact_dict(value, {"identity", "device", "inode"})
        return cls(
            _identity_from_document(fields["identity"], PathIdentity),
            _require_int(fields["device"]),
            _require_int(fields["inode"]),
        )


@dataclass(frozen=True, slots=True)
class PlexNfoPlan:
    owner: SourceIdentity
    owner_count: int
    owners_sha256: str
    target: Path
    library_root: Path
    backup_root: Path
    payload: ArtistNfo | AlbumNfo
    existing: NfoFileSnapshot | None

    def current_target(self) -> NfoFileSnapshot | None:
        return current_nfo_target(self.target)

    def backup_path(self, operation_id: str, name: str) -> Path:
        return self.backup_root / "plex-nfo" / operation_id / f"{name}.nfo"

    @property
    def target_key(self) -> str:
        return normalize_path(self.target)

    @property
    def stage_prefix(self) -> str:
        return "nfo"

    @property
    def kind(self) -> NfoKind:
        return "album" if isinstance(self.payload, AlbumNfo) else "artist"

    def __post_init__(self) -> None:
        album = Path(album_folder(self.owner.path))
        folder = album if self.kind == "album" else album.parent
        if (
            self.target != folder / self.payload.filename
            or self.target.name != self.payload.filename
            or not 1 <= self.owner_count <= _MAX_TRACKS
            or re.fullmatch(r"[0-9a-f]{64}", self.owners_sha256) is None
            or any(
                not path.is_absolute() or ".." in path.parts
                for path in (self.library_root, self.backup_root)
            )
            or folder == self.library_root
            or not folder.is_relative_to(self.library_root)
            or self.backup_root.is_relative_to(self.library_root)
            or self.library_root.is_relative_to(self.backup_root)
            or (
                self.existing is not None
                and (
                    self.existing.identity.path != self.target
                    or self.existing.identity.size_bytes > MAX_EXISTING_NFO_BYTES
                )
            )
        ):
            raise ValueError("The reviewed NFO plan did not match its exact file and ownership.")

    def document(self) -> dict[str, object]:
        data = self.payload.to_bytes()
        return {
            "version": 1,
            "kind": self.kind,
            "owner": _path_identity_document(self.owner),
            "owner_count": self.owner_count,
            "owners_sha256": self.owners_sha256,
            "target": str(self.target),
            "target_key": normalize_path(self.target),
            "library_root": str(self.library_root),
            "backup_root": str(self.backup_root),
            "payload": asdict(self.payload),
            "existing": None if self.existing is None else self.existing.document(),
            "size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }

    def serialize(self) -> str:
        return json.dumps(
            self.document(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )

    @classmethod
    def deserialize(cls, document: str) -> PlexNfoPlan:
        try:
            if not 2 <= len(document) <= MAX_NFO_PLAN_LENGTH:
                raise ValueError("The NFO plan document is not bounded.")
            fields = json.loads(document)
            existing = fields["existing"]
            plan = cls(
                _identity_from_document(fields["owner"], SourceIdentity),
                _require_int(fields["owner_count"]),
                _require_text(fields["owners_sha256"]),
                Path(_require_text(fields["target"])),
                Path(_require_text(fields["library_root"])),
                Path(_require_text(fields["backup_root"])),
                _nfo_payload(fields["kind"], fields["payload"]),
                None if existing is None else NfoFileSnapshot.from_document(existing),
            )
            if plan.serialize() != document:
                raise ValueError("The NFO plan document changed.")
            return plan
        except (KeyError, TypeError, ValueError, RecursionError) as exc:
            raise CompanionFileError("Stored NFO preview evidence is invalid.") from exc


def _nfo_payload(kind: object, value: object) -> ArtistNfo | AlbumNfo:
    if kind == "artist":
        return _artist_payload(value)
    if kind == "album":
        fields = _require_exact_dict(value, {"title", "artist", "release_id", "release_group_id"})
        return AlbumNfo(
            _require_text(fields["title"]),
            _artist_payload(fields["artist"]),
            fields["release_id"],
            fields["release_group_id"],
        )
    raise ValueError("Invalid NFO type.")


def _artist_payload(value: object) -> ArtistNfo:
    fields = _require_exact_dict(value, {"name", "sort_name", "musicbrainz_id"})
    return ArtistNfo(_require_text(fields["name"]), fields["sort_name"], fields["musicbrainz_id"])


@dataclass(frozen=True, slots=True)
class _Track:
    path: Path
    record_id: int
    size_bytes: int
    modified_time_ns: int
    artist: str
    album: str
    identifiers: MusicBrainzIdentifiers
    sort_names: tuple[str, ...]

    def evidence(self, kind: NfoKind) -> tuple[object, ...]:
        relevant_ids: tuple[tuple[str, ...], ...] = (self.identifiers.album_artist_ids,)
        if kind == "album":
            relevant_ids += (self.identifiers.album_id, self.identifiers.release_group_id)
        return (
            str(self.path),
            self.record_id,
            self.size_bytes,
            self.modified_time_ns,
            self.artist,
            self.album,
            relevant_ids,
            self.sort_names,
        )


def plan_plex_nfo(
    factory: SessionFactory,
    path: Path,
    library_root: Path,
    backup_root: Path,
    kind: NfoKind,
    *,
    progress: Callable[[int, int, str], None] | None = None,
) -> PlexNfoPlan:
    """Refuse layouts or identities that could give one sidecar more than one owner.
    ``progress`` hears how many of the folder's tracks are read."""

    intake_folders = saved_intake_folders(factory)
    owner, paths, digest, folder, payload = reviewed_sidecar_scope(
        factory,
        path,
        library_root,
        backup_root,
        kind,
        intake_folders=intake_folders,
        progress=progress,
    )
    try:
        existing = current_nfo_target(folder / payload.filename)
        if (
            capture_source_identity(path) != owner
            or _folder_audio(folder, kind, intake_folders) != paths
        ):
            raise CompanionFileError(
                "The folder changed while preparing its NFO. Preview it again."
            )
    except (MetadataMutationError, OSError, ValueError) as exc:
        raise CompanionFileError(str(exc)) from exc
    return PlexNfoPlan(
        owner,
        len(paths),
        digest,
        folder / payload.filename,
        library_root,
        backup_root,
        payload,
        existing,
    )


def reviewed_sidecar_scope(
    factory: SessionFactory,
    path: Path,
    library_root: Path,
    backup_root: Path,
    kind: NfoKind,
    *,
    required_artist_id: str | None = None,
    intake_folders: Sequence[str],
    progress: Callable[[int, int, str], None] | None = None,
) -> tuple[SourceIdentity, tuple[Path, ...], str, Path, ArtistNfo | AlbumNfo]:
    """Bind a scanned folder and every track carrying its album-artist identity."""
    if kind not in {"artist", "album"}:
        raise CompanionFileError("Choose an artist or album NFO.")
    if any(
        not item.is_absolute() or ".." in item.parts for item in (path, library_root, backup_root)
    ):
        raise CompanionFileError("Choose an exact scanned library path and recovery folder.")
    if backup_root.is_relative_to(library_root) or library_root.is_relative_to(backup_root):
        raise CompanionFileError("Choose a recovery folder outside the library.")
    album = Path(album_folder(path))
    folder = album if kind == "album" else album.parent
    if (
        not path.is_relative_to(library_root)
        or folder == library_root
        or not folder.is_relative_to(library_root)
        or is_manual_lane(path.parent, intake_folders)
    ):
        raise CompanionFileError("The NFO needs an unambiguous folder inside a library root.")
    try:
        _assert_no_reparse_components(backup_root)
        paths = _folder_audio(folder, kind, intake_folders)
        if path not in paths:
            raise CompanionFileError("Select a scanned audio file inside the NFO folder.")
        owner = capture_source_identity(path)
        with factory() as session:
            inventory = InventoryRepository(session)
            read: list[_Track] = []
            for item in paths:
                if progress is not None:
                    progress(len(read), len(paths), "")
                read.append(_read_track(inventory, item, kind))
            tracks = tuple(read)
        main = next(track for track in tracks if track.path == path)
        payload = _payload(main, tracks, folder, library_root, kind)
        if required_artist_id is not None and any(
            track.identifiers.album_artist_ids != (required_artist_id,) for track in tracks
        ):
            raise CompanionFileError(
                "Every track must have the exact MusicBrainz album artist ID for this image."
            )
    except (MetadataMutationError, OSError, ValueError) as exc:
        raise CompanionFileError(str(exc)) from exc

    digest = hashlib.sha256(
        json.dumps(
            [track.evidence(kind) for track in tracks], ensure_ascii=False, separators=(",", ":")
        ).encode()
    ).hexdigest()
    return owner, paths, digest, folder, payload


def _folder_audio(folder: Path, kind: NfoKind, intake_folders: Sequence[str]) -> tuple[Path, ...]:
    pending = [(folder, 0)]
    maximum_depth = 1 if kind == "album" else 2
    paths: list[Path] = []
    entries_seen = 0
    while pending:
        current, depth = pending.pop()
        _assert_no_reparse_components(current)
        with os.scandir(current) as entries:
            for entry in entries:
                entries_seen += 1
                if entries_seen > _MAX_ENTRIES:
                    raise CompanionFileError("The sidecar folder is too large to verify at once.")
                mode = entry.stat(follow_symlinks=False)
                path = Path(entry.path)
                if stat.S_ISLNK(mode.st_mode) or getattr(mode, "st_file_attributes", 0) & 0x400:
                    raise CompanionFileError("The sidecar folder contains a link or reparse point.")
                if stat.S_ISDIR(mode.st_mode):
                    if depth == maximum_depth:
                        raise CompanionFileError(
                            "The sidecar folder has an ambiguous nested layout."
                        )
                    pending.append((path, depth + 1))
                elif is_audio_name(path):
                    album = Path(album_folder(path))
                    owner = album if kind == "album" else album.parent
                    if (
                        owner != folder
                        or not stat.S_ISREG(mode.st_mode)
                        or is_manual_lane(path.parent, intake_folders)
                    ):
                        raise CompanionFileError(f"The folder does not hold one {kind} layout.")
                    if len(paths) == _MAX_TRACKS:
                        raise CompanionFileError(
                            "The sidecar folder is too large to verify at once."
                        )
                    paths.append(path)
    return tuple(sorted(paths, key=str))


def _read_track(inventory: InventoryRepository, path: Path, kind: NfoKind) -> _Track:
    before = path.lstat()
    record = inventory.get_by_path(path)
    if (
        record is None
        or record.status in {"error", "pending", "unavailable"}
        or (before.st_size, before.st_mtime_ns) != (record.size_bytes, record.modified_time_ns)
    ):
        raise CompanionFileError("Rescan all audio in the folder before previewing its NFO.")
    if not is_supported_media_path(path):
        raise CompanionFileError("The folder contains an audio file whose tags cannot be verified.")
    _assert_no_reparse_components(path)
    inspection = inspect_media(path)
    album_artist = inspection.metadata.album_artist
    album = inspection.metadata.album
    if (
        inspection.status == "error"
        or placeholder_value(album_artist)
        or placeholder_value(album)
        or album_artist is None
        or album is None
    ):
        raise CompanionFileError("Every track needs readable album and album artist tags.")
    identifiers = read_musicbrainz_identifiers(path) or MusicBrainzIdentifiers()
    frames = (read_album_frames(path) or {}) if kind == "artist" else {}
    after = path.lstat()
    if _stat_key(before) != _stat_key(after):
        raise CompanionFileError("An audio file changed while preparing its NFO.")
    return _Track(
        path,
        record.id,
        after.st_size,
        after.st_mtime_ns,
        album_artist.strip(),
        album.strip(),
        identifiers,
        tuple(value.split("=", 1)[1] for value in frames.get("album_artist_sort", ())),
    )


def _payload(
    main: _Track, tracks: tuple[_Track, ...], target: Path, root: Path, kind: NfoKind
) -> ArtistNfo | AlbumNfo:
    if any(_name_key(item.artist) != _name_key(main.artist) for item in tracks):
        raise CompanionFileError("The folder does not hold one album artist.")
    artist_id = _unique(
        (value for item in tracks for value in item.identifiers.album_artist_ids),
        "MusicBrainz album artist IDs",
    )
    if kind == "artist":
        candidate = folder_artist(main.path, root=root)
        if (
            candidate is None
            or candidate.source != "artist_folder"
            or Path(candidate.folder) != target
            or _name_key(candidate.name) != _name_key(main.artist)
        ):
            raise CompanionFileError("The artist folder must agree with the album artist tag.")
        sort_name = _unique(
            (value for item in tracks for value in item.sort_names), "artist sort names"
        )
        return ArtistNfo(main.artist, sort_name, artist_id)

    if any(_name_key(item.album) != _name_key(main.album) for item in tracks):
        raise CompanionFileError("The folder does not hold one album title.")
    release = _unique(
        (value for item in tracks for value in item.identifiers.album_id), "MusicBrainz release IDs"
    )
    group = _unique(
        (value for item in tracks for value in item.identifiers.release_group_id),
        "MusicBrainz release-group IDs",
    )
    return AlbumNfo(main.album, ArtistNfo(main.artist, musicbrainz_id=artist_id), release, group)


def _unique(values: Iterable[str], field: str) -> str | None:
    found = {value.strip() for value in values if value.strip()}
    if len(found) > 1:
        raise CompanionFileError(f"The folder has conflicting {field}.")
    return next(iter(found), None)


def _name_key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


def _stat_key(info: os.stat_result) -> tuple[int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def current_nfo_target(target: Path) -> NfoFileSnapshot | None:
    """An existing sidecar is opaque and must be a bounded, exact regular file."""

    _assert_no_reparse_components(target.parent)
    with os.scandir(target.parent) as entries:
        for count, entry in enumerate(entries, 1):
            if count > _MAX_ENTRIES:
                raise CompanionFileError("The sidecar folder is too large to verify at once.")
            if entry.name.casefold() == target.name.casefold() and entry.name != target.name:
                raise CompanionFileError(
                    "A sidecar with a different spelling already occupies this name. "
                    f"Check the folder and use the exact name {target.name}."
                )
    try:
        return snapshot_nfo_file(target)
    except FileNotFoundError:
        return None


def snapshot_nfo_file(path: Path) -> NfoFileSnapshot:
    return read_nfo_file(path)[0]


def read_nfo_file(path: Path) -> tuple[NfoFileSnapshot, bytes]:
    """Read bounded bytes and verify their file identity without parsing XML."""
    return read_sidecar_file(path, maximum_bytes=MAX_EXISTING_NFO_BYTES)


class SidecarReadLimitError(CompanionFileError):
    def __init__(self, bytes_read: int) -> None:
        super().__init__("The existing sidecar is too large to verify.")
        self.bytes_read = bytes_read


def read_sidecar_file(path: Path, *, maximum_bytes: int) -> tuple[NfoFileSnapshot, bytes]:
    """Read bytes through an exact regular-file handle."""
    chunks: list[bytes] = []
    snapshot = stream_sidecar(path, maximum_bytes=maximum_bytes, consume=chunks.append)
    return snapshot, b"".join(chunks)


def stream_sidecar(
    path: Path,
    *,
    maximum_bytes: int | None = None,
    consume: Callable[[bytes], object] | None = None,
) -> NfoFileSnapshot:
    """Verify one stable file in bounded reads, optionally copying it as we go."""
    descriptor = _open_stable_source_handle(path)
    try:
        before = descriptor.info
        if before.st_ino <= 0:
            raise CompanionFileError("The sidecar storage does not report an exact file identity.")
        if maximum_bytes is None:
            maximum_bytes = before.st_size
        if before.st_size > maximum_bytes:
            raise SidecarReadLimitError(bytes_read=0)
        digest = hashlib.sha256()
        size = 0
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            while chunk := stream.read(min(1024 * 1024, maximum_bytes + 1 - size)):
                size += len(chunk)
                if size > maximum_bytes:
                    raise SidecarReadLimitError(bytes_read=size)
                digest.update(chunk)
                if consume is not None:
                    consume(chunk)
        after = os.fstat(descriptor)
        if (
            _stat_key(before) != _stat_key(after)
            or _stat_key(before) != _stat_key(path.lstat())
            or size != after.st_size
        ):
            raise CompanionFileError("The sidecar changed while its bytes were verified.")
    finally:
        os.close(descriptor)
    return NfoFileSnapshot(
        PathIdentity(path, size, after.st_mtime_ns, digest.hexdigest()),
        after.st_dev,
        after.st_ino,
    )
