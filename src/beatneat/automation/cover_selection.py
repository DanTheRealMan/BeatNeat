"""Evidence for automatic front covers. No settings or permissions are inferred here."""

from __future__ import annotations

from io import BytesIO

from PIL import Image

from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery, is_front_cover
from beatneat.automation.reviewed_cover_evidence import (
    REENCODED_GREY_TOLERANCE,
    REENCODED_PIN_TOLERANCE,
    cover_fingerprint,
    grey_difference,
)
from beatneat.domain.cover_facts import matching_hashes


def exact_front(discovery: ArtworkDiscovery, release_id: str) -> ArtworkCandidate | None:
    """A unique approved primary front actually listed by this exact release.

    A shared discovery can contain other editions, a compilation, local files or a poster.
    Even a better-ranked image of the same title is not evidence for this release.
    """

    release = discovery.release
    if not release_id or release is None or release.release_id != release_id:
        return None
    fronts = [
        candidate
        for candidate in discovery.candidates
        if candidate.image.provider_key == "coverartarchive"
        and candidate.image.approved
        and candidate.image.front
        and is_front_cover(candidate.image)
        and not candidate.another_act
        and not candidate.non_original
        and candidate.image in release.images
        and candidate.thumbnail is not None
    ]
    if len(fronts) != 1:
        return None
    chosen = fronts[0]
    if (
        sum(
            item.image.provider_key == chosen.image.provider_key
            and item.image.image_id == chosen.image.image_id
            for item in discovery.candidates
        )
        != 1
    ):
        return None
    return chosen


def same_picture(left: bytes, right: bytes) -> bool:
    """Require agreement in shape, structure and colour before comparing resolutions."""

    if left == right:
        return True
    a, b = cover_fingerprint(left), cover_fingerprint(right)
    if (
        a is None
        or b is None
        or abs(a.width * b.height - b.width * a.height) > a.width * b.height * 0.01
        or not matching_hashes(
            a.perceptual_hash, b.perceptual_hash, distance=REENCODED_PIN_TOLERANCE
        )
        or grey_difference(a, b) > 2 * REENCODED_GREY_TOLERANCE
        or max(a.grey) - min(a.grey) < 16
    ):
        return False

    def colours(data: bytes) -> bytes:
        with Image.open(BytesIO(data)) as picture:
            return picture.convert("RGB").resize((16, 16), Image.Resampling.LANCZOS).tobytes()

    return all(
        abs(first - second) <= REENCODED_GREY_TOLERANCE
        for first, second in zip(colours(left), colours(right), strict=True)
    )


def replacement_reason(rule: str, current: bytes, proposed: bytes, *, weaker: bool) -> str | None:
    """Called only after the proposed image passed the original-release check."""

    old, new = cover_fingerprint(current), cover_fingerprint(proposed)
    if old is None or new is None or current == proposed:
        return None
    if rule == "better_quality":
        if old.width < new.width and old.height < new.height and same_picture(current, proposed):
            return rule
    elif rule == "higher_confidence" and weaker and not same_picture(current, proposed):
        return rule
    return None
