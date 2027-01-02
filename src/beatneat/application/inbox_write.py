"""Make in-place previews from finished Inbox choices. No approval or file access."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from beatneat.application.artwork_mutation import ArtworkProvenance
from beatneat.application.mutation_plan import (
    ManifestArtwork,
    MutationManifest,
    SourceIdentity,
    build_mutation_manifest,
)
from beatneat.audio.id3_writer import EmbeddedArtwork, ManagedID3Values
from beatneat.audio.inbox_writer import unsupported_parts
from beatneat.domain.inbox_write import InboxParts
from beatneat.domain.loudness import LoudnessTags
from beatneat.domain.tag_editor import TagPatch
from beatneat.ui import messages_inbox_write as messages


@dataclass(frozen=True, slots=True, kw_only=True)
class InboxSong:
    """Title and artist label the journal. Only fields in tags are written."""

    decision_id: str
    source: SourceIdentity
    title: str
    artist: str
    tags: TagPatch | None = None
    loudness: LoudnessTags | None = None
    clear: frozenset[str] = frozenset()
    artwork: EmbeddedArtwork | None = None
    provenance: ArtworkProvenance | None = None
    keep_artist_list_version: bool = False
    riff_info: bool = True
    riff_info_text: str = "windows_compatible"
    matroska_ffmpeg_names: bool = True


@dataclass(frozen=True, slots=True)
class InboxPreview:
    source: SourceIdentity
    manifest: MutationManifest | None
    artwork: EmbeddedArtwork | None
    omitted: tuple[str, ...]


def plan_inbox_writes(
    songs: Sequence[InboxSong], *, library_root: Path, backup_root: Path
) -> tuple[InboxPreview, ...]:
    """One preview per song in order. A row with no supported choices has no manifest."""
    if (
        len(songs) > 250
        or len({s.source.path for s in songs}) != len(songs)
        or len({s.decision_id for s in songs}) != len(songs)
    ):
        raise ValueError(messages.INBOX_WRITE_BATCH())
    return tuple(_preview(song, library_root, backup_root) for song in songs)


def _preview(song: InboxSong, library: Path, backup: Path) -> InboxPreview:
    source = song.source
    relative = source.path.relative_to(library)
    binding = None
    if song.artwork is not None or song.provenance is not None:
        if song.artwork is None or song.provenance is None:
            raise ValueError(messages.INBOX_WRITE_COVER())
        binding = ManifestArtwork.bind(song.artwork, song.provenance)
    parts = InboxParts(song.tags, song.loudness, song.clear, binding is not None)
    omitted = unsupported_parts(source.path, parts, binding)
    fields = {
        name: value
        for name, value in (song.tags.fields if song.tags else ())
        if name not in omitted
    }
    if "cover" in omitted:
        binding = None
    gain = None if "loudness" in omitted else song.loudness
    if not (fields or gain or binding):
        return InboxPreview(source, None, None, omitted)
    selected = InboxParts(
        TagPatch.from_mapping(fields) if fields else None,
        gain,
        song.clear if gain else frozenset(),
        binding is not None,
    )
    values = ManagedID3Values(
        title=song.title,
        artist=song.artist,
        album_artist=None,
        album=None,
        track_number=None,
        track_total=None,
        disc_number=None,
        disc_total=None,
        date=None,
        genre=None,
        inbox=selected,
        keep_artist_list_version=song.keep_artist_list_version,
        riff_info=song.riff_info,
        riff_info_text=song.riff_info_text,
        matroska_ffmpeg_names=song.matroska_ffmpeg_names,
    )
    manifest = build_mutation_manifest(
        decision_id=song.decision_id,
        source=source,
        managed_values=values,
        library_root=library,
        target_relative_path=PureWindowsPath(relative),
        backup_root=backup,
        artwork=binding,
    )
    return InboxPreview(source, manifest, song.artwork if binding else None, omitted)
