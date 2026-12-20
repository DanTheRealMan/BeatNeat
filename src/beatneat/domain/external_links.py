"""Bounded, trusted external links for explicit Review navigation."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit

_MAX_TEXT_LENGTH = 500
_MAX_URL_LENGTH = 2048
_TRUSTED_SOURCE_HOSTS = frozenset(
    {
        "acoustid.org",
        "archive.org",
        "coverartarchive.org",
        "musicbrainz.org",
    }
)


@dataclass(frozen=True, slots=True)
class ReviewExternalLinks:
    """Trusted source plus generated searches; values never initiate navigation."""

    source_url: str | None
    musicbrainz_search_url: str
    discogs_search_url: str


def build_review_links(*, title: str, artist: str, source_url: str | None) -> ReviewExternalLinks:
    """Build bounded external URLs without opening a browser or performing network I/O."""
    clean_title = _bounded_search_text("Title", title)
    clean_artist = _bounded_search_text("Artist", artist)
    musicbrainz_query = f'recording:"{clean_title}" AND artist:"{clean_artist}"'
    musicbrainz_url = "https://musicbrainz.org/search?" + urlencode(
        {"query": musicbrainz_query, "type": "recording", "method": "indexed"}
    )
    discogs_url = "https://www.discogs.com/search/?" + urlencode(
        {"q": f"{clean_artist} {clean_title}", "type": "all"}
    )
    return ReviewExternalLinks(
        source_url=_trusted_source_url(source_url),
        musicbrainz_search_url=musicbrainz_url,
        discogs_search_url=discogs_url,
    )


def _bounded_search_text(label: str, value: object) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label} must be text.")
    clean = " ".join(value.split())
    if not clean or len(clean) > _MAX_TEXT_LENGTH or "\x00" in clean:
        raise ValueError(f"{label} must be bounded non-blank text.")
    return clean


def _trusted_source_url(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value or len(value) > _MAX_URL_LENGTH:
        return None
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        return None
    hostname = parsed.hostname.lower() if parsed.hostname is not None else None
    if (
        parsed.scheme.lower() != "https"
        or hostname is None
        or not _trusted_source_host(hostname)
        or parsed.username is not None
        or parsed.password is not None
        or port not in {None, 443}
        or not parsed.path.startswith("/")
        or parsed.query
        or parsed.fragment
    ):
        return None
    return value


def _trusted_source_host(hostname: str) -> bool:
    return any(hostname == host or hostname.endswith(f".{host}") for host in _TRUSTED_SOURCE_HOSTS)
