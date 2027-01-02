"""Cover facts and how an album's pictures are compared (0.8.14: cover facts).

A track's cover facts (:class:`CoverFacts`) say what its embedded picture is: its pixel size, its
bytes and type, the SHA-256 of its bytes and its 64-bit difference hash (dHash). They are read by
``application/cover_fact_reader`` and stored per inventory record (``db/cover_facts_repository``).

:func:`summarize_pictures` is the album rule behind the Albums view's *Mixed covers* and *Small
cover*:

* **Picture identity.** The album's covered tracks (status ``picture``) are grouped by picture:
  the same SHA-256 is the same picture, and so are two pictures whose difference hashes are within
  ``MATCH_DISTANCE`` bits (re-encodes and resized copies of one picture, as
  ``plex_poster_state.majority_cover`` groups an album's covers). The groups form greedily:
  renditions are taken most-carried first, and each joins the first group whose first rendition's
  hash is within the distance. A picture whose pixels do not decode (no hash) is the same picture
  only as its exact bytes.
* **Mixed** is more than one group.
* **Short side** is the majority picture's shorter side: the group most covered tracks carry
  (ties: the group with the larger picture), and within it the rendition most of its tracks carry
  (ties: the larger rendition). A re-encoded copy most tracks carry at 300 px is what those files
  hold, even when one track carries a larger copy of the same picture.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Final, Literal

# How many bits two difference hashes may differ in and still be one picture
# (plex_poster_state.MATCH_DISTANCE, kept equal by a test).
MATCH_DISTANCE: Final = 8
# Stored with every fact row: a change to what or how facts are read bumps it, and rows of an
# older version stop being current (they are read again).
# Version 1 stays: migration 0199 marks stale only the Matroska rows that an earlier reader
# could have stored as an unreadable tag, so the rest of the library is not read again.
FACTS_VERSION: Final = 1

type CoverFactStatus = Literal["picture", "no_picture", "picture_unreadable", "tag_unreadable"]
STATUSES: Final[tuple[CoverFactStatus, ...]] = (
    "picture",
    "no_picture",
    "picture_unreadable",
    "tag_unreadable",
)


@dataclass(frozen=True, slots=True)
class CoverFacts:
    """What one file's embedded picture is."""

    status: CoverFactStatus
    width: int | None = None
    height: int | None = None
    byte_count: int | None = None
    mime_type: str | None = None
    sha256: str | None = None
    fingerprint: str | None = None

    @property
    def short_side(self) -> int | None:
        if self.width is None or self.height is None:
            return None
        return min(self.width, self.height)

    @property
    def covered(self) -> bool:
        """A picture whose facts were read (it takes part in the album comparison)."""

        return self.status == "picture" and self.sha256 is not None

    def document(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "width": self.width,
            "height": self.height,
            "bytes": self.byte_count,
            "mime_type": self.mime_type,
            "sha256": self.sha256,
            "fingerprint": self.fingerprint,
        }


@dataclass(frozen=True, slots=True)
class PictureSummary:
    """An album's pictures compared (see the module)."""

    covered: int
    groups: tuple[int, ...]
    short_side: int | None
    width: int | None
    height: int | None

    @property
    def mixed(self) -> bool:
        return len(self.groups) > 1


def pixel_size(width: object, height: object, *, unit: bool = True) -> str:
    suffix = " px" if unit else ""
    return f"{width} \u00d7 {height}{suffix}"


def hash_distance(left: str, right: str) -> int:
    """Bits that differ between two 64-bit difference hashes (16 hex digits each)."""

    return (int(left, 16) ^ int(right, 16)).bit_count()


def _same(left: int | None, right: int | None, distance: int) -> bool:
    return left is not None and right is not None and (left ^ right).bit_count() <= distance


@dataclass(frozen=True, slots=True)
class PictureRendition:
    """One distinct picture (one SHA-256) of an album and how many covered tracks carry it."""

    sha256: str
    count: int
    hash_value: int | None
    width: int
    height: int
    byte_count: int

    @property
    def pixels(self) -> int:
        return self.width * self.height

    @property
    def short_side(self) -> int:
        return min(self.width, self.height)


# One covered track's picture, as the album comparison reads it: (SHA-256, difference hash or
# None, width, height, bytes).
type PictureFact = tuple[str, str | None, int, int, int]


def picture_fact(facts: CoverFacts) -> PictureFact | None:
    """The comparison's view of one track's facts (None: not a covered track)."""

    if not facts.covered or facts.sha256 is None:
        return None
    return (
        facts.sha256,
        facts.fingerprint,
        int(facts.width or 0),
        int(facts.height or 0),
        int(facts.byte_count or 0),
    )


def picture_groups(
    pictures: Iterable[PictureFact], *, distance: int = MATCH_DISTANCE
) -> tuple[tuple[PictureRendition, ...], ...]:
    """The album's pictures grouped as :func:`summarize_pictures` groups them (see the module):
    the groups most covered tracks carry first (ties: the larger picture), each group's
    renditions most carried first (ties: the larger)."""

    counts: Counter[str] = Counter()
    first: dict[str, PictureFact] = {}
    for picture in pictures:
        counts[picture[0]] += 1
        first.setdefault(picture[0], picture)
    renditions = [
        PictureRendition(
            sha256=sha,
            count=count,
            hash_value=None if first[sha][1] is None else int(str(first[sha][1]), 16),
            width=first[sha][2],
            height=first[sha][3],
            byte_count=first[sha][4],
        )
        for sha, count in counts.items()
    ]
    renditions.sort(key=lambda item: (-item.count, -item.pixels, -item.byte_count, item.sha256))
    groups: list[list[PictureRendition]] = []
    for rendition in renditions:
        for group in groups:
            if _same(group[0].hash_value, rendition.hash_value, distance):
                group.append(rendition)
                break
        else:
            groups.append([rendition])

    def largest(group: list[PictureRendition]) -> int:
        return max(item.pixels for item in group)

    groups.sort(key=lambda group: (-sum(item.count for item in group), -largest(group)))
    return tuple(tuple(group) for group in groups)


def matching_hashes(left: str, right: str, *, distance: int = MATCH_DISTANCE) -> bool:
    """Compare two known fingerprints by the album grouping rule, without assuming equal bytes."""
    return (
        len(picture_groups((("a", left, 0, 0, 0), ("b", right, 0, 0, 0)), distance=distance)) == 1
    )


def summarize_pictures(
    pictures: Iterable[PictureFact], *, distance: int = MATCH_DISTANCE
) -> PictureSummary:
    """Compare the pictures of one album's covered tracks (see the module)."""

    listed = list(pictures)
    if not listed:
        return PictureSummary(0, (), None, None, None)
    first = listed[0]
    if all(picture[0] == first[0] for picture in listed):
        _sha, _hash, width, height, _bytes = first
        return PictureSummary(len(listed), (len(listed),), min(width, height), width, height)
    groups = picture_groups(listed, distance=distance)
    majority = groups[0]
    chosen = max(majority, key=lambda item: (item.count, item.pixels, item.byte_count))
    return PictureSummary(
        covered=len(listed),
        groups=tuple(sum(item.count for item in group) for group in groups),
        short_side=min(chosen.width, chosen.height),
        width=chosen.width,
        height=chosen.height,
    )


__all__ = [
    "FACTS_VERSION",
    "MATCH_DISTANCE",
    "STATUSES",
    "CoverFactStatus",
    "CoverFacts",
    "PictureFact",
    "PictureRendition",
    "PictureSummary",
    "hash_distance",
    "picture_fact",
    "picture_groups",
    "summarize_pictures",
]
