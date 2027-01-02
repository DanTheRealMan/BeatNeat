"""Verified staged rewrites for lossless containers carrying an embedded ID3 tag."""

from __future__ import annotations

import hashlib
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from os import PathLike
from pathlib import Path
from typing import Any, BinaryIO

from mutagen import MutagenError

from beatneat.audio import tag_preservation
from beatneat.audio.album_frames import id3_album_frames_written
from beatneat.audio.formats import MediaBackend, StructureAudit, StructureFinding
from beatneat.audio.id3_reader import (
    EMPTY_ID3_METADATA,
    EMPTY_TECHNICAL_METADATA,
    EmbeddedArtworkPreview,
    ID3Metadata,
    InspectionResult,
    TechnicalMetadata,
    _front_cover_from_tags,
    _metadata_from_tags,
    compilation_flag,
)
from beatneat.audio.id3_writer import (
    MAX_REHEARSED_TAG_BYTES,
    EmbeddedArtwork,
    ID3WriteError,
    ManagedID3Values,
    _join_managed_musicbrainz_values,
    _replace_front_cover,
    _replace_managed_frames,
    _safe_output_version,
    _stored_involved_people_of,
    _verify_stored_involved_people,
    discard_partial_copy,
    file_system_error,
    keep_empty_text_frames,
    keep_unparsed_frames,
    staging_os_error,
    store_values_exactly,
    verify_id3_front_cover,
)
from beatneat.audio.release_identity import musicbrainz_values_written
from beatneat.audio.tag_support import (
    portable_cover_required,
    require_managed_values,
    require_staging_paths,
    validate_preview_limit,
)
from beatneat.audio.user_frames import id3_user_frames_written
from beatneat.media_reads import read_slot


@dataclass(frozen=True, slots=True)
class EmbeddedID3Region:
    """Physical ID3 extent and the fixed header prefix excluded from the audio digest."""

    digest_start: int
    tag_start: int
    tag_end: int
    tag_offset: int
    tag_size: int
    bytes_read: int


def _native_technical(info: Any) -> TechnicalMetadata:
    return TechnicalMetadata(
        duration_seconds=float(info.length),
        bitrate=int(info.bitrate),
        sample_rate=int(info.sample_rate),
        channels=int(info.channels),
    )


# The frames a BPM, key or mood text can be in (``musical_tags._snapshot_field``).
_MUSICAL_FRAME_IDS = (b"TBPM", b"TKEY", b"TMOO", b"TXXX", b"PRIV")
_MUSICAL_FIELDS = {"TBPM": "bpm", "TKEY": "initial_key", "TMOO": "mood"}


def _musical_tag_values(raw: bytes, tags: Any) -> dict[str, tuple[str, ...]]:
    """0.9.7: the BPM, key and mood texts of the ID3 tag ``raw`` the inspection read and parsed
    (``tags``), as ``read_musical_tags`` gives them for the file (``tag_preservation.capture``):
    from the parsed frames when they are plain, else from a snapshot of ``raw`` (no new read)."""

    if not raw or not any(frame in raw for frame in _MUSICAL_FRAME_IDS):
        return {}
    plain = _plain_musical_frames(raw, tags)
    if plain is not None:
        return plain
    from beatneat.audio.musical_tags import read_musical_tags

    snapshot = tag_preservation.capture_id3_tag_bytes(raw)
    return read_musical_tags(Path(), snapshot, include_mood=True)


def _plain_musical_frames(raw: bytes, tags: Any) -> dict[str, tuple[str, ...]] | None:
    """The texts of the parsed frames, or None when the snapshot must decide: an ID3v2.2 tag
    (the snapshot keeps its frames untranslated), frames the parser kept raw, a private frame,
    or a musical frame ID in the bytes that was not parsed (unreadable)."""

    version = getattr(tags, "version", None)
    if tags is None or not version or tuple(version)[:2] < (2, 3):
        return None
    if getattr(tags, "unknown_frames", None) or b"PRIV" in raw:
        return None
    frames = list(tags.values())
    parsed = {str(frame.FrameID) for frame in frames}
    if any(
        name.encode() in raw and name not in parsed for name in ("TBPM", "TKEY", "TMOO", "TXXX")
    ):
        return None
    found: dict[str, list[str]] = {}
    for frame in frames:
        frame_id = str(frame.FrameID)
        field = _MUSICAL_FIELDS.get(frame_id)
        if field is None and frame_id == "TXXX" and str(frame.desc).casefold() == "mood":
            field = "mood"
        if field is not None:
            found.setdefault(field, []).extend([str(text) for text in frame.text] or [""])
    return {field: tuple(values) for field, values in found.items()}


class EmbeddedID3Backend:
    """One native layout and loader, with the shared ID3 field and preservation rules."""

    def __init__(
        self,
        label: str,
        suffix: str,
        load: Callable[..., Any],
        layout: Callable[[BinaryIO, int], EmbeddedID3Region],
        technical: Callable[[Any], TechnicalMetadata] = _native_technical,
    ) -> None:
        self.label = label
        self.suffix = suffix
        self.load = load
        self.layout = layout
        self.technical = technical

    def backend(self) -> MediaBackend:
        return MediaBackend(
            inspect=self.inspect,
            read_front_cover=self.read_front_cover,
            read_compilation_flag=self.read_compilation_flag,
            stage_metadata_copy=self.stage_metadata_copy,
            replace_artwork_in_staged_copy=self.replace_artwork_in_staged_copy,
            audio_payload_digest=self.audio_payload_digest,
            audit_structure=self.audit_structure,
            require_writable=self.require_writable,
            read_embedded_id3_tag=self.read_raw_tag,
            embedded_id3=self,
        )

    def read_raw_tag(self, path: Path) -> bytes:
        with path.open("rb") as stream:
            region = self.layout(stream, path.stat().st_size)
            if region.tag_size == 0:
                return b""
            if region.tag_size > MAX_REHEARSED_TAG_BYTES:
                raise ValueError(f"The {self.label} ID3 tag is too large to check safely.")
            stream.seek(region.tag_offset)
            data = stream.read(region.tag_size)
        if len(data) != region.tag_size or len(data) < 10 or not data.startswith(b"ID3"):
            raise ValueError(f"The embedded {self.label} ID3 tag is incomplete.")
        if any(byte & 0x80 for byte in data[6:10]):
            raise ValueError(f"The embedded {self.label} ID3 tag size is invalid.")
        size = sum(byte << shift for byte, shift in zip(data[6:10], (21, 14, 7, 0), strict=True))
        end = 10 + size + (10 if data[3] == 4 and data[5] & 0x10 else 0)
        if end > len(data) or any(memoryview(data)[end:]):
            raise ValueError(f"The embedded {self.label} ID3 tag has unverified trailing data.")
        return data

    def inspect(self, path: str | PathLike[str]) -> InspectionResult:
        from beatneat.audio.tag_editor import read_native_custom_text

        try:
            raw = self.read_raw_tag(Path(path))
            audio = self.load(path, load_v1=False)
            tags, info = audio.tags, audio.info
            return InspectionResult(
                status="ok" if tags else "no_tags",
                metadata=EMPTY_ID3_METADATA if tags is None else _metadata_from_tags(tags),
                technical=self.technical(info),
                custom_tag_values=read_native_custom_text("id3", tags),
                musical_tag_values=_musical_tag_values(raw, tags),
            )
        except (ID3WriteError, MutagenError, OSError, TypeError, ValueError, OverflowError) as exc:
            return InspectionResult(
                status="error",
                metadata=EMPTY_ID3_METADATA,
                technical=EMPTY_TECHNICAL_METADATA,
                error_message=str(exc) or f"The {self.label} file could not be read.",
            )

    def read_front_cover(
        self, path: str | PathLike[str], *, maximum_bytes: int = 25_000_000
    ) -> EmbeddedArtworkPreview | None:
        validate_preview_limit(maximum_bytes)
        self.read_raw_tag(Path(path))
        tags = self.load(path, load_v1=False).tags
        return None if tags is None else _front_cover_from_tags(tags, maximum_bytes=maximum_bytes)

    def read_compilation_flag(self, path: str | PathLike[str]) -> bool:
        self.read_raw_tag(Path(path))
        tags = self.load(path, load_v1=False).tags
        return tags is not None and compilation_flag(tags)

    def audit_structure(self, stream: BinaryIO, size: int) -> StructureAudit:
        try:
            region = self.layout(stream, size)
            return StructureAudit(frames_confirmed=1, bytes_read=region.bytes_read)
        except (ID3WriteError, ValueError) as exc:
            code = f"{self.suffix.removeprefix('.')}_structure_invalid"
            return StructureAudit(findings=(StructureFinding(code, "fail", str(exc)),))

    def require_writable(self, path: Path) -> None:
        try:
            raw = self.read_raw_tag(path)
            audio = self.load(path, translate=False, load_v1=False)
            if raw and audio.tags is None:
                raise ValueError("The existing ID3 tag could not be read safely.")
        except (MutagenError, TypeError, ValueError, OverflowError) as exc:
            raise ID3WriteError(f"The {self.label} structure could not be verified: {exc}") from exc

    @read_slot()
    def audio_payload_digest(self, path: Path) -> bytes:
        try:
            digest = hashlib.sha256(self.label.encode("ascii"))
            file_size = path.stat().st_size
            with path.open("rb") as stream:
                region = self.layout(stream, file_size)
                for start, end in (
                    (region.digest_start, region.tag_start),
                    (region.tag_end, file_size),
                ):
                    stream.seek(start)
                    remaining = end - start
                    while remaining:
                        block = stream.read(min(remaining, 1024 * 1024))
                        if not block:
                            raise ValueError("The container ended during verification.")
                        digest.update(block)
                        remaining -= len(block)
            return digest.digest()
        except (OSError, ValueError) as exc:
            raise ID3WriteError(
                f"The {self.label} audio payload could not be verified: {exc}"
            ) from exc

    def stage_metadata_copy(
        self, source: Path, destination: Path, values: ManagedID3Values
    ) -> Path:
        if values.planned_sorts is not None:
            raise ID3WriteError(f"Sort names are not supported for {self.label}.")
        require_staging_paths(source, destination)
        created = False
        try:
            original = self.audio_payload_digest(source)
            inspected = self.inspect(source)
            if inspected.status == "error":
                raise ID3WriteError(
                    inspected.error_message or f"The {self.label} source is invalid."
                )
            scope = tag_preservation.metadata_scope(values, inspected.metadata)
            before = tag_preservation.PreservationCheck.start(source, self.suffix, scope)
            with read_slot(), source.open("rb") as reader, destination.open("xb") as writer:
                created = True
                shutil.copyfileobj(reader, writer)
            shutil.copystat(source, destination)
            tags = self.writable_tag(destination, scope)
            previous_people = _stored_involved_people_of(tags)
            _replace_managed_frames(tags, values)
            self.save_tag(tags, destination, values)
            self.after_tag_saved(destination, scope, values, inspected.metadata)
            reloaded = self.load(destination, translate=False, load_v1=False).tags
            self.verify_metadata(destination, reloaded, previous_people, values)
            self.verify_payload(destination, original)
            before.finish(destination, self.label)
        except Exception as exc:
            if created:
                discard_partial_copy(destination)
            if isinstance(exc, ID3WriteError):
                raise
            if (os_error := file_system_error(exc)) is not None:
                raise staging_os_error(os_error, self.label) from exc
            raise ID3WriteError(f"The staged {self.label} tags could not be verified.") from exc
        return destination

    def replace_artwork_in_staged_copy(self, path: Path, artwork: EmbeddedArtwork) -> Path:
        portable_cover_required(artwork.mime_type, self.label)
        try:
            original = self.audio_payload_digest(path)
            scope = tag_preservation.cover_scope()
            before = tag_preservation.PreservationCheck.start(path, self.suffix, scope)
            tags = self.writable_tag(path, scope)
            _replace_front_cover(tags, artwork)
            self.save_tag(tags, path, None)
            self.verify_payload(path, original)
            verify_id3_front_cover(self.load(path, load_v1=False).tags, artwork)
            before.finish(path, self.label)
        except Exception as exc:
            if isinstance(exc, ID3WriteError):
                raise
            raise ID3WriteError(f"The staged {self.label} artwork could not be verified.") from exc
        return path

    def after_tag_saved(
        self,
        path: Path,
        scope: tag_preservation.WriteScope,
        values: ManagedID3Values,
        before: ID3Metadata,
    ) -> None:
        """A container's own copy of the written fields (WAV's RIFF INFO list); none here.
        ``before`` is the source's values as the Library reads them."""

    def writable_tag(self, path: Path, scope: tag_preservation.WriteScope) -> Any:
        raw = self.read_raw_tag(path)
        audio = self.load(path, translate=False, load_v1=False)
        if audio.tags is None:
            if raw:
                raise ID3WriteError(f"The {self.label} ID3 tag could not be read for preservation.")
            audio.add_tags()
        keep_unparsed_frames(audio.tags, raw, scope)
        keep_empty_text_frames(audio.tags, raw, scope)
        return audio.tags

    @staticmethod
    def save_tag(tags: Any, path: Path, values: ManagedID3Values | None) -> None:
        version = _safe_output_version(tags)
        if version == 3 and values is not None and values.musicbrainz is not None:
            _join_managed_musicbrainz_values(tags, values.musicbrainz)
        store_values_exactly(tags, version)
        tags.save(path, v2_version=version, v23_sep=None)

    def verify_metadata(
        self, path: Path, tags: Any, previous_people: Any, values: ManagedID3Values
    ) -> None:
        result = self.inspect(path)
        if result.status == "error" or tags is None:
            raise ID3WriteError(f"The staged {self.label} tag could not be read.")
        if values.tag_patch is not None:
            from beatneat.audio.tag_editor import require_tag_patch_written

            require_tag_patch_written(path, values.tag_patch, suffix=self.suffix)
            return
        require_managed_values(result.metadata, values, self.label)
        if values.musicbrainz is not None and not musicbrainz_values_written(
            tags, values.musicbrainz
        ):
            raise ID3WriteError(f"The staged {self.label} identifiers could not be verified.")
        if values.album_frames is not None and not id3_album_frames_written(
            tags, values.album_frames
        ):
            raise ID3WriteError(f"The staged {self.label} album frames could not be verified.")
        if values.user_frames is not None and not id3_user_frames_written(tags, values.user_frames):
            raise ID3WriteError(f"The staged {self.label} user tags could not be verified.")
        _verify_stored_involved_people(_stored_involved_people_of(tags), previous_people, values)
        tag_preservation.require_exact_credits(
            path, self.suffix, values.exact_credits, label=self.label
        )

    def verify_payload(self, path: Path, original: bytes) -> None:
        if self.audio_payload_digest(path) != original:
            raise ID3WriteError(f"The staged {self.label} copy changed bytes outside the ID3 tag.")
