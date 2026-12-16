"""Paired provider URL policies for artwork bytes and provenance."""

from __future__ import annotations

from urllib.parse import unquote, urlsplit

from beatneat.providers.generated_cover import (
    GENERATED_PROVIDER,
    generated_cover_url_permitted,
)
from beatneat.providers.http import RedirectPolicy, RedirectRule
from beatneat.providers.wikimedia import WIKIMEDIA_IMAGE_POLICY, WIKIMEDIA_PROVIDER

COVER_ART_ARCHIVE_IMAGE_POLICY = RedirectPolicy(
    allowed_hosts=frozenset(),
    rules=(
        RedirectRule(
            hosts=frozenset({"coverartarchive.org"}),
            path_prefixes=("/release/", "/release-group/"),
        ),
        RedirectRule(
            hosts=frozenset({"archive.org"}),
            path_prefixes=("/download/mbid-",),
        ),
        RedirectRule(
            host_suffixes=(".archive.org",),
            path_prefixes=("/download/mbid-",),
            path_fragments=("/items/mbid-",),
        ),
    ),
    maximum_redirects=2,
)

ITUNES_IMAGE_POLICY = RedirectPolicy(
    allowed_hosts=frozenset(),
    rules=(
        RedirectRule(
            host_suffixes=(".mzstatic.com",),
            path_prefixes=("/image/",),
        ),
    ),
    maximum_redirects=2,
)

DEEZER_IMAGE_POLICY = RedirectPolicy(
    allowed_hosts=frozenset({"cdn-images.dzcdn.net"}),
    # 0.7.86: an artist's picture too (a representative cover of kind artist_photo).
    allowed_path_prefixes=("/images/cover/", "/images/artist/"),
    maximum_redirects=1,
)

DISCOGS_IMAGE_POLICY = RedirectPolicy(
    allowed_hosts=frozenset({"i.discogs.com"}),
    maximum_redirects=1,
)

FANART_TV_IMAGE_POLICY = RedirectPolicy(
    allowed_hosts=frozenset({"assets.fanart.tv"}),
    maximum_redirects=2,
)

THEAUDIODB_IMAGE_POLICY = RedirectPolicy(
    allowed_hosts=frozenset({"www.theaudiodb.com", "theaudiodb.com"}),
    allowed_path_prefixes=("/images/media/album/",),
    maximum_redirects=2,
)

FANART_TV_ARTIST_IMAGE_POLICY = RedirectPolicy(
    allowed_hosts=frozenset({"assets.fanart.tv"}),
    allowed_path_prefixes=("/fanart/music/", "/preview/music/"),
    maximum_redirects=1,
)

THEAUDIODB_ARTIST_IMAGE_POLICY = RedirectPolicy(
    allowed_hosts=frozenset({"www.theaudiodb.com", "theaudiodb.com"}),
    allowed_path_prefixes=("/images/media/artist/thumb/",),
    maximum_redirects=1,
)

LASTFM_IMAGE_POLICY = RedirectPolicy(
    allowed_hosts=frozenset(
        {
            "lastfm.freetls.fastly.net",
            "lastfm-img2.akamaized.net",
        }
    ),
    allowed_path_prefixes=("/i/u/",),
    maximum_redirects=2,
)

BRAVE_IMAGE_POLICY = RedirectPolicy(
    allowed_hosts=frozenset({"imgs.search.brave.com"}),
    maximum_redirects=2,
)

# 0.7.52: a reviewer-chosen local image file (``artwork.embed`` ``image_path``, Full Auto
# ``artwork_choices``). Its provenance is the file's own ``file:`` URL; only a JPEG or PNG name.
REVIEWER_FILE_PROVIDER = "reviewer_file"
REVIEWER_IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png")
# 0.7.52: the providers whose image hosts a reviewer-chosen ``image_url`` may name. Their image
# clients (allow-list, redirect validation, rate limit) fetch it exactly as a discovered cover.
# 0.7.86: and Wikimedia Commons (upload/thumb.wikimedia.org/wikipedia/commons/) and a generated
# cover's own address (mp3gen:text-cover/v1/...), the representative covers' sources.
REVIEWER_URL_PROVIDERS = (
    "coverartarchive",
    "itunes",
    "deezer",
    "discogs",
    WIKIMEDIA_PROVIDER,
    GENERATED_PROVIDER,
)

_PROVIDER_POLICIES = {
    "coverartarchive": COVER_ART_ARCHIVE_IMAGE_POLICY,
    "itunes": ITUNES_IMAGE_POLICY,
    "deezer": DEEZER_IMAGE_POLICY,
    "discogs": DISCOGS_IMAGE_POLICY,
    "fanarttv": FANART_TV_IMAGE_POLICY,
    "theaudiodb": THEAUDIODB_IMAGE_POLICY,
    "lastfm": LASTFM_IMAGE_POLICY,
    "brave": BRAVE_IMAGE_POLICY,
    # 0.7.86: free-licensed Commons images (representative covers).
    WIKIMEDIA_PROVIDER: WIKIMEDIA_IMAGE_POLICY,
}


def provider_artwork_url_permitted(provider_key: str, url: str) -> bool:
    """Return whether an image URL is paired with its declared provider."""

    normalized_key = provider_key.casefold()
    if normalized_key == "local":
        parsed = urlsplit(url)
        if parsed.scheme == "file":
            return (
                not parsed.username
                and not parsed.password
                and not parsed.query
                and not parsed.fragment
                and unquote(parsed.path)
                .casefold()
                .endswith(
                    (
                        "/cover.jpg",
                        "/cover.jpeg",
                        "/cover.png",
                        "/folder.jpg",
                        "/folder.jpeg",
                        "/folder.png",
                        "/front.jpg",
                        "/front.jpeg",
                        "/front.png",
                        "/album.jpg",
                        "/album.png",
                    )
                )
            )
        return (
            parsed.scheme == "mp3art"
            and not parsed.netloc
            and not parsed.query
            and not parsed.fragment
            and bool(parsed.path.lstrip("/"))
        )
    if normalized_key == REVIEWER_FILE_PROVIDER:
        parsed = urlsplit(url)
        return (
            parsed.scheme == "file"
            and len(url) <= 32_768
            and "\x00" not in url
            and not parsed.username
            and not parsed.password
            and not parsed.query
            and not parsed.fragment
            and unquote(parsed.path).casefold().endswith(REVIEWER_IMAGE_SUFFIXES)
        )
    if normalized_key == GENERATED_PROVIDER:
        # 0.7.86: a generated text cover is addressed by its own canonical specification.
        return generated_cover_url_permitted(url)
    if normalized_key == "plex":
        parsed = urlsplit(url)
        return (
            parsed.scheme == "plexart"
            and not parsed.netloc
            and not parsed.query
            and not parsed.fragment
            and bool(parsed.path.lstrip("/"))
        )
    policy = _PROVIDER_POLICIES.get(normalized_key)
    return policy is not None and policy.permits(url)
