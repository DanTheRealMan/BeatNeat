"""What marks a cover as representative, and the journal mark of a cover to upgrade (0.7.86).

A representative cover is an image that stands in for a release's front when no original front
exists anywhere: the act's own album closest in time
(``artist_album``), a photo of the act (``artist_photo``), a free-licensed image of what the
title, album or artist names (``keyword_image``) or a locally generated text cover
(``generated_text_cover``). It is never claimed as the original front: its image is typed
``("Representative", <kind>)`` and not ``front``, discovery reports ``representative: true``,
and the artwork journal records the mark (``cover_marker``) so a later run can tell it from an
original and look for one.

A reviewed cover under the preferred minimum size that was embedded because nothing larger was
offered (setting ``reviewed_cover_below_minimum``) is marked the same way, so the cover-upgrade
re-check also looks for a larger original later.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, Final, Literal

SHOW_POSTER_KIND: Final = "show_poster"
type RepresentativeKind = Literal[
    "artist_album", "artist_photo", "keyword_image", "generated_text_cover", "show_poster"
]
REPRESENTATIVE_KINDS: Final[tuple[str, ...]] = (
    "artist_album",
    "artist_photo",
    "keyword_image",
    "generated_text_cover",
    SHOW_POSTER_KIND,
)
# The kinds a search finds (the generated cover is drawn, setting representative_cover_generated).
SEARCHED_KINDS: Final[tuple[str, ...]] = REPRESENTATIVE_KINDS[:3]
DEFAULT_SEARCHED_KINDS: Final[tuple[str, ...]] = SEARCHED_KINDS
# A representative image whose kind nobody named (a reviewer's Wikimedia URL without its kind).
UNSPECIFIED_KIND: Final = "unspecified"
REPRESENTATIVE_TYPE: Final = "Representative"
CONTEXT_PREFIX: Final = "representative:"
MARKER_SCHEMA: Final = 1
KIND_LABELS: Final[dict[str, str]] = {
    "artist_album": "the act's own album",
    "artist_photo": "a photo of the act",
    "keyword_image": "an image of what the words name",
    "generated_text_cover": "a generated text cover",
    SHOW_POSTER_KIND: "the show's poster",
    UNSPECIFIED_KIND: "a representative image",
}


def representative_types(kind: str) -> tuple[str, ...]:
    """The image types of a representative candidate of ``kind``."""

    return (REPRESENTATIVE_TYPE, validated_kind(kind))


def validated_kind(value: object) -> str:
    """``value`` as a representative kind, or ValueError."""

    if isinstance(value, str) and (value in REPRESENTATIVE_KINDS or value == UNSPECIFIED_KIND):
        return value
    raise ValueError("representative_kind is one of " + ", ".join(REPRESENTATIVE_KINDS) + ".")


def optional_kind(value: object) -> str | None:
    """A pin's ``representative_kind`` (None when absent)."""

    return None if value is None else validated_kind(value)


def searched_kinds(values: Iterable[object]) -> tuple[str, ...]:
    """The setting ``representative_cover_kinds``: searched kinds, each once, in order."""

    result: list[str] = []
    for value in values:
        if not isinstance(value, str) or value not in SEARCHED_KINDS:
            raise ValueError(
                "Representative covers: kinds accepts an artist's album cover, an artist "
                "photo or a keyword image. List each kind once in search order."
            )
        if value in result:
            raise ValueError("Representative covers: kinds can list each kind only once.")
        result.append(value)
    return tuple(result)


def representative_kind_of(
    types: Iterable[str], provider_key: str, image_url: str | None = None
) -> str | None:
    """The representative kind of an image, or None for an image that may be an original.

    The image's types say it (``("Representative", kind)``); a generated cover always is one;
    a Wikimedia image (no catalog holds a release's front there) and a Deezer artist picture
    are too, of the kind the pin names or ``unspecified`` / ``artist_photo``.
    """

    names = tuple(types)
    if REPRESENTATIVE_TYPE in names:
        index = names.index(REPRESENTATIVE_TYPE)
        following = names[index + 1] if index + 1 < len(names) else None
        return following if following in REPRESENTATIVE_KINDS else UNSPECIFIED_KIND
    key = provider_key.casefold()
    if key == "generated":
        return "generated_text_cover"
    if key == "wikimedia":
        return UNSPECIFIED_KIND
    if key == "deezer" and image_url is not None and "/images/artist/" in image_url:
        return "artist_photo"
    return None


def cover_marker(
    *,
    representative_kind: str | None = None,
    below_preferred: Mapping[str, int] | None = None,
    allow_small: bool = False,
    source: str | None = None,
) -> dict[str, Any] | None:
    """The journal mark of a cover a later run may replace, or None for an original.

    ``{"schema": 1, "representative": true, "representative_kind": ..., "below_preferred_size":
    {"width", "height", "preferred_minimum"}, "allow_small": true, "source": ...}`` with only the
    keys that apply; ``upgrade_wanted`` is always true.
    """

    if representative_kind is None and below_preferred is None:
        return None
    marker: dict[str, Any] = {"schema": MARKER_SCHEMA, "upgrade_wanted": True}
    if representative_kind is not None:
        marker["representative"] = True
        marker["representative_kind"] = validated_kind(representative_kind)
    if below_preferred is not None:
        marker["below_preferred_size"] = {
            "width": int(below_preferred["width"]),
            "height": int(below_preferred["height"]),
            "preferred_minimum": int(below_preferred["preferred_minimum"]),
        }
    if allow_small:
        marker["allow_small"] = True
    if source:
        marker["source"] = str(source)[:64]
    return marker


def marker_reason(marker: Mapping[str, Any]) -> str:
    """Why a marked cover may be replaced: ``representative``, ``below_preferred_size`` or
    ``representative_below_preferred_size``."""

    representative = bool(marker.get("representative"))
    small = isinstance(marker.get("below_preferred_size"), Mapping)
    if representative and small:
        return "representative_below_preferred_size"
    return "representative" if representative else "below_preferred_size"


__all__ = [
    "CONTEXT_PREFIX",
    "DEFAULT_SEARCHED_KINDS",
    "KIND_LABELS",
    "MARKER_SCHEMA",
    "REPRESENTATIVE_KINDS",
    "REPRESENTATIVE_TYPE",
    "SEARCHED_KINDS",
    "UNSPECIFIED_KIND",
    "RepresentativeKind",
    "cover_marker",
    "marker_reason",
    "optional_kind",
    "representative_kind_of",
    "representative_types",
    "searched_kinds",
    "validated_kind",
]
