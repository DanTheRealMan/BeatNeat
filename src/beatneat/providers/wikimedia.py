"""Free-licensed images from Wikimedia Commons for representative covers (0.7.86).

Two reads, both on the public MediaWiki API of commons.wikimedia.org (no key; a descriptive
User-Agent as the Wikimedia user-agent policy asks; one request per second through the shared
rate limiter; JSON cached like every provider read):

* :meth:`WikimediaCommonsGateway.search_images`: a full-text search of the File namespace
  restricted to bitmaps (``filetype:bitmap``), with each hit's image information and licence
  metadata in the same request;
* :meth:`WikimediaCommonsGateway.file_images`: the image information of named files (a
  Wikidata item's image, P18).

Every image carries its licence as Commons states it (``LicenseShortName``, ``License``,
``LicenseUrl``, ``AttributionRequired``, ``Restrictions``) and its author as plain text.
:func:`license_class` sorts the licence into public domain, CC0, attribution (CC BY and the
like), share-alike (CC BY-SA, GFDL, Free Art) or unknown/non-free; :func:`license_allowed`
applies the setting ``representative_cover_license`` (``free``: every free licence;
``free_no_share_alike``; ``public_domain``: public domain and CC0 only). An image whose licence
is unknown or non-free is never offered. Maps, flags, logos, diagrams, coats of arms and
signatures are skipped (they represent nothing a cover would show), as are images under 200
pixels on the short side or more than twice as wide as high (or high as wide).

The image a cover uses is a rendition of at most ``thumb_width`` pixels wide (the original when
it is smaller), on ``upload.wikimedia.org`` or ``thumb.wikimedia.org`` under
``/wikipedia/commons/`` (``WIKIMEDIA_IMAGE_POLICY``); the analytics query the API appends
(``?utm_source=...``) is dropped, so an address names only the image.
"""

from __future__ import annotations

import hashlib
import html
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal, cast
from urllib.parse import quote, urlencode, urlsplit

from beatneat import __version__
from beatneat.providers.cache import ProviderCache
from beatneat.providers.http import (
    HttpRequest,
    JsonHttpClient,
    ProviderResponseError,
    RedirectPolicy,
)

COMMONS_API_URL: Final = "https://commons.wikimedia.org/w/api.php"
COMMONS_FILE_PAGE: Final = "https://commons.wikimedia.org/wiki/"
WIKIMEDIA_PROVIDER: Final = "wikimedia"
WIKIMEDIA_PROVIDER_NAME: Final = "Wikimedia Commons"
_USER_AGENT = (
    f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat; "
    "representative cover search)"
)
# Originals on upload.wikimedia.org; renditions (thumbnails) on thumb.wikimedia.org since 2025.
WIKIMEDIA_IMAGE_POLICY: Final = RedirectPolicy(
    allowed_hosts=frozenset({"upload.wikimedia.org", "thumb.wikimedia.org"}),
    allowed_path_prefixes=("/wikipedia/commons/",),
    maximum_redirects=1,
)
_MAX_RESULTS: Final = 20
_MAX_TITLES: Final = 20
_MAX_TEXT: Final = 500
_MIN_SHORT_SIDE: Final = 200
_MAX_ASPECT: Final = 2.0
_NEGATIVE_CACHE_HOURS: Final = 6
_IMAGE_TYPES: Final = frozenset({"image/jpeg", "image/png", "image/webp"})
_EXTMETADATA: Final = (
    "LicenseShortName|License|LicenseUrl|UsageTerms|Artist|Credit|AttributionRequired|"
    "Copyrighted|Restrictions|NonFree|ObjectName"
)
# File names of images that represent nothing a cover would show.
_SKIPPED_NAMES = re.compile(
    r"(?<![a-z])(?:map|maps|locator|location|flag|flags|coat of arms|logo|logos|diagram|chart|"
    r"signature|seal|icon|blank|plan|scheme|graph|template|stub|screenshot)(?![a-z])",
    re.IGNORECASE,
)
_TAG = re.compile(r"<[^>]*>")

type LicenseClass = Literal[
    "public_domain", "cc0", "attribution", "share_alike", "non_free", "unknown"
]
type LicenseFilter = Literal["free", "free_no_share_alike", "public_domain"]
LICENSE_FILTERS: Final[dict[str, frozenset[str]]] = {
    "free": frozenset({"public_domain", "cc0", "attribution", "share_alike"}),
    "free_no_share_alike": frozenset({"public_domain", "cc0", "attribution"}),
    "public_domain": frozenset({"public_domain", "cc0"}),
}


@dataclass(frozen=True, slots=True)
class CommonsImage:
    """One Commons file: the rendition a cover uses, its licence and its author."""

    title: str
    image_url: str
    width: int
    height: int
    original_url: str
    original_width: int
    original_height: int
    mime: str
    description_url: str
    license_class: LicenseClass
    license_name: str | None = None
    license_url: str | None = None
    author: str | None = None
    credit: str | None = None
    attribution_required: bool | None = None
    restrictions: str | None = None
    rank: int = 0
    description: str | None = None

    @property
    def image_id(self) -> int:
        """A stable positive id for the file (its title)."""

        digest = hashlib.sha256(f"wikimedia:{self.title}".encode()).digest()
        return int.from_bytes(digest[:7], "big") + 1

    @property
    def short_side(self) -> int:
        return min(self.width, self.height)

    def attribution(self) -> str:
        """The credit line: ``"<file>" by <author>, <licence> (Wikimedia Commons)``."""

        text = f'"{self.title.removeprefix("File:")}"'
        if self.author:
            text += f" by {self.author}"
        if self.license_name:
            text += f", {self.license_name}"
        return text + " (Wikimedia Commons)"

    def document(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "image_url": self.image_url,
            "width": self.width,
            "height": self.height,
            "original_url": self.original_url,
            "original_width": self.original_width,
            "original_height": self.original_height,
            "mime": self.mime,
            "description_url": self.description_url,
            "license_class": self.license_class,
            "license_name": self.license_name,
            "license_url": self.license_url,
            "author": self.author,
            "credit": self.credit,
            "attribution_required": self.attribution_required,
            "restrictions": self.restrictions,
            "rank": self.rank,
            **({"description": self.description} if self.description else {}),
        }


def license_class(code: str | None, short_name: str | None, *, non_free: bool) -> LicenseClass:
    """Sort a Commons licence (its ``License`` code and ``LicenseShortName``) into a class."""

    if non_free:
        return "non_free"
    text = " ".join(part for part in (code, short_name) if part).casefold()
    if not text:
        return "unknown"
    if re.search(r"(?<![a-z])(?:nc|nd|non-?commercial|no ?derivs?|fair use)(?![a-z])", text):
        return "non_free"
    if "cc0" in text or "cc-zero" in text:
        return "cc0"
    if re.search(r"(?<![a-z])pd(?![a-z])|public domain|pd-", text):
        return "public_domain"
    if re.search(r"by-sa|by sa|gfdl|free art|fal(?![a-z])|art libre|odbl|copyleft", text):
        return "share_alike"
    if re.search(
        r"cc-by|cc by|(?<![a-z])attribution|ogl|open government|copyrighted free use", text
    ):
        return "attribution"
    return "unknown"


def license_allowed(value: LicenseClass, policy: str) -> bool:
    """Whether a licence class passes ``representative_cover_license``."""

    allowed = LICENSE_FILTERS.get(policy)
    if allowed is None:
        raise ValueError(f"Unknown representative cover licence filter: {policy}")
    return value in allowed


def wikimedia_image_url_permitted(url: str) -> bool:
    """Whether ``url`` is a Commons image (``upload`` or ``thumb.wikimedia.org``)."""

    return WIKIMEDIA_IMAGE_POLICY.permits(url)


class WikimediaCommonsGateway:
    """Search Commons for free-licensed bitmaps and read named files' image information."""

    provider_name = WIKIMEDIA_PROVIDER_NAME

    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        cache: ProviderCache,
        now: Callable[[], datetime],
        cache_days: int | None = 30,
        thumb_width: int = 1280,
    ) -> None:
        if cache_days is not None and cache_days < 1:
            raise ValueError("Wikimedia Commons cache duration must be at least one day.")
        if http_client.requests_per_second > 1.0:
            raise ValueError("Wikimedia Commons reads allow at most one request per second.")
        if not 300 <= thumb_width <= 3000:
            raise ValueError("Commons cover renditions are 300-3,000 pixels wide.")
        self._http_client = http_client
        self._cache = cache
        self._now = now
        self._cache_days = cache_days
        self._thumb_width = thumb_width

    def search_images(
        self,
        query: str,
        *,
        limit: int = 8,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[CommonsImage, ...]:
        """Commons bitmaps whose text matches ``query``, in search rank (cached)."""
        return self._search(query, limit=limit, is_cancelled=is_cancelled)

    def search_show_posters(
        self, query: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> tuple[CommonsImage, ...]:
        """Read bounded file evidence, including the description of each possible poster."""
        return self._search(query, limit=12, is_cancelled=is_cancelled, poster=True)

    def _search(
        self,
        query: str,
        *,
        limit: int,
        is_cancelled: Callable[[], bool] | None,
        poster: bool = False,
    ) -> tuple[CommonsImage, ...]:
        if not 1 <= limit <= _MAX_RESULTS:
            raise ValueError(f"Commons searches return 1-{_MAX_RESULTS} images.")
        clean = " ".join(str(query or "").split())
        if not clean or len(clean) > 200:
            return ()
        key = ("commons-poster:v1:" if poster else "commons-search:v1:") + hashlib.sha256(
            f"{clean.casefold()}\0{limit}\0{self._thumb_width}".encode()
        ).hexdigest()
        return self._cached(
            key,
            {
                "generator": "search",
                "gsrsearch": f"{clean} filetype:bitmap",
                "gsrnamespace": "6",
                "gsrlimit": str(limit),
            },
            is_cancelled=is_cancelled,
            poster=poster,
        )

    def file_images(
        self,
        file_names: Sequence[str],
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[CommonsImage, ...]:
        """The image information of named Commons files (``Name.jpg`` or ``File:Name.jpg``)."""

        titles = tuple(
            dict.fromkeys(
                name if name.startswith("File:") else f"File:{name}"
                for name in (" ".join(str(item).split()) for item in file_names)
                if name and len(name) <= 250 and "|" not in name
            )
        )[:_MAX_TITLES]
        if not titles:
            return ()
        key = (
            "commons-files:v1:"
            + hashlib.sha256(("\0".join(titles) + f"\0{self._thumb_width}").encode()).hexdigest()
        )
        return self._cached(key, {"titles": "|".join(titles)}, is_cancelled=is_cancelled)

    def _cached(
        self,
        key: str,
        selection: Mapping[str, str],
        *,
        is_cancelled: Callable[[], bool] | None,
        poster: bool = False,
    ) -> tuple[CommonsImage, ...]:
        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider=WIKIMEDIA_PROVIDER, key=key, now=timestamp)
        if cached is not None:
            return _images_from_cache(cached.payload)
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=COMMONS_API_URL
                + "?"
                + urlencode(
                    {
                        "action": "query",
                        "format": "json",
                        "formatversion": "2",
                        **selection,
                        "prop": "imageinfo",
                        "iiprop": "url|size|mime|extmetadata",
                        "iiurlwidth": str(self._thumb_width),
                        "iiextmetadatafilter": (
                            _EXTMETADATA + "|ImageDescription" if poster else _EXTMETADATA
                        ),
                        "iiextmetadatalanguage": "en",
                    }
                ),
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=20,
                is_cancelled=is_cancelled,
            )
        )
        images = parse_commons_images(payload)
        self._cache.upsert(
            provider=WIKIMEDIA_PROVIDER,
            key=key,
            payload={"images": [image.document() for image in images]},
            retrieved_at=timestamp,
            expires_at=(
                timestamp + timedelta(hours=_NEGATIVE_CACHE_HOURS)
                if not images
                else None
                if self._cache_days is None
                else timestamp + timedelta(days=self._cache_days)
            ),
        )
        return images


def parse_commons_images(payload: Mapping[str, object]) -> tuple[CommonsImage, ...]:
    """The usable images of a MediaWiki ``query`` response (formatversion 2), by rank."""

    if "error" in payload:
        raise ProviderResponseError("Wikimedia Commons returned an API error.")
    query = payload.get("query")
    if query is None:
        return ()
    if not isinstance(query, Mapping):
        raise ProviderResponseError("Wikimedia Commons query response is invalid.")
    pages = query.get("pages", [])
    if not isinstance(pages, list) or len(pages) > _MAX_RESULTS:
        raise ProviderResponseError("Wikimedia Commons pages are invalid or too many.")
    images: list[CommonsImage] = []
    for position, page in enumerate(pages):
        if not isinstance(page, Mapping):
            raise ProviderResponseError("Wikimedia Commons page is invalid.")
        image = _page_image(page, position)
        if image is not None:
            images.append(image)
    return tuple(sorted(images, key=lambda item: (item.rank, item.title)))


def _page_image(page: Mapping[str, object], position: int) -> CommonsImage | None:
    title = page.get("title")
    infos = page.get("imageinfo")
    if not isinstance(title, str) or not title.startswith("File:") or len(title) > 260:
        return None
    if not isinstance(infos, list) or not infos or not isinstance(infos[0], Mapping):
        return None
    info = cast(Mapping[str, object], infos[0])
    mime = info.get("mime")
    original_url = _image_address(info.get("url"))
    width, height = info.get("width"), info.get("height")
    if (
        not isinstance(mime, str)
        or mime.casefold() not in _IMAGE_TYPES
        or not isinstance(original_url, str)
        or not _positive(width)
        or not _positive(height)
    ):
        return None
    original_width, original_height = cast(int, width), cast(int, height)
    thumb_url = _image_address(info.get("thumburl"))
    thumb_width, thumb_height = info.get("thumbwidth"), info.get("thumbheight")
    if (
        isinstance(thumb_url, str)
        and _positive(thumb_width)
        and _positive(thumb_height)
        and cast(int, thumb_width) < original_width
    ):
        image_url, rendition_width, rendition_height = (
            thumb_url,
            cast(int, thumb_width),
            cast(int, thumb_height),
        )
    else:
        image_url, rendition_width, rendition_height = (
            original_url,
            original_width,
            original_height,
        )
    if not (
        wikimedia_image_url_permitted(image_url) and wikimedia_image_url_permitted(original_url)
    ):
        return None
    short = min(rendition_width, rendition_height)
    long = max(rendition_width, rendition_height)
    if short < _MIN_SHORT_SIDE or long / short > _MAX_ASPECT:
        return None
    if _SKIPPED_NAMES.search(title.removeprefix("File:").replace("_", " ")):
        return None
    metadata = info.get("extmetadata")
    fields = metadata if isinstance(metadata, Mapping) else {}
    license_name = _metadata_text(fields, "LicenseShortName")
    code = _metadata_text(fields, "License")
    non_free = (_metadata_text(fields, "NonFree") or "").casefold() in {"true", "1", "yes"}
    attribution = (_metadata_text(fields, "AttributionRequired") or "").casefold()
    index = page.get("index")
    description_url = info.get("descriptionurl")
    return CommonsImage(
        title=title,
        image_url=image_url,
        width=rendition_width,
        height=rendition_height,
        original_url=original_url,
        original_width=original_width,
        original_height=original_height,
        mime=mime.casefold(),
        description_url=(
            description_url
            if isinstance(description_url, str) and description_url.startswith("https://")
            else COMMONS_FILE_PAGE + quote(title.replace(" ", "_"))
        ),
        license_class=license_class(code, license_name, non_free=non_free),
        license_name=license_name,
        license_url=_https(_metadata_text(fields, "LicenseUrl")),
        author=_metadata_text(fields, "Artist"),
        credit=_metadata_text(fields, "Credit"),
        attribution_required=(
            True if attribution == "true" else False if attribution == "false" else None
        ),
        restrictions=_metadata_text(fields, "Restrictions"),
        rank=index if isinstance(index, int) and not isinstance(index, bool) else position + 1,
        description=_metadata_text(fields, "ImageDescription"),
    )


def _image_address(value: object) -> str | None:
    """An image URL without its query and fragment (the API adds ``utm_*`` analytics)."""

    if not isinstance(value, str) or len(value) > 2048:
        return None
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.hostname:
        return None
    return parsed._replace(query="", fragment="").geturl()


def _images_from_cache(payload: Mapping[str, object]) -> tuple[CommonsImage, ...]:
    raw = payload.get("images")
    if not isinstance(raw, list):
        return ()
    images: list[CommonsImage] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        try:
            image = CommonsImage(**{key: item[key] for key in item if key in _FIELDS})
        except (TypeError, ValueError):
            continue
        if wikimedia_image_url_permitted(image.image_url):
            images.append(image)
    return tuple(images)


_FIELDS: Final = frozenset(CommonsImage.__dataclass_fields__)


def _metadata_text(fields: Mapping[str, object], name: str) -> str | None:
    entry = fields.get(name)
    value = entry.get("value") if isinstance(entry, Mapping) else None
    if not isinstance(value, str):
        return None
    text = " ".join(html.unescape(_TAG.sub(" ", value)).split())
    return text[:_MAX_TEXT] or None


def _https(value: str | None) -> str | None:
    if value is None:
        return None
    parsed = urlsplit(value if not value.startswith("//") else "https:" + value)
    if parsed.scheme not in {"https", "http"} or not parsed.hostname:
        return None
    return parsed._replace(scheme="https").geturl()[:_MAX_TEXT]


def _positive(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value <= 100_000


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


__all__ = [
    "COMMONS_API_URL",
    "LICENSE_FILTERS",
    "WIKIMEDIA_IMAGE_POLICY",
    "WIKIMEDIA_PROVIDER",
    "WIKIMEDIA_PROVIDER_NAME",
    "CommonsImage",
    "LicenseClass",
    "LicenseFilter",
    "WikimediaCommonsGateway",
    "license_allowed",
    "license_class",
    "parse_commons_images",
    "wikimedia_image_url_permitted",
]
