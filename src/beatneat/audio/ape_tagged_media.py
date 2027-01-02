"""Verified staged rewrites for audio containers with an APEv2 trailer."""

from __future__ import annotations

import hashlib
import shutil
import struct
from collections.abc import Callable
from dataclasses import dataclass
from os import PathLike, fstat
from pathlib import Path
from typing import Any, BinaryIO, cast

from mutagen import MutagenError
from mutagen.apev2 import BINARY, APEValue

from beatneat.audio import tag_preservation
from beatneat.audio.ape_media import (
    _COMPILATION,
    _FRONT_COVER,
    ApeLayout,
    ApeStructureError,
    _apply_managed_values,
    _cover_items,
    _front_cover_items,
    _metadata,
    _positive_float,
    _positive_int,
    _save_keeping_id3v1,
    _split_cover,
    _texts,
    read_ape_layout,
)
from beatneat.audio.formats import MediaBackend, StructureAudit, StructureFinding
from beatneat.audio.id3_reader import (
    EMPTY_ID3_METADATA,
    EMPTY_TECHNICAL_METADATA,
    EmbeddedArtworkPreview,
    InspectionResult,
    TechnicalMetadata,
)
from beatneat.audio.id3_writer import (
    MAX_REHEARSED_TAG_BYTES,
    EmbeddedArtwork,
    ID3WriteError,
    ManagedID3Values,
    discard_partial_copy,
    file_system_error,
    staging_os_error,
)
from beatneat.audio.tag_support import (
    portable_cover_required,
    require_managed_values,
    require_musicbrainz_values,
    require_staging_paths,
    validate_preview_limit,
    verified_image_type,
)
from beatneat.media_reads import read_slot


@dataclass(frozen=True, slots=True)
class PacketStructure:
    frames_confirmed: int
    bytes_read: int
    read_only_reason: str | None = None


@dataclass(frozen=True, slots=True)
class ApeTaggedBackend:
    label: str
    suffix: str
    load_audio: Callable[[str | PathLike[str]], Any]
    validate_audio: Callable[[BinaryIO, ApeLayout], PacketStructure]
    inspect_audio: Callable[[BinaryIO, ApeLayout], PacketStructure] | None = None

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
            ape_tagged=self,
        )

    def _layout(
        self, stream: BinaryIO, size: int, *, inspecting: bool = False
    ) -> tuple[ApeLayout, PacketStructure]:
        layout = read_ape_layout(stream, size)
        if (
            layout.audio_start > MAX_REHEARSED_TAG_BYTES
            or size - layout.audio_end - len(layout.id3v1) > MAX_REHEARSED_TAG_BYTES
        ):
            raise ApeStructureError("An existing tag exceeds the supported size limit.")
        validator = self.inspect_audio if inspecting and self.inspect_audio else self.validate_audio
        return layout, validator(stream, layout)

    def _load(self, path: str | PathLike[str]) -> Any:
        with Path(path).open("rb") as stream:
            self._layout(stream, fstat(stream.fileno()).st_size, inspecting=True)
        return self.load_audio(path)

    def inspect(self, path: str | PathLike[str]) -> InspectionResult:
        from beatneat.audio.tag_editor import read_native_custom_text

        try:
            audio = self._load(path)
            info = audio.info
            length = _positive_float(info.length)
            bitrate = int(Path(path).stat().st_size * 8 / length) if length else None
            return InspectionResult(
                status="ok" if audio.tags else "no_tags",
                metadata=_metadata(audio.tags),
                technical=TechnicalMetadata(
                    duration_seconds=length,
                    bitrate=bitrate,
                    sample_rate=_positive_int(info.sample_rate),
                    channels=_positive_int(info.channels),
                ),
                custom_tag_values=read_native_custom_text("apev2", audio.tags),
            )
        except (OSError, MutagenError, ValueError, TypeError, IndexError, struct.error) as exc:
            return InspectionResult(
                status="error",
                metadata=EMPTY_ID3_METADATA,
                technical=EMPTY_TECHNICAL_METADATA,
                error_message=f"{self.label}: {exc}",
            )

    def read_front_cover(
        self, path: str | PathLike[str], *, maximum_bytes: int = 25_000_000
    ) -> EmbeddedArtworkPreview | None:
        validate_preview_limit(maximum_bytes)
        covers = _cover_items(self._load(path).tags)
        if not covers:
            return None
        value = next(
            (item for key, item in covers if key.casefold() == _FRONT_COVER.casefold()),
            covers[0][1],
        )
        desc, data = _split_cover(value)
        mime = verified_image_type(data, None, maximum_bytes=maximum_bytes)
        name = desc.rsplit(".", 1)[0].strip() if desc else ""
        return EmbeddedArtworkPreview(
            data=data, mime_type=mime, description=name or "Embedded cover"
        )

    def read_compilation_flag(self, path: str | PathLike[str]) -> bool:
        tags = self._load(path).tags
        return any(value.casefold() in {"1", "true", "yes"} for value in _texts(tags, _COMPILATION))

    def audit_structure(self, stream: BinaryIO, size: int) -> StructureAudit:
        try:
            _layout, structure = self._layout(stream, size)
        except (OSError, ValueError, struct.error) as exc:
            return StructureAudit(
                (StructureFinding("ape_tagged_container_invalid", "fail", f"{self.label}: {exc}"),)
            )
        findings = (
            (
                StructureFinding(
                    "ape_tagged_container_boundary_unverified",
                    "attention",
                    structure.read_only_reason,
                ),
            )
            if structure.read_only_reason
            else ()
        )
        return StructureAudit(
            findings=findings,
            frames_confirmed=structure.frames_confirmed,
            bytes_read=structure.bytes_read + 170,
        )

    def _require_mutable(self, structure: PacketStructure) -> None:
        if structure.read_only_reason:
            raise ID3WriteError(structure.read_only_reason)

    def require_writable(self, path: Path) -> None:
        try:
            with path.open("rb") as stream:
                _layout, structure = self._layout(stream, fstat(stream.fileno()).st_size)
            self._require_mutable(structure)
            self.load_audio(path)
        except (OSError, MutagenError, ValueError, TypeError, IndexError, struct.error) as exc:
            raise ID3WriteError(f"The {self.label} structure could not be verified: {exc}") from exc

    @read_slot()
    def _digests(self, path: Path, *, for_write: bool) -> tuple[bytes, bytes, bytes]:
        try:
            with path.open("rb") as stream:
                layout, structure = self._layout(stream, fstat(stream.fileno()).st_size)
                if for_write:
                    self._require_mutable(structure)
                stream.seek(0)
                prefix = _digest_range(stream, layout.audio_start)
                audio = _digest_range(stream, layout.audio_end - layout.audio_start)
                return audio, prefix, layout.id3v1
        except (OSError, ValueError, struct.error) as exc:
            raise ID3WriteError(f"The {self.label} audio could not be verified: {exc}") from exc

    def audio_payload_digest(self, path: Path) -> bytes:
        return self._digests(path, for_write=False)[0]

    def _verify_audio(self, path: Path, expected: tuple[bytes, bytes, bytes]) -> None:
        if self._digests(path, for_write=True) != expected:
            raise ID3WriteError(f"The staged {self.label} copy changed audio data or legacy tags.")

    def stage_metadata_copy(self, source: Path, dest: Path, values: ManagedID3Values) -> Path:
        if values.planned_sorts is not None:
            raise ID3WriteError(f"Sort names are not supported for {self.label}.")
        require_staging_paths(source, dest)
        created = False
        try:
            expected = self._digests(source, for_write=True)
            before = self.load_audio(source)
            preservation = tag_preservation.PreservationCheck.start(
                source, self.suffix, tag_preservation.metadata_scope(values, _metadata(before.tags))
            )
            with read_slot(), source.open("rb") as stream, dest.open("xb") as output:
                created = True
                shutil.copyfileobj(stream, output)
            audio = self.load_audio(dest)
            if audio.tags is None:
                audio.add_tags()
            _apply_managed_values(audio.tags, values)
            _save_keeping_id3v1(audio, dest)
            self._verify_audio(dest, expected)
            tags = self.load_audio(dest).tags
            if values.tag_patch is not None:
                from beatneat.audio.tag_editor import require_tag_patch_written

                require_tag_patch_written(dest, values.tag_patch, suffix=self.suffix)
            else:
                require_managed_values(_metadata(tags), values, self.label)
            require_musicbrainz_values(tags, values, self.label)
            tag_preservation.require_exact_credits(
                dest, self.suffix, values.exact_credits, label=self.label
            )
            preservation.finish(dest, self.label)
        except Exception as exc:
            if created:
                discard_partial_copy(dest)
            if isinstance(exc, ID3WriteError):
                raise
            if (os_error := file_system_error(exc)) is not None:
                raise staging_os_error(os_error, self.label) from exc
            raise ID3WriteError(
                f"The staged {self.label} metadata could not be verified safely."
            ) from exc
        return dest

    def replace_artwork_in_staged_copy(self, path: Path, artwork: EmbeddedArtwork) -> Path:
        portable_cover_required(artwork.mime_type, self.label)
        try:
            expected = self._digests(path, for_write=True)
            preservation = tag_preservation.PreservationCheck.start(
                path, self.suffix, tag_preservation.cover_scope()
            )
            audio = self.load_audio(path)
            if audio.tags is None:
                audio.add_tags()
            for key, _item in _front_cover_items(audio.tags):
                del audio.tags[key]
            extension = "png" if artwork.mime_type == "image/png" else "jpg"
            payload = f"{artwork.description}.{extension}".encode() + b"\x00" + artwork.data
            audio.tags[_FRONT_COVER] = cast(Any, APEValue)(payload, BINARY)
            _save_keeping_id3v1(audio, path)
            self._verify_audio(path, expected)
            covers = _front_cover_items(self.load_audio(path).tags)
            if (
                len(covers) != 1
                or covers[0][0].casefold() != _FRONT_COVER.casefold()
                or _split_cover(covers[0][1])[1] != artwork.data
            ):
                raise ID3WriteError(f"The staged {self.label} cover did not read back exactly.")
            preservation.finish(path, self.label)
        except (OSError, MutagenError, TypeError, ValueError, IndexError, struct.error) as exc:
            raise ID3WriteError(
                f"The staged {self.label} cover could not be verified safely."
            ) from exc
        return path


def _digest_range(stream: BinaryIO, remaining: int) -> bytes:
    digest = hashlib.sha256()
    while remaining:
        chunk = stream.read(min(1_048_576, remaining))
        if not chunk:
            raise ApeStructureError("The stream ended before the declared tag or audio boundary.")
        digest.update(chunk)
        remaining -= len(chunk)
    return digest.digest()
