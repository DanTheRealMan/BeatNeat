"""Artwork provenance for an exact MusicBrainz artist."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import quote

from beatneat.domain.release_identity import canonical_uuid
from beatneat.providers.artwork_policy import (
    FANART_TV_ARTIST_IMAGE_POLICY,
    THEAUDIODB_ARTIST_IMAGE_POLICY,
)
from beatneat.providers.wikimedia import COMMONS_FILE_PAGE, WIKIMEDIA_IMAGE_POLICY, CommonsImage

_POLICIES = {
    "fanarttv": FANART_TV_ARTIST_IMAGE_POLICY,
    "theaudiodb": THEAUDIODB_ARTIST_IMAGE_POLICY,
    "wikimedia": WIKIMEDIA_IMAGE_POLICY,
}
_SOURCE_NAMES = {
    "fanarttv": "Fanart.tv",
    "theaudiodb": "TheAudioDB",
    "wikimedia": "Wikimedia Commons",
}

UNKNOWN_ARTIST_LICENCE = "Licence not stated"
UNSPECIFIED_CC_LICENCE = "Creative Commons (terms unspecified)"


@dataclass(frozen=True, slots=True)
class ArtistImage:
    artist_id: str
    provider: str
    image_url: str
    source_url: str
    thumbnail_url: str
    license_name: str | None = None
    license_url: str | None = None
    author: str | None = None
    credit: str | None = None
    original_source_url: str | None = None
    attribution_required: bool | None = None
    restrictions: str | None = None
    title: str | None = None
    license_restricted: bool = False

    def __post_init__(self) -> None:
        identity = canonical_uuid(self.artist_id)
        policy = _POLICIES.get(self.provider)
        if (
            identity is None
            or identity != self.artist_id
            or policy is None
            or not all(
                isinstance(value, str) and policy.permits(value)
                for value in (self.image_url, self.thumbnail_url)
            )
            or not isinstance(self.source_url, str)
            or not self.source_url.startswith("https://")
            or len(self.source_url) > 2048
            or not all(
                value is None or (isinstance(value, str) and len(value) <= 2048)
                for value in (
                    self.license_name,
                    self.license_url,
                    self.author,
                    self.credit,
                    self.original_source_url,
                    self.restrictions,
                    self.title,
                )
            )
            or (
                self.attribution_required is not None
                and type(self.attribution_required) is not bool
            )
            or type(self.license_restricted) is not bool
        ):
            raise ValueError("The artist image provenance is invalid.")

    @property
    def selection_id(self) -> str:
        """Bind the selected image, its identity and the displayed licence evidence."""
        data = json.dumps(asdict(self), ensure_ascii=True, sort_keys=True)
        return hashlib.sha256(data.encode()).hexdigest()

    @property
    def provider_name(self) -> str:
        return _SOURCE_NAMES[self.provider]

    @property
    def license_label(self) -> str:
        return self.license_name or UNKNOWN_ARTIST_LICENCE

    @property
    def has_stated_license(self) -> bool:
        return self.license_name not in {None, UNKNOWN_ARTIST_LICENCE, UNSPECIFIED_CC_LICENCE}

    def document(self) -> dict[str, Any]:
        return {**asdict(self), "selection_id": self.selection_id}

    @classmethod
    def from_commons(cls, artist_id: str, image: CommonsImage) -> ArtistImage:
        return cls(
            artist_id=artist_id,
            provider="wikimedia",
            image_url=image.original_url,
            thumbnail_url=image.image_url,
            source_url=COMMONS_FILE_PAGE + quote(image.title.replace(" ", "_"), safe=":"),
            license_name=image.license_name if image.license_class != "unknown" else None,
            license_url=image.license_url,
            author=image.author,
            credit=image.credit,
            attribution_required=image.attribution_required,
            restrictions=image.restrictions,
            title=image.title.removeprefix("File:"),
            license_restricted=image.license_class == "non_free",
        )
