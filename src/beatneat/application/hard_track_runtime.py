"""The sources behind hard-track evidence, built from the settings (0.8.37 part AC).

``build_hard_track_evidence`` returns ``None`` when every hard-track source is off (the default),
so Deep Research runs exactly as before. Otherwise it returns a callable Deep Research applies to
a track's finished proposals: it reads the track's facts (its folder's tracks, its earliest
known path), asks the enabled sources and appends their evidence
(``application.hard_track_evidence``). It never changes a proposal and never writes a file.

Sources and their settings:

* ``research_catalog_identity_evidence``: Apple's song search, through the catalogue gateways
  research already uses (Deezer is not used for identification);
* ``research_album_sequence_evidence``: MusicBrainz release tracklists (the mirror when set);
* ``research_live_music_archive``: the Internet Archive's Live Music Archive;
* ``research_backup_tags``: the tags of the file's copy under ``genre_restore_mirror_roots``
  (read only, at the file's earliest known path);
* ``research_lyrics_evidence``: the speech add-on's transcript (``content_speech_recognition``
  must be ``local_whisper``) compared with LRCLIB's lyrics;
* ``ai_evidence_in_research`` (0.8.37 part AI): the track's stored AI research report and
  cover reading (``application/ai_evidence.research_source``), once any answer is stored.
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import select

from beatneat.application.evidence_confidence import FileFacts
from beatneat.application.hard_track_evidence import (
    CatalogSong,
    FingerprintRecording,
    FolderTrack,
    HardTrackEvidence,
    ReleaseFact,
    TrackFacts,
)
from beatneat.domain.identification import CandidateProposal
from beatneat.domain.placeholder_tags import library_containers

LOGGER = logging.getLogger(__name__)

THRESHOLDS: Final[dict[str, float]] = {
    "below_80": 0.80,
    "below_85": 0.85,
    "below_90": 0.90,
    "below_95": 0.95,
}
_MAX_FOLDER_TRACKS: Final = 60
_MAX_RELEASES: Final = 4


def threshold_of(settings: Any) -> float:
    return THRESHOLDS.get(str(getattr(settings, "research_hard_track_threshold", "")), 0.85)


def any_source_enabled(settings: Any) -> bool:
    return any(
        str(getattr(settings, name, "off")) != "off"
        for name in (
            "research_catalog_identity_evidence",
            "research_catalog_first_edition_date",
            "research_album_sequence_evidence",
            "research_live_music_archive",
            "research_backup_tags",
            "research_fingerprint_release_evidence",
            "research_lyrics_evidence",
        )
    )


# ---------------------------------------------------------------------------------------------
# Source adapters
# ---------------------------------------------------------------------------------------------


@dataclass(slots=True)
class GatewayCatalog:
    """A research catalogue gateway (``search_original_albums``) as a song source."""

    gateway: Any

    def songs(self, *, title: str, artist: str) -> Sequence[CatalogSong]:
        matches = self.gateway.search_original_albums(title=title, artist=artist, limit=10)
        name = str(getattr(self.gateway, "provider_name", "Catalogue"))
        return [
            CatalogSong(
                source=name,
                title=match.title,
                artist=match.artist,
                album=match.album,
                release_date=match.release_date,
                duration_seconds=None if match.duration_ms is None else match.duration_ms / 1000,
                url=match.provider_url,
                verified_album=bool(match.collection_verified),
            )
            for match in matches
        ]


@dataclass(slots=True)
class StoreSongs:
    """A store song search (``providers.store_songs``) as a song source."""

    search: Any

    def songs(self, *, title: str, artist: str) -> Sequence[CatalogSong]:
        return [
            CatalogSong(
                source=song.source,
                title=song.title,
                artist=song.artist,
                album=song.album,
                release_date=song.release_date,
                duration_seconds=song.duration_seconds,
                url=song.url,
                verified_album=song.verified_album,
            )
            for song in self.search.songs(title=title, artist=artist)
        ]


@dataclass(slots=True)
class MusicBrainzTracklists:
    """Candidate releases' tracklists: the proposals' releases and a search by the folder's
    album, artist and track count."""

    gateway: Any

    def candidate_tracklists(
        self,
        proposals: Sequence[CandidateProposal],
        folder_album: str | None,
        folder_artist: str | None,
        track_count: int,
    ) -> Sequence[tuple[str, str, str | None, Sequence[tuple[int, int, str, str, float | None]]]]:
        ids: list[str] = []
        for proposal in proposals:
            release = proposal.provider_release_id
            if release and release not in ids:
                ids.append(release)
        if folder_album:
            for release in self.gateway.search_release_ids(
                album=folder_album, artist=folder_artist, track_count=track_count, limit=2
            ):
                if release not in ids:
                    ids.append(release)
        out: list[
            tuple[str, str, str | None, Sequence[tuple[int, int, str, str, float | None]]]
        ] = []
        for release in ids[:_MAX_RELEASES]:
            tracklist = self.gateway.tracklist(release)
            if tracklist is None:
                continue
            out.append(
                (
                    tracklist.title,
                    tracklist.artist,
                    tracklist.date,
                    [
                        (
                            track.disc,
                            track.position,
                            track.title,
                            track.artist,
                            track.length_seconds,
                        )
                        for track in tracklist.tracks
                    ],
                )
            )
        return out


@dataclass(slots=True)
class LiveMusicArchive:
    gateway: Any

    def show_tracks(
        self, *, artist: str, date: str
    ) -> Sequence[tuple[str, str | None, str | None, str, Sequence[tuple[str, float | None]]]]:
        out = []
        for show in self.gateway.shows(artist=artist, date=date)[:2]:
            tracks = self.gateway.tracks(show.identifier)
            out.append(
                (
                    show.creator,
                    show.venue,
                    show.coverage,
                    show.identifier,
                    [(track.title, track.length_seconds) for track in tracks],
                )
            )
        return out


@dataclass(slots=True)
class MirrorTags:
    """Tags of the file's copy under the mirror roots, read only (mutagen, never saved)."""

    roots: Sequence[Any]
    earliest_path: Callable[[str], str]

    def tags(self, path: str) -> Mapping[str, Any] | None:
        from beatneat.domain.genre_restore import mirror_paths

        for _root, target in mirror_paths(self.earliest_path(path), self.roots):
            if Path(target).is_file():
                return read_tags(Path(target))
        return None


def read_tags(path: Path) -> dict[str, Any] | None:
    """Title, artist, album, date and track number of an audio file (read only)."""

    import mutagen

    try:
        audio = mutagen.File(path, easy=True)
    except Exception:
        return None
    if audio is None or not audio.tags:
        return None

    def first(key: str) -> str | None:
        value = audio.tags.get(key)
        return str(value[0]).strip() or None if value else None

    track = first("tracknumber") or ""
    number = track.split("/")[0]
    return {
        "title": first("title"),
        "artist": first("artist"),
        "album": first("album"),
        "date": first("date"),
        "track_number": int(number) if number.isdigit() else None,
    }


@dataclass(slots=True)
class FingerprintReleases:
    """The recordings the track's stored AcoustID results name (score 0.80 or more, at most
    eight), each with its MusicBrainz releases (``MusicBrainzGateway.recording``, cached)."""

    session_factory: Any
    musicbrainz: Any
    minimum_score: float = 0.80
    maximum_recordings: int = 8

    def recordings(self, path: str) -> Sequence[FingerprintRecording]:
        import json

        from beatneat.db.inventory_path_history import resolve_inventory_path
        from beatneat.db.models import IdentificationRunModel, ProviderResultModel

        ids: list[str] = []
        with self.session_factory() as session:
            resolved = resolve_inventory_path(session, Path(path))
            if resolved is None:
                return ()
            payloads = session.scalars(
                select(ProviderResultModel.payload)
                .join(
                    IdentificationRunModel,
                    IdentificationRunModel.id == ProviderResultModel.identification_run_id,
                )
                .where(IdentificationRunModel.inventory_record_id == resolved.inventory_record_id)
                .where(ProviderResultModel.provider == "acoustid")
            ).all()
        for payload in payloads:
            try:
                document = json.loads(payload)
            except (TypeError, ValueError):
                continue
            if float(document.get("score") or 0) < self.minimum_score:
                continue
            for recording_id in document.get("recording_ids") or ():
                if recording_id not in ids:
                    ids.append(str(recording_id))
        out: list[FingerprintRecording] = []
        for recording_id in ids[: self.maximum_recordings]:
            try:
                recording = self.musicbrainz.recording(recording_id)
            except Exception as error:
                LOGGER.info("Hard-track fingerprint releases: %s.", type(error).__name__)
                continue
            out.append(
                FingerprintRecording(
                    title=recording.title,
                    artist=recording.artist_credit,
                    releases=tuple(
                        ReleaseFact(
                            title=release.title,
                            date=release.date,
                            status=release.status,
                            primary_type=release.primary_type,
                            secondary_types=tuple(release.secondary_types),
                            group_first_date=release.release_group_first_release_date,
                        )
                        for release in recording.releases
                    ),
                )
            )
        return out


@dataclass(slots=True)
class TranscribedLyrics:
    transcriber: Any
    lrclib: Any
    earliest_path: Callable[[str], str]

    def transcript(self, path: str) -> str | None:
        try:
            return str(self.transcriber.transcribe(Path(path)).text or "")
        except Exception as error:
            LOGGER.info("Hard-track lyrics: no transcript (%s).", type(error).__name__)
            return None

    def lyrics(self, *, title: str, artist: str, duration_seconds: float | None) -> str | None:
        record = self.lrclib.lyrics(title=title, artist=artist, duration_seconds=duration_seconds)
        return None if record is None or not record.lyrics else str(record.lyrics)


# ---------------------------------------------------------------------------------------------
# Track facts
# ---------------------------------------------------------------------------------------------


def track_facts(session_factory: Any, inventory: Any) -> TrackFacts:
    """The track's folder (its sibling tracks' numbers and lengths) and its names."""

    from beatneat.db.models import InventoryRecordModel

    path = str(inventory.path)
    folder = path.rsplit("\\" if "\\" in path else "/", 1)[0]
    separator = "\\" if "\\" in path else "/"
    prefix = (folder + separator).casefold()
    rows: list[Any] = []
    with session_factory() as session:
        rows = list(
            session.execute(
                select(
                    InventoryRecordModel.id,
                    InventoryRecordModel.path,
                    InventoryRecordModel.track_number,
                    InventoryRecordModel.disc_number,
                    InventoryRecordModel.duration_seconds,
                    InventoryRecordModel.album,
                    InventoryRecordModel.album_artist,
                    InventoryRecordModel.artist,
                )
                .where(InventoryRecordModel.normalized_path >= prefix)
                .where(InventoryRecordModel.normalized_path < prefix + "￿")
                .limit(_MAX_FOLDER_TRACKS * 4)
            )
        )
    siblings = [row for row in rows if separator not in str(row.path)[len(prefix) :]]
    siblings = siblings[:_MAX_FOLDER_TRACKS]
    albums = Counter(str(row.album) for row in siblings if row.album)
    artists = Counter(
        str(row.album_artist or row.artist) for row in siblings if row.album_artist or row.artist
    )
    names = " ".join(path.replace("/", "\\").rsplit("\\", 2)[-2:])
    return TrackFacts(
        path=path,
        title=inventory.title,
        artist=inventory.artist,
        duration_seconds=inventory.duration_seconds,
        names=names,
        folder=tuple(
            FolderTrack(
                row.track_number, row.disc_number, row.duration_seconds, row.id == inventory.id
            )
            for row in siblings
        ),
        folder_album=albums.most_common(1)[0][0] if albums else None,
        folder_artist=artists.most_common(1)[0][0] if artists else None,
        album=getattr(inventory, "album", None),
        date=getattr(inventory, "date", None),
    )


def earliest_path_reader(session_factory: Any) -> Callable[[str], str]:
    """The earliest path the file at ``path`` had (its path history), or ``path``."""

    from beatneat.db.inventory_path_history import former_paths, resolve_inventory_path

    def earliest(path: str) -> str:
        with session_factory() as session:
            resolved = resolve_inventory_path(session, Path(path))
            if resolved is None:
                return path
            former = former_paths(session, resolved.inventory_record_id, limit=50)
        return former[-1] if former else path

    return earliest


# ---------------------------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------------------------


def _song_source(source: Any) -> GatewayCatalog | StoreSongs:
    """A store song search (``songs``) or a research catalogue (``search_original_albums``)."""

    return StoreSongs(source) if hasattr(source, "songs") else GatewayCatalog(source)


def build_hard_track_evidence(
    settings: Any,
    session_factory: Any,
    *,
    apple: Any | None = None,
    discogs: Any | None = None,
    tracklists: Any | None = None,
    live_music_archive: Any | None = None,
    lrclib: Any | None = None,
    transcriber: Any | None = None,
    musicbrainz: Any | None = None,
    now: Callable[[], datetime] | None = None,
) -> Callable[[Any, tuple[CandidateProposal, ...]], tuple[CandidateProposal, ...]] | None:
    """The evidence step Deep Research applies to finished proposals, or ``None`` (all off)."""

    from beatneat.application.ai_evidence import research_source

    ai_answers = research_source(session_factory, settings)
    if not any_source_enabled(settings) and ai_answers is None:
        return None
    catalogs: list[GatewayCatalog | StoreSongs] = []
    choice = str(getattr(settings, "research_catalog_identity_evidence", "off"))
    first_edition = str(getattr(settings, "research_catalog_first_edition_date", "off")) == "review"
    # Deezer is not used for identification, so Apple is the one
    # store asked (0.8.59 retired the Apple and Deezer choice); first-edition years come from
    # Apple and Discogs masters.
    if (choice == "apple" or first_edition) and apple is not None:
        catalogs.append(_song_source(apple))
    # 0.8.37 part AC2: the Discogs master of the proposal's album dates
    # its first edition (Discogs search must be on: ``discogs_search_enabled`` and a token).
    first_edition_catalogs = (
        (GatewayCatalog(discogs),) if first_edition and discogs is not None else ()
    )
    earliest = earliest_path_reader(session_factory)
    backup = None
    if str(getattr(settings, "research_backup_tags", "off")) == "on":
        from beatneat.domain.genre_restore import parse_mirror_root

        roots = [
            parse_mirror_root(line)
            for line in getattr(settings, "genre_restore_mirror_roots", ())
            if str(line).strip()
        ]
        if roots:
            backup = MirrorTags(roots, earliest)
    lyrics = None
    if (
        str(getattr(settings, "research_lyrics_evidence", "off")) == "lrclib"
        and lrclib is not None
        and transcriber is not None
    ):
        lyrics = TranscribedLyrics(transcriber, lrclib, earliest)
    service = HardTrackEvidence(
        threshold=threshold_of(settings),
        routing=str(getattr(settings, "research_confidence_routing", "score")),
        catalogs=tuple(catalogs),
        catalog_identity=choice != "off",
        first_edition_dates=first_edition,
        first_edition_catalogs=first_edition_catalogs,
        tracklists=(
            MusicBrainzTracklists(tracklists)
            if str(getattr(settings, "research_album_sequence_evidence", "off")) == "on"
            and tracklists is not None
            else None
        ),
        live_shows=(
            LiveMusicArchive(live_music_archive)
            if str(getattr(settings, "research_live_music_archive", "off")) == "on"
            and live_music_archive is not None
            else None
        ),
        backup_tags=backup,
        lyrics=lyrics,
        fingerprints=(
            FingerprintReleases(session_factory, musicbrainz)
            if str(getattr(settings, "research_fingerprint_release_evidence", "off")) == "on"
            and musicbrainz is not None
            else None
        ),
        ai_answers=ai_answers,
        now=now or (lambda: datetime.now(UTC)),
        # 0.8.59: a live show's act is never a library container folder.
        library_containers=library_containers(getattr(settings, "library_container_folders", None)),
    )
    if not service.enabled:
        return None

    def annotate(
        inventory: Any, proposals: tuple[CandidateProposal, ...]
    ) -> tuple[CandidateProposal, ...]:
        if not service.applies(
            proposals,
            FileFacts(
                title=getattr(inventory, "title", None),
                artist=getattr(inventory, "artist", None),
                album=getattr(inventory, "album", None),
                date=getattr(inventory, "date", None),
            ),
        ):
            return proposals
        facts = track_facts(session_factory, inventory)
        return service.annotate(facts, proposals)

    return annotate
