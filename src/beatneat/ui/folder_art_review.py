"""Read the picture candidates for an audited folder without changing its files."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
from typing import Any, Final, Literal

from mutagen import MutagenError
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from beatneat.application.album_artwork_cohort import AlbumArtworkCohortService
from beatneat.application.artwork_service import ArtworkCandidate
from beatneat.application.cover_fact_reader import (
    facts_from_picture,
    opening_failure,
    read_front_picture,
)
from beatneat.application.folder_art import (
    MAX_COMPARED_TRACKS,
    FolderArtAuditService,
    FolderFinding,
    FolderListing,
    folder_finding,
    unread_folder,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.domain.cover_facts import (
    MATCH_DISTANCE,
    PictureFact,
    hash_distance,
    picture_fact,
    picture_groups,
)
from beatneat.messages import display_number
from beatneat.providers.reviewer_artwork import ReviewerArtworkError, read_reviewer_image_file
from beatneat.ui import review_messages as words
from beatneat.ui.image_decode import decode_image, encode_image
from beatneat.ui.tool_common import entries
from beatneat.ui.tool_model import ToolRow

MAX_REVIEW_TRACKS: Final = MAX_COMPARED_TRACKS
MAX_REVIEW_PICTURES: Final = 16
# 0.9.9: a check keeps the pictures of every folder, so each is no larger than the compare drawer
# shows it, and equal ones share it. The full-size view reads the original again.
MAX_PICTURE_SIDE: Final = 192
MAX_SIBLING_FOLDERS: Final = 32

type CoverKind = Literal["file", "embedded", "discovered", "stand_in"]
type ReviewState = Literal["waiting", "approved", "current", "kept", "skipped"]
# 0.9.9: the one chip of the page that a folder stands in: its decision, or what it waits for.
type Lane = Literal[
    "waiting", "clear", "approved", "kept", "skipped", "shared", "current", "left_out"
]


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
    def sides(self) -> str:
        """The size as one number when the picture is square ("1,200"), else both sides."""

        width, height = self.fact[2:4]
        if width == height:
            return display_number(width)
        return f"{display_number(width)} \u00d7 {display_number(height)}"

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
    # 0.9.9: the person accepts this cover although it is under the preferred size.
    allow_small: bool = False
    # The cover each of ``paths`` had when the person looked at it ("" for none), and whether
    # Settings keep a backup of it for Undo.
    seen: tuple[str, ...] = ()
    keeps_backup: bool = True
    # A write may have changed the folder, and it was not checked again.
    left_out: bool = False
    # Tracks whose cover could not be read, or images when nothing else is left to do here.
    unread_files: int = 0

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
    def finding(self) -> FolderFinding:
        """What the check can say of this folder; "compare" when its covers were compared."""

        finding = folder_finding(self.facts)
        if finding != "compare":
            return finding
        if self.too_many_tracks:
            return "too_many"
        return "unreadable" if self.unread_files else "compare"

    @property
    def can_choose(self) -> bool:
        return bool(
            self.paths
            and not self.unread_files
            and not self.left_out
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
            and (self.allow_small or not self.below_size)
        )

    @property
    def below_size(self) -> bool:
        """The chosen cover is smaller than the size the person prefers (Settings)."""

        picture = self.proposed
        return picture is not None and picture.short_side < self.preferred_pixels

    @property
    def _album(self) -> Mapping[str, Any]:
        """The one album of the folder's tracks; empty when they name none, or several."""

        albums = entries(self.facts.get("albums"))
        return albums[0] if len(albums) == 1 and not self.mixed_albums else {}

    @property
    def title(self) -> str:
        """The album's name, else the folder's own."""

        return str(self._album.get("album") or self.folder.name or self.folder)

    @property
    def album_artist(self) -> str:
        return str(self._album.get("album_artist") or "")

    @property
    def tracks_to_write(self) -> int:
        """The tracks that do not have the chosen cover yet."""

        picture = self.proposed
        if picture is None or not self.can_choose:
            return 0
        same = next((count for old, count in self.counts if old.digest == picture.digest), 0)
        return len(self.paths) - same

    @property
    def lane(self) -> Lane:
        if self.left_out:
            return "left_out"
        if self.mixed_albums:
            return "shared"
        if not self.can_choose:
            return "left_out"
        if self.decision in {"approved", "kept", "skipped"}:
            return self.decision
        if self.decision == "current":
            return "current"
        return "clear" if self.clear_upgrade else "waiting"

    @property
    def clear_upgrade(self) -> bool:
        """Every track has the same picture, smaller, and the new one meets the size.

        Tracks with different covers never count: which picture is right is the person's
        choice."""

        picture = self.proposed
        if self.picked or picture is None or self.below_size or not self.can_approve:
            return False
        if not self.counts or sum(count for _, count in self.counts) != len(self.paths):
            return False
        return all(_larger_copy(old, picture) for old, _ in self.counts)

    @property
    def reason(self) -> str:
        """Why the folder stands in its chip, in one or two plain sentences."""

        if self.left_out:
            return words.FOLDER_ART_UNSURE()
        if failed := self.facts.get("unread"):
            if failed == "unreachable":
                return words.FOLDER_ART_ROOT_AWAY()
            return words.FOLDER_ART_FOLDER_UNREAD(reason=str(self.facts["unread_message"]))
        if self.mixed_albums:
            return self._shared_reason()
        if self.facts["manual_lane"]:
            return words.FOLDER_ART_BY_HAND()
        if self.too_many_tracks:
            return words.FOLDER_ART_TOO_MANY(value=MAX_REVIEW_TRACKS)
        if unread := self.unread_files or int(self.facts["unread_track_count"]):
            return words.FOLDER_ART_FILES_UNREAD(n=unread)
        if self.facts["classification"] == "no_audio":
            return words.FOLDER_ART_NO_TRACKS()
        if not self.can_choose:
            return words.FOLDER_ART_NOT_ONE()
        picture = self.proposed
        if picture is None:
            return words.FOLDER_ART_MISSING()
        if self.below_size:
            message = (
                words.FOLDER_ART_BEST_HAS if self.now_matches_all else words.FOLDER_ART_BEST_SMALL
            )
            return message(size=picture.sides, value=self.preferred_pixels)
        if self.now_matches_all:
            return words.FOLDER_ART_ALREADY()
        if len(self.counts) > 1:
            return words.FOLDER_ART_TRACKS_DIFFER()
        if not self.counts:
            return words.FOLDER_ART_TRACKS_NONE()
        if without := len(self.paths) - self.counts[0][1]:
            return words.FOLDER_ART_TRACKS_SOME(n=without)
        if self.now is not None and self.now.short_side < self.preferred_pixels:
            return words.FOLDER_ART_UNDER(value=self.preferred_pixels)
        return words.FOLDER_ART_LOOK()

    def _shared_reason(self) -> str:
        if self.facts["manual_lane"]:
            message = words.FOLDER_ART_SHARED_MANUAL
        elif self.facts["eligible_for_quarantine"] or self.facts.get("art_files"):
            message = words.FOLDER_ART_SHARED_WHY
        else:
            message = words.FOLDER_ART_SHARED_GONE
        text = message(folder=str(self.folder), n=int(self.facts["album_count"]))
        if self.finding == "not_repairable" and not self.facts.get("art_files"):
            without = int(self.facts["albums_without_embedded_cover"])
            text += " " + words.FOLDER_ART_SHARED_WITHOUT(n=without)
        return text


def review_of(row: ToolRow | None) -> FolderReview | None:
    """The folder a result stands for. After a write that could not check it again, it says so
    and takes no decision."""

    if row is None or not isinstance(row.payload, FolderReview):
        return None
    return replace(row.payload, left_out=True) if row.left_out else row.payload


def _larger_copy(old: FolderPicture, new: FolderPicture) -> bool:
    before, after = old.fact[1], new.fact[1]
    return (
        new.pixels > old.pixels
        and before is not None
        and after is not None
        and hash_distance(before, after) <= MATCH_DISTANCE
    )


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
            raise ValueError(words.FOLDER_ART_CHANGED_SINCE())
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


def _front_cover(path: Path) -> tuple[str, bytes, str]:
    """A track's front cover: the digest of its bytes, the bytes and their type. The digest is
    empty without a cover and "refused" for one that the reader refuses. A file that can't be
    opened raises ``OSError``."""

    try:
        image = read_front_picture(path)
    except (MutagenError, ValueError, TypeError, IndexError, KeyError, EOFError) as error:
        if (opening := opening_failure(error)) is not None:
            raise opening from error
        return "refused", b"", ""
    if image is None:
        return "", b"", ""
    data = bytes(image.data)
    return sha256(data).hexdigest(), data, str(image.mime_type)


def _read_cover(path: Path, known: Mapping[str, FolderPicture]) -> tuple[str, FolderPicture | None]:
    """A track's cover as the check keeps it: its digest, also of a picture that can't be shown,
    and the picture."""

    try:
        digest, data, mime = _front_cover(path)
    except OSError:
        return "unread", None
    if not data:
        return digest, None
    previous = known.get(digest)
    if previous is not None:
        return digest, replace(previous, path=path, kind="embedded")
    return digest, _picture(path, "embedded", data, mime)


def changed_tracks(review: FolderReview) -> tuple[Path, ...]:
    """The tracks whose cover is not the one the check showed (0.9.9). A file that can't be read
    now raises ``OSError``: nobody knows then whether it changed."""

    with ThreadPoolExecutor(max_workers=8, thread_name_prefix="folder-art-same") as pool:
        now = pool.map(_front_cover, review.paths)
        return tuple(
            path
            for path, before, (after, *_) in zip(review.paths, review.seen, now, strict=True)
            if before != after
        )


def build_folder_review(
    session: SessionFactory,
    item: Mapping[str, Any],
    settings: UserSettings,
    *,
    listing: FolderListing | None = None,
) -> FolderReview:
    """Compare local images and the audited album's embedded covers, in audit order."""
    folder = Path(item["folder"])
    if item.get("unread"):
        listing = FolderListing(folder, (), ())  # the check could not list it
    auditor = FolderArtAuditService(session, intake_folders=settings.intake_folders)
    listing = listing or auditor.list_folder(folder)
    if listing.error is not None:
        item = unread_folder(folder, listing.error)  # lost since the check listed it
    paths = tuple(path for path, _, _ in listing.audio_files)
    same_album = (
        item["classification"] == "single_album"
        and item["album_count"] == 1
        and not item["manual_lane"]
        and len(paths) <= MAX_REVIEW_TRACKS
    )
    images = [art.path for art in listing.art_files if art.kind != "plex_background"]
    files = [
        picture
        for path in images[:MAX_REVIEW_PICTURES]
        if (picture := read_folder_picture(path)) is not None
    ]
    embedded: dict[str, FolderPicture] = {}
    # A cover that is the folder's image, too, is not decoded and kept twice.
    known = {picture.digest: picture for picture in files}
    counts: Counter[str] = Counter()
    seen: list[str] = []
    if same_album:
        for path in paths:
            digest, picture = _read_cover(path, known)
            seen.append(digest)
            if picture is not None:
                if len(embedded) >= MAX_REVIEW_PICTURES and picture.digest not in embedded:
                    continue
                known.setdefault(picture.digest, picture)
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
    current = bool(matches and now and now.short_side >= settings.reviewed_cover_min_pixels)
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
            _digest, picture = _read_cover(path, posters)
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
        decision="current" if current else "waiting",
        seen=tuple(seen),
        keeps_backup=settings.backup_strategy == "full_file",
        # An image that can't be read may be another one than the tracks have.
        unread_files=seen.count("unread") or (len(images) - len(files) if current else 0),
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
