"""Read the picture candidates for an audited folder without changing its files."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
from typing import Any, Final, Literal

from mutagen import MutagenError
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from beatneat.application.album_artwork_cohort import AlbumArtworkCohortService
from beatneat.application.artwork_service import ArtworkCandidate
from beatneat.application.cover_fact_reader import facts_from_picture, read_front_picture
from beatneat.application.folder_art import FolderArtAuditService, FolderListing
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.domain.cover_facts import PictureFact, picture_fact, picture_groups
from beatneat.messages import Message, display_number
from beatneat.providers.reviewer_artwork import ReviewerArtworkError, read_reviewer_image_file
from beatneat.ui import review_messages as words
from beatneat.ui.image_decode import decode_image, encode_image

MAX_REVIEW_TRACKS: Final = 256
MAX_REVIEW_PICTURES: Final = 16
MAX_PICTURE_SIDE: Final = 340
MAX_SIBLING_FOLDERS: Final = 32

type CoverKind = Literal["file", "embedded", "discovered", "stand_in"]
type ReviewState = Literal["waiting", "approved", "current", "kept", "skipped"]


@dataclass(frozen=True, slots=True)
class FolderPicture:
    path: Path
    kind: CoverKind
    fact: PictureFact
    thumbnail: bytes
    jpeg: bool = False
    offer: ArtworkCandidate | None = None

    @property
    def digest(self) -> str:
        return self.fact[0]

    @property
    def size(self) -> str:
        return f"{display_number(self.fact[2])} \u00d7 {display_number(self.fact[3])} px"

    @property
    def pixels(self) -> int:
        return self.fact[2] * self.fact[3]

    @property
    def short_side(self) -> int:
        return min(self.fact[2:4])

    @property
    def suffix(self) -> str:
        return ".jpg" if self.jpeg else ".png"


@dataclass(frozen=True, slots=True)
class FolderReview:
    folder: Path
    facts: Mapping[str, Any]
    paths: tuple[Path, ...]
    now: FolderPicture | None
    candidates: tuple[FolderPicture, ...]
    counts: tuple[tuple[FolderPicture, int], ...]
    distinct_pictures: int
    preferred_pixels: int
    cap: int
    preserve_original: bool
    save_back: bool
    save_discs: bool
    plex_enabled: bool
    sync_plex: bool = False
    folder_jpeg: bool = False
    online_lookup: bool = False
    copy_shared_images: bool = False
    copy_candidates: tuple[Path, ...] = ()
    poster_samples: tuple[FolderPicture, ...] = ()
    now_matches_all: bool = False
    too_many_tracks: bool = False
    decision: ReviewState = "waiting"
    picked: int = 0
    sibling_paths: tuple[Path, ...] = ()

    @property
    def proposed(self) -> FolderPicture | None:
        return self.candidates[self.picked] if self.candidates else None

    @property
    def targets(self) -> tuple[Path, ...]:
        """Tracks for embedding or for the exact identity of other image destinations."""
        return (*self.paths, *self.sibling_paths)

    @property
    def has_new_companions(self) -> bool:
        picture = self.proposed
        return bool(
            picture
            and (
                (self.preserve_original and max(picture.fact[2:4]) > self.cap)
                or (
                    (self.save_back or self.save_discs)
                    and picture.offer is not None
                    and picture.offer.image.provider_key == "coverartarchive"
                )
            )
        )

    @property
    def album_identity(self) -> tuple[str, str] | None:
        albums = self.facts.get("albums", [])
        if self.can_choose and len(albums) == 1:
            album = albums[0]
            owner = str(album.get("album_artist") or "").strip().casefold()
            title = str(album.get("album") or "").strip().casefold()
            if owner and title:
                return owner, title
        return None

    @property
    def mixed_albums(self) -> bool:
        return self.facts["classification"] == "mixed_album" or int(self.facts["album_count"]) > 1

    @property
    def can_choose(self) -> bool:
        return bool(
            self.paths
            and not self.mixed_albums
            and not self.facts["manual_lane"]
            and self.facts["album_count"] == 1
            and not self.facts["untitled_track_count"]
            and not self.facts["unread_track_count"]
            and not self.too_many_tracks
        )

    @property
    def can_approve(self) -> bool:
        return bool(
            self.can_choose
            and self.proposed is not None
            and not self.now_matches_all
            and self.proposed.short_side >= self.preferred_pixels
        )

    @property
    def reason_key(self) -> tuple[Message, int | None]:
        """Compare similar choices by their cause and value, even for matching captions."""
        if self.mixed_albums:
            return words.FOLDER_ART_MIXED, None
        if self.facts["manual_lane"]:
            return words.FOLDER_ART_MANUAL, None
        if self.too_many_tracks:
            return words.FOLDER_ART_LARGE, MAX_REVIEW_TRACKS
        if not self.can_choose:
            return words.FOLDER_ART_UNVERIFIED, None
        if self.proposed is None:
            return words.FOLDER_ART_MISSING, None
        if self.proposed.short_side < self.preferred_pixels:
            return words.FOLDER_ART_SMALL, self.preferred_pixels
        if self.now_matches_all:
            return words.FOLDER_ART_ALREADY, None
        if len(self.counts) > 1:
            return words.FOLDER_ART_DIFFERENT, None
        if self.now is not None and self.now.short_side < self.preferred_pixels:
            return words.FOLDER_ART_UNDER, self.preferred_pixels
        return words.FOLDER_ART_CHECK, None

    @property
    def reason(self) -> str:
        message, value = self.reason_key
        return message() if value is None else message(value=value)


def encode_thumbnail(data: bytes, side: int) -> bytes | None:
    """Make a bounded display rendition on the audit thread."""
    # 0.8.65: decoded without the interpreter lock in Qt's image locks (ui/image_decode).
    image = decode_image(data)
    if image.isNull():
        return None
    if max(image.width(), image.height()) > side:
        image = image.scaled(
            side,
            side,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    return encode_image(image, b"jpeg", 85) or None


def _picture(
    path: Path, kind: CoverKind, data: bytes, mime: str, *, side: int = MAX_PICTURE_SIDE
) -> FolderPicture | None:
    fact = picture_fact(facts_from_picture(data, mime))
    if fact is None or fact[1] is None:
        return None
    thumbnail = encode_thumbnail(data, side)
    if thumbnail is None:
        return None
    return FolderPicture(path, kind, fact, thumbnail, jpeg=mime == "image/jpeg")


def read_folder_picture(path: Path) -> FolderPicture | None:
    try:
        image = read_reviewer_image_file(path).image
    except (OSError, ReviewerArtworkError, ValueError):
        return None
    return _picture(path, "file", image.data, image.content_type)


def display_cover(picture: FolderPicture) -> QImage | None:
    """Decode the chosen original on a worker and check that it remains the audited image."""
    if picture.kind == "file":
        data = read_reviewer_image_file(picture.path, expected_sha256=picture.digest).image.data
    elif picture.kind == "embedded":
        image = read_front_picture(picture.path)
        data = b"" if image is None else bytes(image.data)
        if sha256(data).hexdigest() != picture.digest:
            raise ValueError(words.FOLDER_ART_CHANGED())
    else:
        offer = picture.offer
        data = offer.thumbnail.data if offer is not None and offer.thumbnail else picture.thumbnail
    image = decode_image(data)
    return None if image.isNull() else image


def find_album_images(
    service: Any, review: FolderReview, *, stand_in: bool
) -> tuple[FolderPicture, ...]:
    path = review.paths[0]
    if stand_in:
        result = service.discover_representative_artwork(path)
        kind: CoverKind = "stand_in"
    else:
        album = review.facts["albums"][0]
        result = service.discover_artwork(
            path,
            reviewer_values={"album": album["album"], "album_artist": album["album_artist"]},
        )
        kind = "discovered"
    discovery = service.remembered_artwork_discovery(path, result["context_id"])
    if discovery is None:
        return ()
    covers = []
    for candidate in discovery.candidates[:MAX_REVIEW_PICTURES]:
        image = candidate.thumbnail
        if candidate.image.provider_key in {"local", "plex"}:
            continue  # Local choices already have their own exact audited source.
        if image is not None and (cover := _picture(path, kind, image.data, image.content_type)):
            covers.append(replace(cover, offer=candidate))
    return tuple(covers)


def read_embedded_picture(path: Path, known: Mapping[str, FolderPicture]) -> FolderPicture | None:
    try:
        image = read_front_picture(path)
    except (OSError, MutagenError, ValueError, TypeError, IndexError, KeyError, EOFError):
        return None
    if image is None:
        return None
    data = bytes(image.data)
    digest = sha256(data).hexdigest()
    previous = known.get(digest)
    if previous is not None:
        return replace(previous, path=path, kind="embedded")
    return _picture(path, "embedded", data, str(image.mime_type))


def build_folder_review(
    session: SessionFactory,
    item: Mapping[str, Any],
    settings: UserSettings,
    *,
    listing: FolderListing | None = None,
) -> FolderReview:
    """Compare local images and the audited album's embedded covers, in audit order."""
    folder = Path(item["folder"])
    auditor = FolderArtAuditService(session, intake_folders=settings.intake_folders)
    listing = listing or auditor.list_folder(folder)
    paths = tuple(path for path, _, _ in listing.audio_files)
    same_album = (
        item["classification"] == "single_album"
        and item["album_count"] == 1
        and not item["manual_lane"]
        and len(paths) <= MAX_REVIEW_TRACKS
    )
    files = []
    for art in listing.art_files[:MAX_REVIEW_PICTURES]:
        if art.kind != "plex_background" and (picture := read_folder_picture(art.path)):
            files.append(picture)
    embedded: dict[str, FolderPicture] = {}
    counts: Counter[str] = Counter()
    if same_album:
        for path in paths:
            if (picture := read_embedded_picture(path, embedded)) is not None:
                if len(embedded) >= MAX_REVIEW_PICTURES and picture.digest not in embedded:
                    continue
                embedded.setdefault(picture.digest, picture)
                counts[picture.digest] += 1
    # Keep each rendition, with the largest of the album's majority picture first.
    by_digest = {picture.digest: picture for picture in files}
    for digest, picture in embedded.items():
        by_digest.setdefault(digest, picture)
    grouped = picture_groups(
        [picture.fact for picture in files]
        + [embedded[digest].fact for digest, count in counts.items() for _ in range(count)]
    )
    candidates = tuple(
        by_digest[image.sha256]
        for group in grouped
        for image in sorted(group, key=lambda member: -member.pixels)
    )
    if not same_album:
        candidates = ()
    ordered_counts = tuple((embedded[digest], count) for digest, count in counts.most_common())
    local_front = next(
        (picture for picture in files if picture.path.stem.casefold() == "folder"), None
    )
    now = ordered_counts[0][0] if ordered_counts else local_front or next(iter(files), None)
    matches = bool(
        candidates
        and counts[candidates[0].digest] == len(paths)
        and (local_front is None or local_front.digest == candidates[0].digest)
    )
    possible_copies = (
        _read_sibling_folders(session, paths[0], intake_folders=settings.intake_folders)
        if same_album
        and paths
        and settings.copy_shared_album_images
        and settings.folder_art_find_album_folders_outside_audit
        else ()
    )
    posters: dict[str, FolderPicture] = {}
    if item["classification"] == "mixed_album" or item["album_count"] > 1:
        for path in paths[:16]:
            picture = read_embedded_picture(path, posters)
            if picture is not None:
                posters.setdefault(picture.digest, picture)
            if len(posters) == 4:
                break
    return FolderReview(
        folder,
        item,
        paths,
        now,
        candidates,
        ordered_counts,
        len(grouped),
        settings.reviewed_cover_min_pixels,
        settings.artwork_max_dimension,
        settings.artwork_preserve_capped_originals,
        settings.artwork_save_back_cover,
        settings.artwork_save_disc_images,
        settings.plex_enabled,
        sync_plex=settings.plex_enabled and settings.plex_sync_mode == "automatic",
        folder_jpeg=settings.artwork_folder_image_format == "jpeg",
        online_lookup=settings.online_lookup_enabled,
        copy_shared_images=settings.copy_shared_album_images,
        copy_candidates=possible_copies,
        poster_samples=tuple(posters.values()),
        now_matches_all=matches,
        too_many_tracks=len(paths) > MAX_REVIEW_TRACKS,
        decision=(
            "current"
            if matches and now and now.short_side >= settings.reviewed_cover_min_pixels
            else "waiting"
        ),
    )


def _read_sibling_folders(
    session: SessionFactory, source: Path, *, intake_folders: Sequence[str]
) -> tuple[Path, ...]:
    """Bound opt-in discovery to inventoried folders that hold the same album."""
    try:
        cohort = AlbumArtworkCohortService(session).resolve(
            source, album=None, artist=None, include_review_proposals=False
        )
    except ValueError:
        return ()
    auditor = FolderArtAuditService(
        session, intake_folders=intake_folders, max_tag_reads_per_folder=0
    )
    result = {}
    seen = {source.parent}
    for candidate in cohort.paths[1:]:
        folder = candidate.parent
        if folder in seen:
            continue
        seen.add(folder)
        listing = auditor.list_folder(folder)
        if listing.error is not None:
            continue
        audit = auditor.analyze(listing)
        if (
            not audit.manual_lane
            and audit.album_count == 1
            and not audit.unread_track_count
            and not audit.untitled_track_count
        ):
            result[folder] = candidate
            if len(result) >= MAX_SIBLING_FOLDERS:
                break
    return tuple(result.values())
