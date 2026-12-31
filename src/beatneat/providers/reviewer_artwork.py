"""Reviewer-chosen covers: a local image file or a trusted provider image URL (0.7.52).

Artwork discovery offers only covers that a provider describes for the Review candidate. A live
bootleg ("2004-08-15 Coventry, VT"), a "Test Tones" or a "Comedy" album has none, so the reviewer
names the image instead: a photo the taper put in the show folder, an image the operator prepared,
or a cover found on a trusted provider for another album of the act.

A file is read once, bounded (25 MB), and validated exactly like a provider image: JPEG or PNG by
its byte signature, a complete decode within the decoded-size limits (16,384 px a side, 40 MP).
Its SHA-256 is its identity: a preview binds it and an execution refuses when the file no longer
has it. A URL must be HTTPS on the image hosts of Cover Art Archive, Apple, Deezer or Discogs;
the provider's own image client (allow-list on every redirect and the final address, rate
limit, size limit, decode) fetches it.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat as stat_module
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal
from urllib.parse import unquote, urlsplit

from beatneat.domain.representative_cover import (
    optional_kind,
    representative_kind_of,
    representative_types,
)
from beatneat.providers.artwork import ArtworkImageBytes, validate_artwork_bytes
from beatneat.providers.artwork_policy import (
    REVIEWER_FILE_PROVIDER,
    REVIEWER_IMAGE_SUFFIXES,
    REVIEWER_URL_PROVIDERS,
    provider_artwork_url_permitted,
)
from beatneat.providers.coverartarchive import ArtworkProviderKey, CoverArtImage
from beatneat.providers.generated_cover import (
    GENERATED_PROVIDER_NAME,
    generated_cover_url_permitted,
)
from beatneat.providers.http import ProviderResponseError

MAX_REVIEWER_IMAGE_BYTES = 25_000_000
_MAX_REVIEWER_URL_LENGTH = 2_048
_MAX_PATH_LENGTH = 32_767
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_SHA256 = re.compile(r"[0-9a-fA-F]{64}")
_REVIEWER_URL_PROVIDER_NAMES = {
    "coverartarchive": "Cover Art Archive",
    "itunes": "Apple iTunes",
    "deezer": "Deezer album",
    "discogs": "Discogs",
    # 0.7.86: representative covers.
    "wikimedia": "Wikimedia Commons",
    "generated": GENERATED_PROVIDER_NAME,
}
_TRUSTED_HOSTS_TEXT = (
    "Cover Art Archive (coverartarchive.org, archive.org), Apple (*.mzstatic.com/image/), "
    "Deezer (cdn-images.dzcdn.net/images/cover/ or /images/artist/), Discogs (i.discogs.com), "
    "Wikimedia Commons (upload/thumb.wikimedia.org/wikipedia/commons/) or a generated text cover "
    "(mp3gen:text-cover/v1/...)"
)
# A Cover Art Archive original: /release/<mbid>/<image id>.<ext>; its thumbnails are
# <image id>-250/-500/-1200 of the same release (the 0.7.19 fallback when the original fails).
# 0.7.69: a thumbnail URL (<image id>-1200.jpg) names the same image, and so does the archive.org
# item a Cover Art Archive URL redirects to (mbid-<mbid>-<image id>[_thumb250|500|1200].<ext>).
_CAA_RENDITION = re.compile(
    r"^https://coverartarchive\.org/release/([0-9a-fA-F-]{36})/(\d{1,20})"
    r"(?:-(250|500|1200))?\.(?:jpe?g|png|gif|webp)$",
    re.IGNORECASE,
)
_ARCHIVE_RENDITION = re.compile(
    r"^https://(?:[a-z0-9-]+\.)*archive\.org/(?:download|\d+/items)/mbid-([0-9a-fA-F-]{36})/"
    r"mbid-\1-(\d{1,20})(?:_thumb(250|500|1200)?)?\.(?:jpe?g|png|gif|webp)$",
    re.IGNORECASE,
)
_PERCEPTUAL_HASH = re.compile(r"[0-9a-fA-F]{16}")

type ReviewerImageKind = Literal["image_path", "image_url"]


class ReviewerArtworkError(ValueError):
    """A reviewer-chosen image cannot be used: invalid, unreadable, or not on a trusted host."""


class ReviewerArtworkChanged(ReviewerArtworkError):
    """The chosen image file no longer has the content that was reviewed or confirmed."""


@dataclass(frozen=True, slots=True)
class ReviewerImageChoice:
    """One reviewer-chosen image: a local file (``image_path``) or a provider URL."""

    kind: ReviewerImageKind
    provider_key: str
    image_id: int
    image_url: str
    path: Path | None = None
    # image_path: the SHA-256 the file must have (a preview's, or the caller's pin).
    # image_url: the reviewed SHA-256 of the download or the embedded rendition (0.7.19 rule).
    expected_sha256: str | None = None
    # 0.7.69 (roadmap 5b): the 64-bit perceptual hash (16 hex digits) of the image the reviewer
    # viewed; a download whose SHA-256 is not the pin is accepted when its hash is within the
    # pixel-equivalence tolerance of it. Only with ``expected_sha256``.
    viewed_perceptual_hash: str | None = None
    # 0.7.86: the kind of representative cover the reviewer pinned (artist_album, artist_photo,
    # keyword_image, generated_text_cover); a Wikimedia image or a generated cover always is
    # one. None: an image that may be an original front.
    representative_kind: str | None = None

    @classmethod
    def for_path(
        cls, value: object, *, sha256: object = None, representative_kind: object = None
    ) -> ReviewerImageChoice:
        path = reviewer_image_path(value)
        try:
            named_kind = optional_kind(representative_kind)
        except ValueError as exc:
            raise ReviewerArtworkError(str(exc)) from None
        return cls(
            kind="image_path",
            provider_key=REVIEWER_FILE_PROVIDER,
            image_id=reviewer_file_image_id(path),
            image_url=reviewer_file_url(path),
            path=path,
            expected_sha256=_optional_sha256(sha256),
            # 0.7.86: an image file the reviewer says stands in for the front.
            representative_kind=named_kind,
        )

    @classmethod
    def for_url(
        cls,
        value: object,
        *,
        provider_key: object = None,
        sha256: object = None,
        perceptual_hash: object = None,
        representative_kind: object = None,
    ) -> ReviewerImageChoice:
        url = reviewer_image_url(value)
        expected = _optional_sha256(sha256)
        viewed = optional_perceptual_hash(perceptual_hash)
        if viewed is not None and expected is None:
            raise ReviewerArtworkError("perceptual_hash is given only with the reviewed sha256.")
        try:
            named_kind = optional_kind(representative_kind)
        except ValueError as exc:
            raise ReviewerArtworkError(str(exc)) from None
        provider = reviewer_url_provider(url, provider_key)
        return cls(
            kind="image_url",
            provider_key=provider,
            image_id=reviewer_url_image_id(url),
            image_url=url,
            expected_sha256=expected,
            viewed_perceptual_hash=viewed,
            representative_kind=named_kind or representative_kind_of((), provider, url),
        )

    def with_expected_sha256(self, sha256: str | None) -> ReviewerImageChoice:
        return replace(self, expected_sha256=_optional_sha256(sha256))

    def document(self) -> dict[str, Any]:
        """The choice as a caller named it (for results and warnings)."""

        result: dict[str, Any] = {
            "kind": self.kind,
            "provider_key": self.provider_key,
            "image_id": self.image_id,
        }
        if self.path is not None:
            result["path"] = str(self.path)
        else:
            result["url"] = self.image_url
        if self.expected_sha256 is not None:
            result["expected_sha256"] = self.expected_sha256
        if self.viewed_perceptual_hash is not None:
            result["viewed_perceptual_hash"] = self.viewed_perceptual_hash
        if self.representative_kind is not None:
            # 0.7.86: never claimed as the original front.
            result["representative"] = True
            result["representative_kind"] = self.representative_kind
        return result

    def cover_image(self) -> CoverArtImage:
        """The choice as an artwork candidate's image (never offered by discovery)."""

        if self.kind == "image_path":
            if self.path is None:
                raise AssertionError("an image_path choice carries its path")
            return CoverArtImage(
                image_id=self.image_id,
                image_url=self.image_url,
                thumbnail_urls=(),
                types=(
                    (*representative_types(self.representative_kind), "Reviewer choice")
                    if self.representative_kind is not None
                    else ("Front", "Reviewer choice")
                ),
                front=self.representative_kind is None,
                back=False,
                approved=True,
                comment=f"Reviewer-chosen image file · {self.path.name}",
                provider_key="reviewer_file",
                provider_name="Reviewer image file",
                provider_url=None,
            )
        provider_key: ArtworkProviderKey = _provider_literal(self.provider_key)
        representative = self.representative_kind is not None
        return CoverArtImage(
            image_id=self.image_id,
            image_url=self.image_url,
            thumbnail_urls=_caa_thumbnail_urls(self.image_url),
            # 0.7.86: a representative image is typed so, never as the release's front.
            types=(
                (*representative_types(self.representative_kind), "Reviewer choice")
                if self.representative_kind is not None
                else ("Front", "Reviewer choice")
            ),
            front=not representative,
            back=False,
            approved=True,
            comment="Reviewer-chosen image URL",
            provider_key=provider_key,
            provider_name=_REVIEWER_URL_PROVIDER_NAMES.get(self.provider_key, self.provider_key),
            provider_url=None,
        )


@dataclass(frozen=True, slots=True)
class ReviewerImageFile:
    """A validated local image file and the identity a preview binds."""

    path: Path
    url: str
    size_bytes: int
    modified_time_ns: int
    sha256: str
    image: ArtworkImageBytes

    def document(self) -> dict[str, Any]:
        return {
            "kind": "image_path",
            "path": str(self.path),
            "url": self.url,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "modified_time_ns": self.modified_time_ns,
            "content_type": self.image.content_type,
            "width": self.image.width,
            "height": self.image.height,
        }


def reviewer_image_path(value: object) -> Path:
    """Validate a reviewer's ``image_path``: an absolute local or UNC path to a JPEG/PNG name."""

    if isinstance(value, Path):
        value = str(value)
    if not isinstance(value, str) or not value or value != value.strip():
        raise ReviewerArtworkError(
            "image_path must be the absolute path of a JPEG or PNG image file."
        )
    if len(value) > _MAX_PATH_LENGTH or "\x00" in value:
        raise ReviewerArtworkError("image_path is too long or contains a NUL character.")
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise ReviewerArtworkError(
            f"image_path must be absolute (a local drive or a UNC share path): {value}"
        )
    if path.suffix.casefold() not in REVIEWER_IMAGE_SUFFIXES:
        raise ReviewerArtworkError(
            f"image_path must name a JPEG or PNG file (.jpg, .jpeg, .png): {path.name}"
        )
    return path


def reviewer_file_url(path: Path) -> str:
    """The ``file:`` URL provenance records for a reviewer image file."""

    return Path(os.path.abspath(os.fspath(path))).as_uri()


def reviewer_file_image_id(path: Path) -> int:
    """A stable image id for one path (case-insensitive where the OS is)."""

    key = os.path.normcase(os.path.abspath(os.fspath(path)))
    return _stable_id(f"{REVIEWER_FILE_PROVIDER}:{key}")


def file_url_path(url: str) -> Path:
    """The path a reviewer ``file:`` URL names (UNC shares keep their host)."""

    parsed = urlsplit(url)
    if parsed.scheme != "file":
        raise ReviewerArtworkError("A reviewer image file reference must be a file: URL.")
    path_text = unquote(parsed.path)
    if parsed.netloc:
        return Path(f"//{parsed.netloc}{path_text}")
    if os.name == "nt" and len(path_text) >= 4 and path_text[0] == "/" and path_text[2] == ":":
        return Path(path_text[1:])
    return Path(path_text)


def read_reviewer_image_file(
    path: Path,
    *,
    expected_sha256: str | None = None,
    maximum_bytes: int = MAX_REVIEWER_IMAGE_BYTES,
) -> ReviewerImageFile:
    """Read and validate one reviewer image file exactly like a provider image.

    The file must be a regular file (no link or reparse point), at most ``maximum_bytes``, keep its
    size and modification time while it is read, hold a JPEG or PNG by its byte signature and
    decode completely within the decoded-size limits. ``expected_sha256`` refuses a file whose
    content is no longer the reviewed or confirmed one (``ReviewerArtworkChanged``).
    """

    if not 1 <= maximum_bytes <= MAX_REVIEWER_IMAGE_BYTES:
        raise ValueError("Reviewer image size limit must be between 1 byte and 25 MB.")
    path = reviewer_image_path(path)
    try:
        before = os.lstat(path)
    except OSError as exc:
        raise ReviewerArtworkError(
            f"The chosen image file cannot be read: {path} ({_os_reason(exc)})."
        ) from None
    if (
        stat_module.S_ISLNK(before.st_mode)
        or not stat_module.S_ISREG(before.st_mode)
        or getattr(before, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ReviewerArtworkError(
            f"The chosen image is not a regular file (links are not followed): {path}"
        )
    if before.st_size <= 0 or before.st_size > maximum_bytes:
        raise ReviewerArtworkError(
            f"The chosen image file is empty or larger than {maximum_bytes:,} bytes: {path}"
        )
    try:
        with path.open("rb") as handle:
            opened = os.fstat(handle.fileno())
            data = handle.read(maximum_bytes + 1)
        after = os.stat(path)
    except OSError as exc:
        raise ReviewerArtworkError(
            f"The chosen image file cannot be read: {path} ({_os_reason(exc)})."
        ) from None
    if (
        len(data) != before.st_size
        or (opened.st_size, opened.st_mtime_ns) != (before.st_size, before.st_mtime_ns)
        or (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns)
    ):
        raise ReviewerArtworkChanged(
            f"The chosen image file changed while it was read; try again: {path}"
        )
    content_type = _image_type(data)
    if content_type is None:
        raise ReviewerArtworkError(f"The chosen image file is not a JPEG or PNG image: {path}")
    url = reviewer_file_url(path)
    try:
        image = validate_artwork_bytes(url=url, content_type=content_type, data=data, final_url=url)
    except ProviderResponseError as exc:
        raise ReviewerArtworkError(
            f"The chosen image file is not a usable image ({exc}): {path}"
        ) from None
    digest = hashlib.sha256(data).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256.lower():
        raise ReviewerArtworkChanged(
            f"The chosen image file changed since it was reviewed (SHA-256 "
            f"{expected_sha256.lower()[:16]}... then, {digest[:16]}... now); no cover was "
            f"embedded: {path}"
        )
    return ReviewerImageFile(
        path=path,
        url=url,
        size_bytes=before.st_size,
        modified_time_ns=before.st_mtime_ns,
        sha256=digest,
        image=image,
    )


def require_reviewer_image_unchanged(path: Path, sha256: str) -> None:
    """Refuse when a confirmed reviewer image file no longer holds exactly its confirmed bytes."""

    read_reviewer_image_file(path, expected_sha256=sha256)


def reviewer_image_url(value: object) -> str:
    """Validate the form of a reviewer's ``image_url`` (the host is checked separately).

    0.7.86: or a generated text cover's canonical address (``mp3gen:text-cover/v1/...``).
    """

    if not isinstance(value, str) or not value or value != value.strip():
        raise ReviewerArtworkError("image_url must be an HTTPS image URL.")
    if len(value) > _MAX_REVIEWER_URL_LENGTH or "\x00" in value:
        raise ReviewerArtworkError("image_url is longer than 2,048 characters.")
    if generated_cover_url_permitted(value):
        return value
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ReviewerArtworkError("image_url must be an absolute HTTPS URL.")
    if parsed.username or parsed.password:
        raise ReviewerArtworkError("image_url must not carry credentials.")
    return value


def reviewer_url_provider(url: str, provider_key: object = None) -> str:
    """The trusted provider whose image hosts serve ``url`` (or refuse it)."""

    if provider_key is not None:
        if not isinstance(provider_key, str) or provider_key.casefold() not in (
            REVIEWER_URL_PROVIDERS
        ):
            raise ReviewerArtworkError(
                "A reviewer image URL's provider_key must be one of: "
                + ", ".join(REVIEWER_URL_PROVIDERS)
                + "."
            )
        key = provider_key.casefold()
        if not provider_artwork_url_permitted(key, url):
            raise ReviewerArtworkError(
                f"image_url is not on the {key} artwork hosts; trusted hosts: "
                f"{_TRUSTED_HOSTS_TEXT}."
            )
        return key
    for key in REVIEWER_URL_PROVIDERS:
        if provider_artwork_url_permitted(key, url):
            return key
    raise ReviewerArtworkError(
        f"image_url is not on a trusted artwork host; trusted hosts: {_TRUSTED_HOSTS_TEXT}."
    )


def reviewer_url_image_id(url: str) -> int:
    """A stable image id for one reviewer URL."""

    return _stable_id(f"reviewer_url:{url}")


class ReviewerImageFileClient:
    """Fetch a reviewer image file by its ``file:`` URL (the desktop's full-resolution read)."""

    def fetch(
        self,
        url: str,
        *,
        maximum_bytes: int,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> ArtworkImageBytes:
        if not 1 <= maximum_bytes <= MAX_REVIEWER_IMAGE_BYTES:
            raise ValueError("Artwork size limit must be between 1 byte and 25 MB.")
        if is_cancelled is not None and is_cancelled():
            raise RuntimeError("Reviewer image read was cancelled.")
        if not provider_artwork_url_permitted(REVIEWER_FILE_PROVIDER, url):
            raise ValueError("Reviewer image reference is not a JPEG or PNG file: URL.")
        image = read_reviewer_image_file(file_url_path(url), maximum_bytes=maximum_bytes).image
        return replace(image, url=url, final_url=url)


def _optional_sha256(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise ReviewerArtworkError("sha256 must be 64 hexadecimal characters.")
    return value.lower()


def cover_art_archive_thumbnail_urls(url: str) -> tuple[tuple[str, str], ...]:
    """The sibling renditions of a Cover Art Archive image URL, else none.

    Used for a reviewer ``image_url`` (0.7.52) and, since 0.7.65, for a Full Auto reviewed
    cover's ``image_url``: when the pinned rendition fails (HTTP 5xx, gone, a transport failure),
    the other renditions of the same image are tried (the one with the reviewed SHA-256 first).

    An original (``.../<image id>.jpg``) has its 250, 500 and 1200 px thumbnails. 0.7.69
    (roadmap 5a): a thumbnail (``.../<image id>-1200.jpg``) or an archive.org item URL of one
    has the three thumbnails and the original (key ``"original"``, ``.../<image id>.jpg``,
    which the archive redirects to the image's own file): pinned 1200 px thumbnails had left
    no fallback when they failed ("The Cover Art Archive original failed and no thumbnail of
    it is available").
    """

    return _caa_thumbnail_urls(url)


def cover_art_archive_image_identity(url: str) -> tuple[str, int, str | None] | None:
    """(release MBID, image id, rendition) of a Cover Art Archive or archive.org image URL.

    The rendition is ``"250"``, ``"500"``, ``"1200"`` or None for the original; None when the
    URL names no archive image (0.7.69).
    """

    match = _CAA_RENDITION.match(url) or _ARCHIVE_RENDITION.match(url)
    if match is None:
        return None
    mbid, image_id, size = match.groups()
    if size is None and url.casefold().split("?")[0].rsplit(".", 1)[0].endswith("_thumb"):
        size = "250"
    return mbid.lower(), int(image_id), size


def _caa_thumbnail_urls(url: str) -> tuple[tuple[str, str], ...]:
    identity = cover_art_archive_image_identity(url)
    if identity is None:
        return ()
    mbid, image_id, rendition = identity
    base = f"https://coverartarchive.org/release/{mbid}/{image_id}"
    thumbnails = tuple((size, f"{base}-{size}.jpg") for size in ("250", "500", "1200"))
    original_pin = rendition is None and _CAA_RENDITION.match(url) is not None
    return thumbnails if original_pin else (*thumbnails, ("original", f"{base}.jpg"))


def optional_perceptual_hash(value: object) -> str | None:
    """A caller's 64-bit perceptual hash of a viewed image: 16 hex digits, lower case (0.7.69)."""

    if value is None:
        return None
    if not isinstance(value, str) or _PERCEPTUAL_HASH.fullmatch(value) is None:
        raise ReviewerArtworkError("perceptual_hash must be 16 hexadecimal characters.")
    return value.lower()


def _provider_literal(value: str) -> ArtworkProviderKey:
    if value == "coverartarchive":
        return "coverartarchive"
    if value == "itunes":
        return "itunes"
    if value == "deezer":
        return "deezer"
    if value == "discogs":
        return "discogs"
    if value == "wikimedia":
        return "wikimedia"
    if value == "generated":
        return "generated"
    raise ReviewerArtworkError(f"Unsupported reviewer image provider: {value}")


def _image_type(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    return None


def _stable_id(value: str) -> int:
    return int.from_bytes(hashlib.sha256(value.encode("utf-8")).digest()[:7], "big") + 1


def _os_reason(exc: OSError) -> str:
    return exc.strerror or type(exc).__name__


def refusal_kind(message: str) -> str:
    """What a refused cover comes down to, from this service's own English message: "site" (its
    address is on none of the artwork hosts), "picture" (it can't be read) or "" (as it says)."""

    if "trusted artwork host" in message or "trusted hosts" in message:
        return "site"
    fields = ("image_url", "mp3gen", "image_path", "sha256", "provider_key")
    return "picture" if any(field in message for field in fields) else ""
