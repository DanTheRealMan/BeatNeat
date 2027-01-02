"""Immutable managed-tag/path manifests and separately bound execution authorization.

The planner performs no filesystem access. It binds an approved decision and exact source identity
to ordered backup/staging/verification requirements, while keeping promotion and source removal
described exactly; explicit authorization remains a separate immutable value.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, fields, replace
from functools import lru_cache
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Literal, cast

from beatneat.audio.id3_writer import (
    EmbeddedArtwork,
    ExactCredits,
    InvolvedPeople,
    ManagedID3Values,
)
from beatneat.audio.media import is_supported_media_path
from beatneat.domain.album_frames import AlbumFramePlan
from beatneat.domain.classical_credits import CreditPlan
from beatneat.domain.classical_tags import ClassicalTags
from beatneat.domain.conductor import ConductorPlan
from beatneat.domain.disc_titles import DiscTitlePlan
from beatneat.domain.inbox_write import InboxParts
from beatneat.domain.loudness import LoudnessTags
from beatneat.domain.musical_tag_values import MusicalTagValues
from beatneat.domain.naming import (
    LITERAL_BACKSLASH_PATH_MESSAGE,
    NamingError,
    folder_key,
    literal_backslash_reason,
    sanitize_windows_segment,
    visible_path_component,
    windows_segment_is_safe,
    with_visible_filename,
)
from beatneat.domain.path_limits import (
    bounded_marked_name,
    bounded_operation_name,
    legacy_operation_name,
    operation_name_candidates,
    utf16_length,
)
from beatneat.domain.release_identity import MusicBrainzTags
from beatneat.domain.song_artists import SongArtistPlan
from beatneat.domain.sort_names import SortNamePlan
from beatneat.domain.tag_editor import TagPatch
from beatneat.domain.user_frames import UserFramePlan
from beatneat.ui import messages_inbox_write as messages

if TYPE_CHECKING:
    from beatneat.application.artwork_mutation import ArtworkProvenance
    from beatneat.application.playlist_file_updates import PlaylistEdit

_SHA256 = re.compile(r"[0-9a-f]{64}")
type ArtworkAction = Literal["preserve_existing", "replace_front_cover"]
# Schema 5 (0.7.17): the manifest also binds one reviewed front cover, written by the same
# staged rewrite as the managed tags. Schemas 2-4 never carry artwork and keep their identities.
_SINGLE_REWRITE_SCHEMA_VERSION = 5
_ARTWORK_MIME_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
_MAX_ARTWORK_BYTES = 25_000_000
type MutationPathChangeKind = Literal["none", "rename", "move"]
type MutationOperation = Literal[
    "record_intent",
    "verify_source_identity",
    "create_verified_backup",
    "write_staged_copy",
    "verify_staged_copy",
    "promote_staged_copy",
    "verify_promoted_copy",
    "rollback_on_failure",
    "hold_original_source",
    "record_completion",
]
_OPERATIONS: tuple[MutationOperation, ...] = (
    "record_intent",
    "verify_source_identity",
    "create_verified_backup",
    "write_staged_copy",
    "verify_staged_copy",
    "promote_staged_copy",
    "verify_promoted_copy",
    "rollback_on_failure",
    "hold_original_source",
    "record_completion",
)


@dataclass(frozen=True, slots=True)
class PathIdentity:
    """Exact identity of a regular file at a canonical absolute path."""

    path: Path
    size_bytes: int
    modified_time_ns: int
    sha256_hex: str

    def __post_init__(self) -> None:
        if (
            not isinstance(self.path, Path)
            or not self.path.is_absolute()
            or not _is_canonical_absolute(self.path)
        ):
            raise ValueError("Source path must be a canonical absolute Path.")
        for label, value in (
            ("Source size", self.size_bytes),
            ("Source modification time", self.modified_time_ns),
        ):
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError(f"{label} must be a non-negative integer.")
        if not isinstance(self.sha256_hex, str) or _SHA256.fullmatch(self.sha256_hex) is None:
            raise ValueError("Source SHA-256 must be 64 lowercase hexadecimal characters.")


@dataclass(frozen=True, slots=True)
class SourceIdentity(PathIdentity):
    """Exact audio source snapshot required before an authorized staged mutation."""

    def __post_init__(self) -> None:
        PathIdentity.__post_init__(self)
        if not is_supported_media_path(self.path):
            raise ValueError("Source identity must describe a supported audio file.")


@dataclass(frozen=True, slots=True)
class CompanionMove:
    source: PathIdentity
    target_path: Path
    shared_folder: bool = False
    copy: bool = False

    def document(self) -> dict[str, object]:
        return {
            "source": _path_identity_document(self.source),
            "target_path": str(self.target_path),
            "shared_folder": self.shared_folder,
            **({"copy": True} if self.copy else {}),
        }


@dataclass(frozen=True, slots=True)
class MatchingPicture:
    """Two confirmed album pictures that must stay in place. Neither is a move."""

    source: PathIdentity
    destination: PathIdentity

    def __post_init__(self) -> None:
        from beatneat.application.companion_files import is_album_companion

        old, new = self.source.path, self.destination.path
        if (
            old.parent == new.parent
            or not is_album_companion(old)
            or not is_album_companion(new)
            or old.stem.casefold() != new.stem.casefold()
            or self.source.size_bytes != self.destination.size_bytes
            or self.source.sha256_hex != self.destination.sha256_hex
        ):
            raise ValueError("An album picture must match the same role in the other folder.")

    def document(self) -> dict[str, object]:
        return {
            "source": _path_identity_document(self.source),
            "destination": _path_identity_document(self.destination),
        }

    @property
    def note(self) -> str:
        path = self.source.path
        return (
            f"{path.name} stays in {path.parent.name}; "
            f"{self.destination.path.parent.name} already has the same picture."
        )


def matching_pictures_from_document(value: object) -> tuple[MatchingPicture, ...]:
    if not isinstance(value, list) or len(value) > 32:
        raise ValueError("Invalid matching pictures.")
    pictures = []
    for item in value:
        fields = _require_exact_dict(item, {"source", "destination"})
        pictures.append(
            MatchingPicture(
                _identity_from_document(fields["source"], PathIdentity),
                _identity_from_document(fields["destination"], PathIdentity),
            )
        )
    return tuple(pictures)


@dataclass(frozen=True, slots=True)
class CompanionFolderDeparture:
    """An earlier audio move that must be verified before carrying shared folder images."""

    source: SourceIdentity
    target_path: Path

    def document(self) -> dict[str, object]:
        return {
            "source": _path_identity_document(self.source),
            "target_path": str(self.target_path),
        }


@dataclass(frozen=True, slots=True)
class FolderRestRef:
    """0.9.2: the files that move along once the album's last song has moved, as reviewed.
    ``doubtful``: one of their folders doesn't look like one album's own, and the person asked."""

    plan_id: str
    file_count: int
    doubtful: bool = False

    def __post_init__(self) -> None:
        if _SHA256.fullmatch(self.plan_id) is None or not 0 <= self.file_count <= 1_000_000:
            raise ValueError("The files that move along are not named exactly.")

    def document(self) -> dict[str, object]:
        return {
            "plan_id": self.plan_id,
            "file_count": self.file_count,
            **({"doubtful": True} if self.doubtful else {}),
        }

    @classmethod
    def from_document(cls, value: object) -> FolderRestRef:
        doubtful = isinstance(value, dict) and value.get("doubtful") is True
        fields = _require_exact_dict(
            value, {"plan_id", "file_count"} | ({"doubtful"} if doubtful else set())
        )
        return cls(_require_text(fields["plan_id"]), _require_int(fields["file_count"]), doubtful)


@dataclass(frozen=True, slots=True)
class ManifestArtwork:
    """One exact reviewed front cover written by the same staged rewrite as the tags (0.7.17).

    Full Auto binds the approved cover's SHA-256, length, MIME type, APIC description and full
    provider provenance into the manifest identity, so the immutable Review execution snapshot
    authorizes exactly these bytes. Inbox plans use the same binding on other formats.
    """

    payload_sha256: str
    byte_count: int
    mime_type: str
    description: str
    provenance: ArtworkProvenance

    def __post_init__(self) -> None:
        from beatneat.application.artwork_mutation import ArtworkProvenance

        if (
            not isinstance(self.provenance, ArtworkProvenance)
            or not isinstance(self.payload_sha256, str)
            or _SHA256.fullmatch(self.payload_sha256) is None
            or self.provenance.payload_sha256 != self.payload_sha256
            or not isinstance(self.byte_count, int)
            or isinstance(self.byte_count, bool)
            or not 1 <= self.byte_count <= _MAX_ARTWORK_BYTES
            or self.mime_type not in _ARTWORK_MIME_TYPES
            or not isinstance(self.description, str)
            or not self.description
            or self.description != self.description.strip()
            or "\x00" in self.description
            or len(self.description) > 200
        ):
            raise ValueError("Manifest artwork must bind one exact validated front cover.")

    @classmethod
    def bind(cls, artwork: EmbeddedArtwork, provenance: ArtworkProvenance) -> ManifestArtwork:
        """Bind validated cover bytes and their provider provenance."""

        return cls(
            payload_sha256=hashlib.sha256(artwork.data).hexdigest(),
            byte_count=len(artwork.data),
            mime_type=artwork.mime_type,
            description=artwork.description,
            provenance=provenance,
        )

    def matches(self, artwork: EmbeddedArtwork) -> bool:
        """Return whether ``artwork`` is byte-for-byte the bound cover."""

        return (
            isinstance(artwork, EmbeddedArtwork)
            and len(artwork.data) == self.byte_count
            and artwork.mime_type == self.mime_type
            and artwork.description == self.description
            and hashlib.sha256(artwork.data).hexdigest() == self.payload_sha256
        )


@dataclass(frozen=True, slots=True)
class MutationManifest:
    """One deterministic safety manifest that describes exact filesystem paths."""

    schema_version: int
    manifest_id: str
    decision_id: str
    source: SourceIdentity
    managed_values: ManagedID3Values
    artwork_action: ArtworkAction
    library_root: Path
    target_relative_path: PureWindowsPath
    target_path: Path
    backup_path: Path
    staging_path: Path
    operations: tuple[MutationOperation, ...]
    requires_source_removal: bool
    artwork: ManifestArtwork | None = None
    companions: tuple[CompanionMove, ...] = ()
    matching_pictures: tuple[MatchingPicture, ...] = ()
    retains_album_companions: bool = False
    folder_departures: tuple[CompanionFolderDeparture, ...] = ()
    playlist_edits: tuple[PlaylistEdit, ...] = ()
    playlist_departures: tuple[CompanionFolderDeparture, ...] = ()
    playlist_bulk_undo: bool = False
    folder_rest: FolderRestRef | None = None

    def __post_init__(self) -> None:
        expected_source_removal = _path_key(self.source.path) != _path_key(self.target_path)
        if (
            self.managed_values.conductor is not None
            and self.managed_values.conductor.value is not None
            and self.managed_values.tag_patch is None
            and self.managed_values.conductor.decision_id != self.decision_id
        ):
            raise ValueError("The conductor must belong to this approved recording.")
        for credit in (self.managed_values.orchestra, self.managed_values.soloists):
            if (
                credit is not None
                and credit.values
                and self.managed_values.tag_patch is None
                and credit.decision_id != self.decision_id
            ):
                raise ValueError("The credits must belong to this approved recording.")
        if self.managed_values.lyrics is not None and (
            self.schema_version != 4 or self.source.path != self.target_path
        ):
            raise ValueError("A lyrics-only manifest must keep the file at its current path.")
        single_rewrite = self.schema_version == _SINGLE_REWRITE_SCHEMA_VERSION
        inbox = self.managed_values.inbox
        if inbox is not None:
            from beatneat.audio.inbox_writer import unsupported_parts

            if (
                self.schema_version not in (4, _SINGLE_REWRITE_SCHEMA_VERSION)
                or str(self.source.path) != str(self.target_path)
                or self.has_companion_scope
                or self.folder_departures
                or self.folder_rest
                or self.playlist_edits
                or self.playlist_departures
                or self.playlist_bulk_undo
                or inbox.cover != single_rewrite
                or unsupported_parts(self.source.path, inbox, self.artwork)
            ):
                raise ValueError(messages.INBOX_WRITE_SCOPE())
        artwork_is_consistent = (
            isinstance(self.artwork, ManifestArtwork)
            and self.artwork_action == "replace_front_cover"
            and (inbox is not None or self.source.path.suffix.casefold() == ".mp3")
            if single_rewrite
            else self.artwork is None and self.artwork_action == "preserve_existing"
        )
        if self.managed_values.loudness_tags is not None and (
            self.schema_version != 4 or str(self.source.path) != str(self.target_path)
        ):
            raise ValueError("A loudness write keeps the exact source path and artwork.")
        if self.managed_values.musical_tags is not None and (
            self.schema_version != 4
            or str(self.source.path) != str(self.target_path)
            or self.companions
            or self.matching_pictures
            or self.retains_album_companions
            or self.folder_departures
        ):
            raise ValueError("A musical tag write keeps the exact source path and its companions.")
        if self.managed_values.tag_patch is not None and (
            self.schema_version != 4
            or str(self.source.path) != str(self.target_path)
            or self.companions
            or self.matching_pictures
            or self.retains_album_companions
            or self.folder_departures
        ):
            raise ValueError("A tag patch keeps the exact source path and its companions.")
        if not artwork_is_consistent:
            raise ValueError("MutationManifest is an invalid or inconsistent safety manifest.")
        bounded_staging = _staging_name_rule(
            self.schema_version, self.target_path, self.manifest_id, self.staging_path.name
        )
        paths_are_consistent = (
            self.target_path == self.library_root / Path(*self.target_relative_path.parts)
            and self.backup_path.parent.name == self.manifest_id
            and self.backup_path.name == self.source.path.name
            and self.staging_path.parent == self.target_path.parent
            and bounded_staging is not None
            and self.target_path.suffix.casefold() == self.source.path.suffix.casefold()
        )
        expected_manifest_id = _calculate_manifest_id(
            schema_version=self.schema_version,
            decision_id=self.decision_id,
            source=self.source,
            managed_values=self.managed_values,
            library_root=self.library_root,
            target_relative_path=self.target_relative_path,
            backup_root=self.backup_path.parent.parent,
            artwork=self.artwork,
            bounded_staging_name=bool(bounded_staging),
            companions=self.companions,
            matching_pictures=self.matching_pictures,
            retains_album_companions=self.retains_album_companions,
            folder_departures=self.folder_departures,
            playlist_edits=self.playlist_edits,
            playlist_departures=self.playlist_departures,
            playlist_bulk_undo=self.playlist_bulk_undo,
            folder_rest=self.folder_rest,
        )
        if (
            self.schema_version not in (2, 3, 4, _SINGLE_REWRITE_SCHEMA_VERSION)
            or _SHA256.fullmatch(self.manifest_id) is None
            or self.manifest_id != expected_manifest_id
            or self.operations != _OPERATIONS
            or not paths_are_consistent
            or self.requires_source_removal is not expected_source_removal
            or not isinstance(self.retains_album_companions, bool)
        ):
            raise ValueError("MutationManifest is an invalid or inconsistent safety manifest.")
        if self.has_companion_scope or self.folder_departures:
            _validate_companions(self)
            if len(serialize_mutation_manifest(self)) > 65_536:
                raise ValueError("The companion manifest exceeds the journal document limit.")
        if self.playlist_edits or self.playlist_departures or self.playlist_bulk_undo:
            _validate_playlist_edits(self)
        if self.folder_rest is not None and (
            not isinstance(self.folder_rest, FolderRestRef)
            or _path_key(self.source.path.parent) == _path_key(self.target_path.parent)
        ):
            raise ValueError("Files move along only when the song gets another folder.")

    @property
    def takes_files_along(self) -> bool:
        """0.9.2: whether more than an empty folder follows this song."""

        return self.folder_rest is not None and self.folder_rest.file_count > 0

    @property
    def backup_bytes(self) -> int:
        return (
            self.source.size_bytes
            + sum(move.source.size_bytes for move in self.companions)
            + sum(edit.original.identity.size_bytes for edit in self.playlist_edits)
        )

    @property
    def backup_count(self) -> int:
        return 1 + len(self.companions) + len(self.playlist_edits)

    @property
    def has_companion_scope(self) -> bool:
        return bool(self.companions or self.matching_pictures) or self.retains_album_companions

    def companion_backup(self, move: CompanionMove) -> Path:
        return self.backup_path.parent / "companions" / move.source.path.name


@dataclass(frozen=True, slots=True)
class MutationAuthorization:
    """Explicit confirmation bound to one exact immutable manifest."""

    manifest_id: str
    apply_authorized: bool
    source_removal_authorized: bool
    review_candidate_id: str

    def __post_init__(self) -> None:
        if (
            _SHA256.fullmatch(self.manifest_id) is None
            or self.apply_authorized is not True
            or not isinstance(self.source_removal_authorized, bool)
            or not isinstance(self.review_candidate_id, str)
            or not self.review_candidate_id.strip()
            or len(self.review_candidate_id) > 200
        ):
            raise ValueError("Mutation authorization is invalid.")


def mutation_path_change_kind(manifest: MutationManifest) -> MutationPathChangeKind:
    """Describe a path mutation in language suitable for operator confirmation."""

    if not isinstance(manifest, MutationManifest):
        raise TypeError("manifest must be a MutationManifest.")
    if not manifest.requires_source_removal:
        return "none"
    if _path_key(manifest.source.path.parent) == _path_key(manifest.target_path.parent):
        return "rename"
    return "move"


def keeps_id3v24(settings: Any) -> bool:
    """Whether writes also keep an ID3v2.4 tag that has no list of separate artists yet.

    Only ``fill_missing_song_artists`` decides. ``song_artists_id3v24`` works on a list that this
    option adds, and a tag that has the list keeps its version without any option
    (``id3_writer._safe_output_version``).
    """
    return bool(getattr(settings, "fill_missing_song_artists", False))


def keep_artist_list_version(source: Path, settings: Any) -> bool:
    """Bind the separate artist option on MPEG writes, even without a list change."""
    return source.suffix.casefold() in {".mp3", ".mp2"} and keeps_id3v24(settings)


def bind_wav_riff_info(values: ManagedID3Values, source: Path, settings: Any) -> ManagedID3Values:
    """Bind the format choices of a WAV, Matroska, WebM, MP3 or MP2 write."""

    choices = wav_info_choices(source, settings) | matroska_choices(source, settings)
    choices["keep_artist_list_version"] = keep_artist_list_version(source, settings)
    if all(getattr(values, name) == value for name, value in choices.items()):
        return values
    return replace(values, **choices)


def matroska_choices(source: Path, settings: Any) -> dict[str, Any]:
    """The ``ManagedID3Values`` field ``matroska_ffmpeg_names`` of a write of ``source`` under
    the saved settings: the default for every format but Matroska and WebM (0.8.62)."""

    from beatneat.audio.formats import MATROSKA, WEBM, media_format_for_path

    if media_format_for_path(source) not in {MATROSKA, WEBM}:
        return {"matroska_ffmpeg_names": True}
    return {"matroska_ffmpeg_names": bool(getattr(settings, "matroska_ffmpeg_names", True))}


def wav_info_choices(source: Path, settings: Any) -> dict[str, Any]:
    """The ``ManagedID3Values`` fields ``riff_info`` and ``riff_info_text`` of a write of
    ``source`` under the saved settings: the defaults for every format but WAV (0.8.61)."""

    from beatneat.audio.formats import WAV, media_format_for_path

    if media_format_for_path(source) is not WAV:
        return {"riff_info": True, "riff_info_text": "windows_compatible"}
    text = getattr(settings, "wav_riff_info_text", "windows_compatible")
    return {
        "riff_info": bool(getattr(settings, "wav_riff_info_tags", True)),
        "riff_info_text": text if text == "utf8" else "windows_compatible",
    }


def build_mutation_manifest(
    *,
    decision_id: str,
    source: SourceIdentity,
    managed_values: ManagedID3Values,
    library_root: Path,
    target_relative_path: PureWindowsPath,
    backup_root: Path,
    artwork: ManifestArtwork | None = None,
    companions: tuple[CompanionMove, ...] = (),
    matching_pictures: tuple[MatchingPicture, ...] = (),
    retains_album_companions: bool = False,
    folder_departures: tuple[CompanionFolderDeparture, ...] = (),
    playlist_edits: tuple[PlaylistEdit, ...] = (),
    playlist_departures: tuple[CompanionFolderDeparture, ...] = (),
    playlist_bulk_undo: bool = False,
    folder_rest: FolderRestRef | None = None,
) -> MutationManifest:
    """Build a deterministic manifest without reading or changing any filesystem object.

    ``artwork`` (0.7.17) adds one reviewed front cover that the same staged rewrite embeds; it
    produces a schema 5 manifest for MP3 or an explicit Inbox write. Without it the manifest is the
    unchanged schema 4 tag/path manifest.
    """
    _validate_decision_id(decision_id)
    if not isinstance(source, SourceIdentity):
        raise TypeError("source must be a SourceIdentity.")
    if not isinstance(managed_values, ManagedID3Values):
        raise TypeError("managed_values must be ManagedID3Values.")
    for label, path in (
        ("Library root", library_root),
        ("Backup root", backup_root),
    ):
        _validate_absolute_path(label, path)
    if not _is_within(source.path, library_root):
        raise ValueError("Source path must be inside the selected library root.")
    _validate_target_relative_path(
        target_relative_path, _source_relative(source.path, library_root)
    )
    require_backup_outside_library(library_root, backup_root)
    if artwork is not None and (
        not isinstance(artwork, ManifestArtwork)
        or (managed_values.inbox is None and source.path.suffix.casefold() != ".mp3")
    ):
        raise ValueError("A single-rewrite cover requires validated artwork and an MP3 source.")
    schema_version = 4 if artwork is None else _SINGLE_REWRITE_SCHEMA_VERSION

    target_path = library_root / Path(*target_relative_path.parts)
    # 0.7.60: the staged copy's name is bounded (``staging_name``). Whether it differs from the
    # pre-0.7.60 name depends only on the token's length, never on its value, so it is known
    # before the identity is; a manifest whose staged name is shortened binds that in its id.
    placeholder = "0" * 64
    bounded_staging_name = staging_name(target_path, placeholder) != legacy_operation_name(
        stem=target_path.stem, token=placeholder, marker="stage", suffix=target_path.suffix
    )
    manifest_id = _calculate_manifest_id(
        schema_version=schema_version,
        decision_id=decision_id,
        source=source,
        managed_values=managed_values,
        library_root=library_root,
        target_relative_path=target_relative_path,
        backup_root=backup_root,
        artwork=artwork,
        bounded_staging_name=bounded_staging_name,
        companions=companions,
        matching_pictures=matching_pictures,
        retains_album_companions=retains_album_companions,
        folder_departures=folder_departures,
        playlist_edits=playlist_edits,
        playlist_departures=playlist_departures,
        playlist_bulk_undo=playlist_bulk_undo,
        folder_rest=folder_rest,
    )
    backup_path = backup_root / manifest_id / source.path.name
    staging_path = target_path.parent / staging_name(target_path, manifest_id)
    return MutationManifest(
        schema_version=schema_version,
        manifest_id=manifest_id,
        decision_id=decision_id,
        source=source,
        managed_values=managed_values,
        artwork_action="preserve_existing" if artwork is None else "replace_front_cover",
        library_root=library_root,
        target_relative_path=target_relative_path,
        target_path=target_path,
        backup_path=backup_path,
        staging_path=staging_path,
        operations=_OPERATIONS,
        requires_source_removal=_path_key(source.path) != _path_key(target_path),
        artwork=artwork,
        companions=companions,
        matching_pictures=matching_pictures,
        retains_album_companions=retains_album_companions,
        folder_departures=folder_departures,
        playlist_edits=playlist_edits,
        playlist_departures=playlist_departures,
        playlist_bulk_undo=playlist_bulk_undo,
        folder_rest=folder_rest,
    )


def bind_folder_rest(manifest: MutationManifest, rest: FolderRestRef | None) -> MutationManifest:
    """0.9.2: the manifest with the files that move along once its song has moved."""

    return manifest if rest == manifest.folder_rest else _rebuilt(manifest, folder_rest=rest)


def song_alone(
    manifest: MutationManifest, target: PureWindowsPath | None = None
) -> MutationManifest:
    """0.9.10: the write of the song with nothing beside it: no pictures, playlists or other files.
    ``target``: with this new name."""

    if target is None and not (
        manifest.companions
        or manifest.matching_pictures
        or manifest.retains_album_companions
        or manifest.folder_departures
        or manifest.playlist_edits
        or manifest.playlist_departures
        or manifest.playlist_bulk_undo
        or manifest.folder_rest
    ):
        return manifest
    return _rebuilt(
        manifest,
        target,
        companions=(),
        matching_pictures=(),
        retains_album_companions=False,
        folder_departures=(),
        playlist_edits=(),
        playlist_departures=(),
        playlist_bulk_undo=False,
        folder_rest=None,
    )


def _rebuilt(
    manifest: MutationManifest, target: PureWindowsPath | None = None, **scope: Any
) -> MutationManifest:
    """The manifest with another scope beside its song, under the identity that scope gives it."""

    kept = {
        name: getattr(manifest, name)
        for name in (
            "companions",
            "matching_pictures",
            "retains_album_companions",
            "folder_departures",
            "playlist_edits",
            "playlist_departures",
            "playlist_bulk_undo",
            "folder_rest",
        )
    }
    return build_mutation_manifest(
        decision_id=manifest.decision_id,
        source=manifest.source,
        managed_values=manifest.managed_values,
        library_root=manifest.library_root,
        target_relative_path=target or manifest.target_relative_path,
        backup_root=manifest.backup_path.parent.parent,
        artwork=manifest.artwork,
        **{**kept, **scope},
    )


def bind_mutation_companions(
    manifest: MutationManifest,
    *,
    companions: tuple[CompanionMove, ...],
    matching_pictures: tuple[MatchingPicture, ...] = (),
    retains_album_companions: bool = False,
    folder_departures: tuple[CompanionFolderDeparture, ...] = (),
) -> MutationManifest:
    """Rebuild the exact manifest identity when confirming a path's companion scope."""

    return _rebuilt(
        manifest,
        companions=companions,
        matching_pictures=matching_pictures,
        retains_album_companions=retains_album_companions,
        folder_departures=folder_departures,
    )


def bind_mutation_playlists(
    manifest: MutationManifest,
    edits: tuple[PlaylistEdit, ...],
    *,
    departures: tuple[CompanionFolderDeparture, ...] = (),
    bulk_undo: bool = False,
) -> MutationManifest:
    """Return the exact manifest for the track and its reviewed playlist scope."""
    if not (edits or bulk_undo or manifest.playlist_edits or manifest.playlist_bulk_undo):
        return manifest
    return _rebuilt(
        manifest,
        playlist_edits=edits,
        playlist_departures=departures,
        playlist_bulk_undo=bulk_undo,
    )


def staging_name(target_path: Path, manifest_id: str) -> str:
    """The staged copy's name beside ``target_path`` (schemas 4 and 5; bounded since 0.7.60).

    ``.{target stem}.{manifest id}.stage{suffix}`` as before whenever that name is within the
    file-system limits (``domain/path_limits.bounded_operation_name``); otherwise the target
    stem is shortened, never the manifest id or the extension. Until 0.7.60 the name was always
    the target name plus 72 characters: a 176-character, 190-byte target made a 262-byte name
    the NAS refused.
    """

    return bounded_operation_name(
        stem=target_path.stem,
        token=manifest_id,
        marker="stage",
        suffix=target_path.suffix,
        parent=target_path.parent,
    )


def undo_safety_paths(backup: Path, operation_id: str, suffix: str) -> tuple[Path, Path]:
    """The two bounded names an Undo can bind before recording its intent."""
    return (
        backup.parent / f"{operation_id}.undo-safety{suffix}",
        backup.parent / f"{operation_id}.undo-spare{suffix}",
    )


def undo_staging_path(source_path: Path, operation_id: str, suffix: str) -> Path:
    """The copy of the backup an Undo stages beside the original path (bounded since 0.7.60).

    ``.{source stem}.{operation id}.undo-stage{suffix}`` whenever that is within the limits,
    otherwise with the stem shortened (``domain/path_limits.bounded_operation_name``).
    """

    return source_path.parent / bounded_operation_name(
        stem=source_path.stem,
        token=operation_id,
        marker="undo-stage",
        suffix=suffix,
        parent=source_path.parent,
    )


def undo_staging_paths(source_path: Path, operation_id: str, suffix: str) -> tuple[Path, ...]:
    """Every name an Undo's staged copy may have: bounded, then the pre-0.7.60 one if it differs."""

    return tuple(
        source_path.parent / name
        for name in operation_name_candidates(
            stem=source_path.stem,
            token=operation_id,
            marker="undo-stage",
            suffix=suffix,
            parent=source_path.parent,
        )
    )


def rollback_copy_path(source_path: Path) -> Path:
    """The hidden copy an Apply rollback restores from, beside the source (0.7.38).

    ``.<name>.rollback``; since 0.7.60 bounded (``domain/path_limits.bounded_marked_name``): a
    name too long for that gets a shortened stem and a digest of the full name.
    """

    return source_path.parent / bounded_marked_name(
        name=source_path.name, marker="rollback", parent=source_path.parent
    )


def rollback_copy_paths(source_path: Path) -> tuple[Path, ...]:
    """The bounded rollback copy path, then the pre-0.7.60 one when it differs (0.7.60)."""

    bounded = rollback_copy_path(source_path)
    legacy = source_path.parent / f".{source_path.name}.rollback"
    return (bounded,) if bounded == legacy else (bounded, legacy)


def _staging_name_rule(
    schema_version: int, target_path: Path, manifest_id: str, name: str
) -> bool | None:
    """Which staging-name rule ``name`` follows (0.7.60).

    ``True``: the bounded name, shortened (it differs from the pre-0.7.60 name; the identity
    binds that). ``False``: the name every release before 0.7.60 used (equal to the bounded name
    whenever that is within the limits). ``None``: neither, an invalid manifest. A manifest an
    earlier release journaled keeps its old name, even one a file system refused: recovery must
    still read and classify it.
    """

    if schema_version in {2, 3}:
        return False if name == f".{target_path.stem}.{manifest_id}.stage.mp3" else None
    legacy = legacy_operation_name(
        stem=target_path.stem, token=manifest_id, marker="stage", suffix=target_path.suffix
    )
    if name == staging_name(target_path, manifest_id):
        return name != legacy
    return False if name == legacy else None


def serialize_mutation_manifest(manifest: MutationManifest) -> str:
    """Return a canonical bounded JSON document for durable journaling."""
    if not isinstance(manifest, MutationManifest):
        raise TypeError("manifest must be a MutationManifest.")
    managed_values = managed_values_document(manifest.managed_values, manifest.schema_version)
    payload = {
        "schema_version": manifest.schema_version,
        "manifest_id": manifest.manifest_id,
        "decision_id": manifest.decision_id,
        "source": _path_identity_document(manifest.source),
        "managed_values": managed_values,
        "artwork_action": manifest.artwork_action,
        "library_root": str(manifest.library_root),
        "target_relative_path": str(manifest.target_relative_path),
        "target_path": str(manifest.target_path),
        "backup_path": str(manifest.backup_path),
        "staging_path": str(manifest.staging_path),
        "operations": manifest.operations,
        "requires_source_removal": manifest.requires_source_removal,
    }
    if manifest.artwork is not None:
        payload["artwork"] = _artwork_document(manifest.artwork)
    payload.update(
        _companion_scope_document(
            manifest.companions,
            manifest.retains_album_companions,
            manifest.folder_departures,
            manifest.matching_pictures,
        )
    )
    payload.update(
        _playlist_scope_document(
            manifest.playlist_edits, manifest.playlist_departures, manifest.playlist_bulk_undo
        )
    )
    if manifest.folder_rest is not None:
        payload["folder_rest"] = manifest.folder_rest.document()
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def deserialize_mutation_manifest(document: str) -> MutationManifest:
    """Reconstruct and fully validate one canonical manifest document.

    0.9.10: a write reads its own manifest back about 25 times, because every journal event checks
    it. The last few are kept: the same text is always the same immutable manifest. A text that is
    refused is never kept."""

    if not isinstance(document, str):
        raise ValueError("Invalid or tampered mutation manifest document.")
    return _checked_manifest(document)


@lru_cache(maxsize=16)
def _checked_manifest(document: str) -> MutationManifest:
    try:
        if not document or len(document) > 65_536:
            raise ValueError
        payload = json.loads(document)
        root_keys = {
            "schema_version",
            "manifest_id",
            "decision_id",
            "source",
            "managed_values",
            "artwork_action",
            "library_root",
            "target_relative_path",
            "target_path",
            "backup_path",
            "staging_path",
            "operations",
            "requires_source_removal",
        }
        single_rewrite = (
            isinstance(payload, dict)
            and payload.get("schema_version") == _SINGLE_REWRITE_SCHEMA_VERSION
        )
        if single_rewrite:
            root_keys.add("artwork")
        if isinstance(payload, dict):
            root_keys.update(
                {
                    "companions",
                    "matching_pictures",
                    "retains_album_companions",
                    "folder_departures",
                    "playlist_edits",
                    "playlist_departures",
                    "playlist_bulk_undo",
                    "folder_rest",
                }
                & payload.keys()
            )
        root = _require_exact_dict(payload, root_keys)
        schema_version = _require_int(root["schema_version"])
        managed_keys = set(_MANAGED_TEXT_FIELDS)
        if schema_version == 2:
            managed_keys -= {"composer", "producer", "publisher"}
        else:
            if isinstance(root["managed_values"], dict) and "musicbrainz" in root["managed_values"]:
                # 0.7.50: present only when the write manages the MusicBrainz release identity.
                managed_keys.add("musicbrainz")
            for optional in (
                "involved_people",
                "exact_credits",
                "remove_copied_v1_comment",
                # 0.7.95 (ruling cl): only when an album write aligns the compilation frames.
                "album_frames",
                # 0.7.96 part B: only when a values row clears fields.
                "cleared",
                # 0.7.98 part A: only when a duplicate removal carries rating frames.
                "user_frames",
                # 0.8.36 part LM: only when the write gives the file several genres.
                "genres",
                "genre_format",
                "loudness_tags",
                "lyrics",
                "disc_title",
                "classical_tags",
                "sort_names",
                "song_artists",
                "keep_artist_list_version",
                "conductor",
                # 0.9.8: only when a write adds the orchestra or the soloists.
                "orchestra",
                "soloists",
                "inbox",
                "musical_tags",
                "tag_patch",
                "letter_run_id",
                # 0.8.61: only when a WAV write keeps its RIFF INFO list as it is, or stores
                # its texts as UTF-8.
                "riff_info",
                "riff_info_text",
                # 0.8.62: only when a Matroska write writes the Matroska names only.
                "matroska_ffmpeg_names",
            ):
                # 0.7.54: present only when a credits repair writes exact values; 0.7.57: only
                # when a write removes a frame copied from the ID3v1 comment.
                if isinstance(root["managed_values"], dict) and optional in root["managed_values"]:
                    managed_keys.add(optional)
        managed_payload = _require_exact_dict(root["managed_values"], managed_keys)
        for field in ("composer", "producer", "publisher"):
            managed_payload.setdefault(field, None)
        if "musicbrainz" in managed_payload:
            managed_payload["musicbrainz"] = MusicBrainzTags.from_document(
                managed_payload["musicbrainz"]
            )
        if "involved_people" in managed_payload:
            managed_payload["involved_people"] = InvolvedPeople.from_document(
                managed_payload["involved_people"]
            )
        if "exact_credits" in managed_payload:
            managed_payload["exact_credits"] = ExactCredits.from_document(
                managed_payload["exact_credits"]
            )
        if "remove_copied_v1_comment" in managed_payload and not isinstance(
            managed_payload["remove_copied_v1_comment"], str
        ):
            raise ValueError
        if "album_frames" in managed_payload:
            managed_payload["album_frames"] = AlbumFramePlan.from_document(
                managed_payload["album_frames"]
            )
        if "user_frames" in managed_payload:
            managed_payload["user_frames"] = UserFramePlan.from_document(
                managed_payload["user_frames"]
            )
        if "loudness_tags" in managed_payload:
            managed_payload["loudness_tags"] = LoudnessTags.from_document(
                managed_payload["loudness_tags"]
            )
        if "disc_title" in managed_payload:
            managed_payload["disc_title"] = DiscTitlePlan.from_document(
                managed_payload["disc_title"]
            )
        if "classical_tags" in managed_payload:
            managed_payload["classical_tags"] = ClassicalTags.from_document(
                managed_payload["classical_tags"]
            )
        if "conductor" in managed_payload:
            managed_payload["conductor"] = ConductorPlan.from_document(managed_payload["conductor"])
        for credit in ("orchestra", "soloists"):
            if credit in managed_payload:
                plan = CreditPlan.from_document(managed_payload[credit])
                if plan.role != credit:
                    raise ValueError
                managed_payload[credit] = plan
        if "song_artists" in managed_payload:
            managed_payload["song_artists"] = SongArtistPlan.from_document(
                managed_payload["song_artists"]
            )
        if "sort_names" in managed_payload:
            managed_payload["sort_names"] = SortNamePlan.from_document(
                managed_payload["sort_names"]
            )
        if "inbox" in managed_payload:
            managed_payload["inbox"] = InboxParts.from_document(managed_payload["inbox"])
        if "musical_tags" in managed_payload:
            managed_payload["musical_tags"] = MusicalTagValues.from_document(
                managed_payload["musical_tags"]
            )
        if "tag_patch" in managed_payload:
            managed_payload["tag_patch"] = TagPatch.from_document(managed_payload["tag_patch"])
        if "riff_info" in managed_payload and managed_payload["riff_info"] is not False:
            raise ValueError
        if "riff_info_text" in managed_payload and managed_payload["riff_info_text"] != "utf8":
            raise ValueError
        if (
            "matroska_ffmpeg_names" in managed_payload
            and managed_payload["matroska_ffmpeg_names"] is not False
        ):
            raise ValueError
        if "genres" in managed_payload:
            genres = managed_payload["genres"]
            if not isinstance(genres, list) or not isinstance(
                managed_payload.get("genre_format"), str
            ):
                raise ValueError
            managed_payload["genres"] = tuple(genres)
        elif "genre_format" in managed_payload:
            raise ValueError
        if "cleared" in managed_payload:
            cleared = managed_payload["cleared"]
            if (
                not isinstance(cleared, list)
                or not cleared
                or not all(isinstance(name, str) for name in cleared)
            ):
                raise ValueError
            managed_payload["cleared"] = tuple(cleared)
        expected_action: ArtworkAction = (
            "replace_front_cover" if single_rewrite else "preserve_existing"
        )
        if root["operations"] != list(_OPERATIONS) or root["artwork_action"] != expected_action:
            raise ValueError
        manifest = MutationManifest(
            schema_version=schema_version,
            manifest_id=_require_text(root["manifest_id"]),
            decision_id=_require_text(root["decision_id"]),
            source=_identity_from_document(root["source"], SourceIdentity),
            managed_values=ManagedID3Values(**managed_payload),
            artwork_action=expected_action,
            library_root=Path(_require_text(root["library_root"])),
            target_relative_path=PureWindowsPath(_require_text(root["target_relative_path"])),
            target_path=Path(_require_text(root["target_path"])),
            backup_path=Path(_require_text(root["backup_path"])),
            staging_path=Path(_require_text(root["staging_path"])),
            operations=_OPERATIONS,
            requires_source_removal=_require_bool(root["requires_source_removal"]),
            artwork=_artwork_from_document(root["artwork"]) if single_rewrite else None,
            companions=_companions_from_document(root.get("companions", [])),
            matching_pictures=matching_pictures_from_document(root.get("matching_pictures", [])),
            retains_album_companions=_require_bool(root.get("retains_album_companions", False)),
            folder_departures=companion_departures_from_document(root.get("folder_departures", [])),
            playlist_edits=_playlists_from_document(root.get("playlist_edits", [])),
            playlist_departures=companion_departures_from_document(
                root.get("playlist_departures", [])
            ),
            playlist_bulk_undo=_require_bool(root.get("playlist_bulk_undo", False)),
            folder_rest=(
                FolderRestRef.from_document(root["folder_rest"]) if "folder_rest" in root else None
            ),
        )
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid or tampered mutation manifest document.") from exc
    if serialize_mutation_manifest(manifest) != document:
        raise ValueError("Invalid or non-canonical mutation manifest document.")
    return manifest


# The managed text and position fields every manifest stores (``musicbrainz`` and, 0.7.54,
# ``involved_people`` and ``exact_credits``, 0.7.57 ``remove_copied_v1_comment`` are optional:
# present only when set, so every other manifest keeps its document and identity).
_MANAGED_TEXT_FIELDS: tuple[str, ...] = tuple(
    name
    for name in ManagedID3Values.__dataclass_fields__
    if name
    not in {
        "musicbrainz",
        "involved_people",
        "exact_credits",
        "remove_copied_v1_comment",
        "album_frames",
        "cleared",
        "user_frames",
        "genres",
        "genre_format",
        "loudness_tags",
        "lyrics",
        "disc_title",
        "classical_tags",
        "sort_names",
        "song_artists",
        "keep_artist_list_version",
        "conductor",
        "orchestra",
        "soloists",
        "inbox",
        "musical_tags",
        "tag_patch",
        "letter_run_id",
        "riff_info",
        "riff_info_text",
        "matroska_ffmpeg_names",
    }
)


def managed_values_document(values: ManagedID3Values, schema_version: int) -> dict[str, Any]:
    """The canonical ``managed_values`` of a manifest document and identity.

    ``musicbrainz`` (0.7.50) is present only when the write manages the MusicBrainz release
    identity, so the documents and identities of every other manifest (and of every manifest
    journaled before 0.7.50) are unchanged.
    """

    document: dict[str, Any] = {name: getattr(values, name) for name in _MANAGED_TEXT_FIELDS}
    if schema_version == 2:
        for field in ("composer", "producer", "publisher"):
            document.pop(field)
    if values.musicbrainz is not None:
        document["musicbrainz"] = values.musicbrainz.document()
    if values.involved_people is not None:
        document["involved_people"] = values.involved_people.document()
    if values.exact_credits is not None:
        document["exact_credits"] = values.exact_credits.document()
    if values.remove_copied_v1_comment is not None:
        document["remove_copied_v1_comment"] = values.remove_copied_v1_comment
    if values.album_frames is not None:
        # 0.7.95 (ruling cl): present only when set, so every other manifest keeps its identity.
        document["album_frames"] = values.album_frames.document()
    if values.cleared:
        # 0.7.96 part B: present only when set, so every other manifest keeps its identity.
        document["cleared"] = list(values.cleared)
    if values.user_frames is not None:
        # 0.7.98 part A: present only when set, so every other manifest keeps its identity.
        document["user_frames"] = values.user_frames.document()
    if values.genres is not None:
        # 0.8.36 part LM: several genres and their form, present only when set, so every
        # other manifest keeps its document and identity.
        document["genres"] = list(values.genres)
        document["genre_format"] = values.genre_format
    if values.loudness_tags is not None:
        document["loudness_tags"] = values.loudness_tags.document()
    if values.lyrics is not None:
        document["lyrics"] = values.lyrics
    if values.disc_title is not None:
        document["disc_title"] = values.disc_title.document()
    if values.classical_tags is not None:
        document["classical_tags"] = values.classical_tags.document()
    if values.sort_names is not None:
        document["sort_names"] = values.sort_names.document()
    if values.song_artists is not None:
        document["song_artists"] = values.song_artists.document()
    if values.keep_artist_list_version:
        document["keep_artist_list_version"] = True
    if values.conductor is not None:
        document["conductor"] = values.conductor.document()
    if values.orchestra is not None:
        document["orchestra"] = values.orchestra.document()
    if values.soloists is not None:
        document["soloists"] = values.soloists.document()
    if values.inbox is not None:
        document["inbox"] = values.inbox.document()
    if values.musical_tags is not None:
        document["musical_tags"] = values.musical_tags.document()
    if values.tag_patch is not None:
        document["tag_patch"] = values.tag_patch.document()
    if values.letter_run_id is not None:
        document["letter_run_id"] = values.letter_run_id
    if not values.riff_info:
        # 0.8.61: present only when a WAV write keeps its RIFF INFO list as it is.
        document["riff_info"] = False
    if values.riff_info_text != "windows_compatible":
        # 0.8.61: present only when a WAV write stores its RIFF INFO texts as UTF-8.
        document["riff_info_text"] = values.riff_info_text
    if not values.matroska_ffmpeg_names:
        # 0.8.62: present only when a Matroska write writes the Matroska names only.
        document["matroska_ffmpeg_names"] = False
    return document


def _calculate_manifest_id(
    *,
    schema_version: int,
    decision_id: str,
    source: SourceIdentity,
    managed_values: ManagedID3Values,
    library_root: Path,
    target_relative_path: PureWindowsPath,
    backup_root: Path,
    artwork: ManifestArtwork | None = None,
    bounded_staging_name: bool = False,
    companions: tuple[CompanionMove, ...] = (),
    matching_pictures: tuple[MatchingPicture, ...] = (),
    retains_album_companions: bool = False,
    folder_departures: tuple[CompanionFolderDeparture, ...] = (),
    playlist_edits: tuple[PlaylistEdit, ...] = (),
    playlist_departures: tuple[CompanionFolderDeparture, ...] = (),
    playlist_bulk_undo: bool = False,
    folder_rest: FolderRestRef | None = None,
) -> str:
    managed_document = managed_values_document(managed_values, schema_version)
    payload = {
        "schema_version": schema_version,
        "decision_id": decision_id,
        "source": {
            "path": _path_key(source.path),
            "size_bytes": source.size_bytes,
            "modified_time_ns": source.modified_time_ns,
            "sha256_hex": source.sha256_hex,
        },
        "managed_values": managed_document,
        "artwork_action": "preserve_existing",
        "library_root": _path_key(library_root),
        "target_relative_path": str(target_relative_path),
        "backup_root": _path_key(backup_root),
        "operations": _OPERATIONS,
    }
    if artwork is not None:
        # Only a schema 5 manifest carries a cover, so schema 2-4 identities never change.
        payload["artwork_action"] = "replace_front_cover"
        payload["artwork"] = _artwork_document(artwork)
    if bounded_staging_name:
        # 0.7.60: present only when the staged copy's name had to be shortened, so every other
        # manifest keeps its identity (its Review execution snapshot and backup slot), and a
        # decision whose over-long staged name failed before gets a new one.
        payload["staging_name"] = "bounded-v1"
    payload.update(
        _companion_scope_document(
            companions, retains_album_companions, folder_departures, matching_pictures
        )
    )
    payload.update(
        _playlist_scope_document(playlist_edits, playlist_departures, playlist_bulk_undo)
    )
    if folder_rest is not None:
        payload["folder_rest"] = folder_rest.document()
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()


def _path_identity_document(identity: PathIdentity) -> dict[str, object]:
    return {
        "path": str(identity.path),
        "size_bytes": identity.size_bytes,
        "modified_time_ns": identity.modified_time_ns,
        "sha256_hex": identity.sha256_hex,
    }


def _identity_from_document[T: PathIdentity](value: object, identity_type: type[T]) -> T:
    document = _require_exact_dict(value, {"path", "size_bytes", "modified_time_ns", "sha256_hex"})
    return identity_type(
        path=Path(_require_text(document["path"])),
        size_bytes=_require_int(document["size_bytes"]),
        modified_time_ns=_require_int(document["modified_time_ns"]),
        sha256_hex=_require_text(document["sha256_hex"]),
    )


def _companions_from_document(value: object) -> tuple[CompanionMove, ...]:
    if not isinstance(value, list) or len(value) > 32:
        raise ValueError("Invalid companion list.")
    moves = []
    for item in value:
        keys = {"source", "target_path", "shared_folder"}
        if isinstance(item, dict) and "copy" in item:
            keys.add("copy")
        fields = _require_exact_dict(item, keys)
        moves.append(
            CompanionMove(
                _identity_from_document(fields["source"], PathIdentity),
                Path(_require_text(fields["target_path"])),
                _require_bool(fields["shared_folder"]),
                _require_bool(fields.get("copy", False)),
            )
        )
    return tuple(moves)


def _playlists_from_document(value: object) -> tuple[PlaylistEdit, ...]:
    from beatneat.application.playlist_file_updates import MAX_PLAYLIST_EDITS, PlaylistEdit

    if not isinstance(value, list) or len(value) > MAX_PLAYLIST_EDITS:
        raise ValueError("Invalid playlist scope in the manifest.")
    return tuple(PlaylistEdit.from_document(item) for item in value)


def _playlist_scope_document(
    edits: tuple[PlaylistEdit, ...],
    departures: tuple[CompanionFolderDeparture, ...],
    bulk_undo: bool,
) -> dict[str, object]:
    document: dict[str, object] = {}
    if edits:
        document["playlist_edits"] = [edit.document() for edit in edits]
    if departures:
        document["playlist_departures"] = [departure.document() for departure in departures]
    if bulk_undo:
        document["playlist_bulk_undo"] = True
    return document


def _validate_playlist_edits(manifest: MutationManifest) -> None:
    from beatneat.application.playlist_file_updates import MAX_PLAYLIST_EDITS
    from beatneat.domain.playlist_files import playlist_path_key

    paths = [_path_key(edit.path) for edit in manifest.playlist_edits]
    departures = manifest.playlist_departures
    changes = {manifest.source.path: manifest.target_path}
    for departure in departures:
        old, new = departure.source.path, departure.target_path
        if (
            old in changes
            or _path_key(old) == _path_key(new)
            or not new.is_absolute()
            or not _is_canonical_absolute(new)
            or old.suffix.casefold() != new.suffix.casefold()
        ):
            raise ValueError("A playlist departure must have a distinct exact audio move.")
        changes[old] = new
    # 0.9.9: only a change whose source an entry names can match it, so look those up (as a
    # Rename's plan does) and check each library folder once.
    moves: dict[str, list[tuple[Path, Path]]] = {}
    for old, new in changes.items():
        moves.setdefault(playlist_path_key(old), []).append((old, new))
    roots = {edit.library_root for edit in manifest.playlist_edits}
    if (
        not manifest.requires_source_removal
        or len(paths) > MAX_PLAYLIST_EDITS
        or len(departures) > 255
        or type(manifest.playlist_bulk_undo) is not bool
        or (departures and (not manifest.playlist_edits or not manifest.playlist_bulk_undo))
        or sorted(set(paths)) != paths
        or len(json.dumps(serialize_mutation_manifest(manifest), ensure_ascii=True)) > 32_768
        or any(_paths_overlap(root, manifest.backup_path.parent.parent) for root in roots)
        or any(
            not any(
                edit.matches_change(entry, old, new)
                for old, new in moves.get(edit.source_key(entry) or "", ())
            )
            for edit in manifest.playlist_edits
            for entry in edit.entries
        )
    ):
        raise ValueError(
            "Playlist edits must match the reviewed move and fit its durable manifest."
        )


def companion_departures_from_document(value: object) -> tuple[CompanionFolderDeparture, ...]:
    if not isinstance(value, list) or len(value) > 255:
        raise ValueError("Invalid companion folder owner list.")
    departures = []
    for item in value:
        fields = _require_exact_dict(item, {"source", "target_path"})
        departures.append(
            CompanionFolderDeparture(
                _identity_from_document(fields["source"], SourceIdentity),
                Path(_require_text(fields["target_path"])),
            )
        )
    return tuple(departures)


def _companion_scope_document(
    companions: tuple[CompanionMove, ...],
    retains_album_companions: bool,
    folder_departures: tuple[CompanionFolderDeparture, ...],
    matching_pictures: tuple[MatchingPicture, ...],
) -> dict[str, object]:
    document: dict[str, object] = {}
    if companions:
        document["companions"] = [move.document() for move in companions]
    if matching_pictures:
        document["matching_pictures"] = [picture.document() for picture in matching_pictures]
    if retains_album_companions:
        document["retains_album_companions"] = True
    if folder_departures:
        document["folder_departures"] = [departure.document() for departure in folder_departures]
    return document


def _validate_companions(manifest: MutationManifest) -> None:
    from beatneat.application.companion_files import (
        TRACK_COMPANION_SUFFIXES,
        is_album_companion,
        is_copyable_album_image,
    )

    if (
        not manifest.requires_source_removal
        or len(manifest.companions) + len(manifest.matching_pictures) > 32
    ):
        raise ValueError("Companions require an exact path change and a bounded manifest.")
    source, target = manifest.source.path, manifest.target_path
    has_shared = bool(manifest.matching_pictures) or any(
        move.shared_folder and not move.copy for move in manifest.companions
    )
    has_copies = any(move.copy for move in manifest.companions)
    if has_copies and (has_shared or not manifest.retains_album_companions):
        raise ValueError("A shared image copy requires audio to remain in the original folder.")
    if (manifest.retains_album_companions and (has_shared or source.parent == target.parent)) or (
        manifest.folder_departures and (not has_shared or len(manifest.folder_departures) > 255)
    ):
        raise ValueError("Invalid scope for shared album companions.")
    occupied = {_path_key(path) for path in (source, target, manifest.staging_path)}
    for picture in manifest.matching_pictures:
        old, new = picture.source.path, picture.destination.path
        if (
            old.parent != source.parent
            or new.parent != target.parent
            or any(_path_key(path) in occupied for path in (old, new))
        ):
            raise ValueError("Matching pictures must belong to the reviewed folders.")
        occupied.update((_path_key(old), _path_key(new)))
    for move in manifest.companions:
        old, new = move.source.path, move.target_path
        expected = (
            target.parent / old.name if move.shared_folder else target.with_suffix(old.suffix)
        )
        if (
            not isinstance(move.shared_folder, bool)
            or type(move.copy) is not bool
            or (move.copy and (not move.shared_folder or not is_copyable_album_image(old)))
            or old.parent != source.parent
            or new != expected
            or not windows_segment_is_safe(new.name, file_name=True)
            or is_album_companion(old) != move.shared_folder
            or old.suffix.casefold() not in TRACK_COMPANION_SUFFIXES
            or (
                not move.shared_folder
                and _path_key(old.with_suffix("")) != _path_key(source.with_suffix(""))
            )
            or any(_path_key(path) in occupied for path in (old, new))
            or _path_key(old) == _path_key(new)
        ):
            raise ValueError("Companion paths do not correspond to the reviewed audio move.")
        occupied.update((_path_key(old), _path_key(new)))
    for departure in manifest.folder_departures:
        old, new = departure.source.path, departure.target_path
        if (
            old.parent != source.parent
            or new.parent != target.parent
            or not _is_canonical_absolute(new)
            or new.suffix.casefold() != old.suffix.casefold()
            or any(_path_key(path) in occupied for path in (old, new))
        ):
            raise ValueError("A companion folder owner is outside the reviewed move.")
        occupied.update((_path_key(old), _path_key(new)))


def _artwork_document(artwork: ManifestArtwork) -> dict[str, object]:
    return {
        "payload_sha256": artwork.payload_sha256,
        "byte_count": artwork.byte_count,
        "mime_type": artwork.mime_type,
        "description": artwork.description,
        "provenance": artwork.provenance.document(),
    }


def _artwork_from_document(value: object) -> ManifestArtwork:
    from beatneat.application.artwork_mutation import ArtworkProvenance

    document = _require_exact_dict(
        value, {"payload_sha256", "byte_count", "mime_type", "description", "provenance"}
    )
    keys = {field.name for field in fields(ArtworkProvenance)}
    raw = document["provenance"]
    if isinstance(raw, dict) and "selection_reason" not in raw:
        keys -= {"selection_reason", "release_id"}
    provenance = _require_exact_dict(raw, keys)
    return ManifestArtwork(
        payload_sha256=_require_text(document["payload_sha256"]),
        byte_count=_require_int(document["byte_count"]),
        mime_type=_require_text(document["mime_type"]),
        description=_require_text(document["description"]),
        provenance=ArtworkProvenance(**provenance),
    )


def _require_exact_dict(value: object, keys: set[str]) -> dict[str, Any]:
    if (
        not isinstance(value, dict)
        or set(value) != keys
        or any(not isinstance(key, str) for key in value)
    ):
        raise ValueError
    return cast(dict[str, Any], value)


def _require_text(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError
    return value


def _require_int(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError
    return value


def _require_bool(value: object) -> bool:
    if not isinstance(value, bool):
        raise ValueError
    return value


def _validate_decision_id(value: object) -> None:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or "\x00" in value
        or len(value) > 200
    ):
        raise ValueError("Decision identity must be bounded non-blank text.")


def _validate_absolute_path(label: str, path: object) -> None:
    if not isinstance(path, Path) or not path.is_absolute() or not _is_canonical_absolute(path):
        raise ValueError(f"{label} must be a canonical absolute Path.")


def _validate_target_relative_path(path: object, source_relative: Path | None = None) -> None:
    """Refuse a target that is unsafe or over the limit (``ValueError``).

    A part the write keeps from the source's current path (a folder at the same place, or the
    file name itself) is judged on safety (``domain/naming.windows_segment_is_safe``: no
    forbidden character, reserved name, trailing dot or space, empty or over-long part, and no
    leading dot on the file name), never on equality with the renderer's spelling (0.8.x,
    unreleased): a kept "09 F__k That.mp3" is safe although the renderer collapses "__". A part
    the write creates must be in the renderer's canonical spelling, as before; a folder may
    differ from it in the composition of its accents alone (0.9.2). The whole path is
    at most 240 UTF-16 units (a character outside the BMP counts two, as the renderer counts).
    """

    if not isinstance(path, PureWindowsPath):
        raise TypeError("Target relative path must be a PureWindowsPath.")
    if path.is_absolute() or path.drive or path.root or ".." in path.parts:
        raise ValueError("Target path must be relative and traversal-free.")
    if not is_supported_media_path(path.name):
        raise ValueError("Target filename must use a supported media extension.")
    if source_relative is not None and literal_backslash_reason(source_relative):
        split_source = PureWindowsPath(*source_relative.parts)
        if path.parts in (split_source.parts, with_visible_filename(split_source).parts):
            raise ValueError(LITERAL_BACKSLASH_PATH_MESSAGE)
    kept_folders = () if source_relative is None else tuple(source_relative.parts[:-1])
    kept_name = None if source_relative is None else source_relative.name
    last = len(path.parts) - 1
    for index, part in enumerate(path.parts):
        kept = (
            part == kept_name
            if index == last
            else index < len(kept_folders) and kept_folders[index] == part
        )
        if kept:
            if not windows_segment_is_safe(part, file_name=index == last):
                raise ValueError("Target must be a safe Windows path.")
            continue
        try:
            canonical = sanitize_windows_segment(part)
        except NamingError as exc:
            raise ValueError("Target must be a safe Windows path.") from exc
        # 0.7.27: the target file name never starts with "." (a hidden file on the NAS and to
        # Plex: ".38 Special - Hold On Loosely.mp3"). A folder is judged without that rule:
        # every rendered folder is already visible.
        expected = part if index == last else visible_path_component(part)
        # 0.9.2: a song joins its album's folder as that is spelled on disk, which can be
        # decomposed ("A" and a ring) where the renderer composes.
        joined = index != last and folder_key((part,)) == folder_key((canonical,))
        if canonical != expected and not (
            joined and windows_segment_is_safe(part, file_name=False)
        ):
            raise ValueError("Target must be a safe Windows path.")
    if utf16_length(str(path)) > _MAX_TARGET_RELATIVE_LENGTH:
        raise ValueError("Target must be a safe Windows path.")


# The longest target path below the library root, in UTF-16 units (domain/naming).
_MAX_TARGET_RELATIVE_LENGTH = 240


def _source_relative(source: Path, library_root: Path) -> Path | None:
    """The source's current path below the library root (``None`` when it cannot be told)."""

    try:
        return source.relative_to(library_root)
    except ValueError:
        return None


def _path_key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def _is_canonical_absolute(path: Path) -> bool:
    return os.path.normcase(os.fspath(path)) == _path_key(path)


def _is_within(child: Path, parent: Path) -> bool:
    child_key = _path_key(child)
    parent_key = _path_key(parent)
    try:
        return os.path.commonpath((child_key, parent_key)) == parent_key
    except ValueError:
        return False


def _paths_overlap(first: Path, second: Path) -> bool:
    return _is_within(first, second) or _is_within(second, first)


def require_backup_outside_library(library_root: Path, backup_root: Path) -> None:
    """Refuse overlap in the supplied spellings, with no filesystem lookup."""

    if _paths_overlap(library_root, backup_root):
        raise ValueError("Backup root must be outside the selected library root.")
