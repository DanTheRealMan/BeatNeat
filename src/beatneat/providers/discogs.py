"""Discogs cover art: linked releases, album masters (0.7.30) and single releases (0.7.70).

The linked gateway follows only a Discogs release an exact MusicBrainz release links, without
keyword scraping. The master gateway searches album masters by artist and title for a
reviewer-supplied album whose original edition has no Cover Art Archive front. The single
gateway (0.7.70, roadmap 13) searches the releases of a single or an EP by artist and song title
and keeps the 7-inch, 10-inch, 45 and 78 rpm (shellac) ones: a pre-LP single's sleeve or label,
which album masters never offer (they skip singles). 0.7.71 checked that search against real
Discogs responses: format-filtered queries within a request budget, unofficial releases and
(with a known year) reissues left out, singles and 78s above EPs, the original year and country
first, undated releases only as a last resort (``DiscogsSingleSearchPolicy``).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from urllib.parse import urlencode, urlsplit
from uuid import UUID

from beatneat import __version__
from beatneat.domain.album_title import (
    album_titles_match,
    ascii_quotes,
    song_search_title,
    song_titles_match,
)
from beatneat.providers.artwork_policy import provider_artwork_url_permitted
from beatneat.providers.cache import ProviderCache
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.providers.http import HttpRequest, JsonHttpClient, ProviderResponseError

_MUSICBRAINZ_RELEASE_URL = "https://musicbrainz.org/ws/2/release"
_DISCOGS_RELEASE_URL = "https://api.discogs.com/releases"
_DISCOGS_SEARCH_URL = "https://api.discogs.com/database/search"
_USER_AGENT = f"BeatNeat/{__version__} (https://github.com/DanTheRealMan/beatneat)"
_MAX_RELATIONS = 64
_MAX_IMAGES = 32
_MAX_DIMENSION = 20_000
_ARTWORK_REQUEST_TIMEOUT_SECONDS = 12
_NEGATIVE_CACHE_HOURS = 12
# A master first released more than this many years after the reviewer's year (0.7.30).
_LATER_YEARS = 2
# Discogs formats of a single or EP, and of an album (an album master is what is asked for).
_SINGLE_FORMATS = frozenset({"single", '7"', "ep", "maxi-single", "mini-album", "flexi-disc"})
_ALBUM_FORMATS = frozenset({"lp", "album", "compilation"})
# 0.7.70: the formats of a single's own release, a 78 among them ("Shellac", '10"', "78 RPM").
_SINGLE_RELEASE_FORMATS = frozenset(
    {
        "single",
        '7"',
        '10"',
        "45 rpm",
        "78 rpm",
        "shellac",
        "ep",
        "maxi-single",
        "flexi-disc",
        "mini-album",
    }
)
# Image ids: a release's own images are release number x 100 + index (at most 31); a master's
# image ends in 99 and a single release found by search in 98 (0.7.70).
MASTER_IMAGE_SUFFIX = 99
SINGLE_SEARCH_IMAGE_SUFFIX = 98
_SINGLE_SEARCH_LIMIT = 8
# 0.7.71: the single search's queries, their cache (v2: one entry per query, the country kept)
# and what the formats say about a release.
_SINGLE_SEARCH_PAGE_SIZE = 50
_SINGLE_SEARCH_CACHE_PREFIX = "single-release-search:v2:"
# 78 rpm shellac records were pressed in the US and the UK until about 1959.
SHELLAC_LAST_YEAR = 1959
_EP_FORMATS = frozenset({"ep", "mini-album", "maxi-single"})
_UNOFFICIAL_FORMATS = frozenset({"unofficial release"})
_REISSUE_FORMATS = frozenset({"reissue", "repress", "remastered"})
_PROMO_FORMATS = frozenset({"promo", "test pressing"})
# A MusicBrainz release country (ISO 3166 code, XE for Europe) as Discogs names it.
_DISCOGS_COUNTRY_NAMES = {
    "US": "US",
    "GB": "UK",
    "UK": "UK",
    "CA": "Canada",
    "AU": "Australia",
    "NZ": "New Zealand",
    "IE": "Ireland",
    "DE": "Germany",
    "FR": "France",
    "NL": "Netherlands",
    "BE": "Belgium",
    "IT": "Italy",
    "ES": "Spain",
    "PT": "Portugal",
    "SE": "Sweden",
    "NO": "Norway",
    "DK": "Denmark",
    "FI": "Finland",
    "AT": "Austria",
    "CH": "Switzerland",
    "GR": "Greece",
    "JP": "Japan",
    "BR": "Brazil",
    "MX": "Mexico",
    "AR": "Argentina",
    "ZA": "South Africa",
    "XE": "Europe",
}
DISCOGS_SINGLE_EP_POLICIES = ("after_singles", "with_singles", "never")


@dataclass(frozen=True, slots=True)
class DiscogsSingleSearchPolicy:
    """The choices of the Discogs single search (0.7.71, Settings > Artwork).

    ``requests``: the most Discogs searches one single may cost (setting
    ``artwork_discogs_single_requests``; cached queries are free); ``eps``: an EP ranks after
    the singles, with them, or is never offered for a single (``artwork_discogs_single_eps``);
    ``offer_reissues``: a reissue is offered after the originals instead of left out when the
    year is known (``artwork_discogs_single_offer_reissues``); ``offer_undated``: an undated
    release is offered when nothing dated is found (``artwork_discogs_single_offer_undated``);
    ``year_window``: the years after the original year a release still counts
    (``artwork_discogs_single_year_window``); ``countries``: the pressing countries ranked
    after the release's own, in order (``artwork_discogs_single_countries``).
    """

    requests: int = 3
    eps: Literal["after_singles", "with_singles", "never"] = "after_singles"
    offer_reissues: bool = False
    offer_undated: bool = True
    year_window: int = 2
    countries: tuple[str, ...] = ("US", "UK")

    def __post_init__(self) -> None:
        if not 1 <= self.requests <= 6:
            raise ValueError("A Discogs single search may cost 1 to 6 requests.")
        if self.eps not in DISCOGS_SINGLE_EP_POLICIES:
            raise ValueError("The Discogs single search's EP policy is unknown.")
        if not 0 <= self.year_window <= 10:
            raise ValueError("The Discogs single search's year window is 0 to 10 years.")
        if len(self.countries) > 8 or any(
            not value.strip() or len(value) > 40 for value in self.countries
        ):
            raise ValueError("The Discogs single search names at most 8 countries.")


# Discogs numbers artists who share a name: "Nick Gilder (2)".
_DISCOGS_NAME_NUMBER = re.compile(r"\s*\(\d+\)$")


class DiscogsLinkedArtworkGateway:
    """Resolve only a Discogs release explicitly linked by an exact MusicBrainz release."""

    provider_name = "Discogs linked release"

    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        cache: ProviderCache,
        now: Callable[[], datetime],
        cache_days: int | None = 30,
        token: str | None = None,
        musicbrainz_http_client: JsonHttpClient | None = None,
        musicbrainz_base: str | None = None,
    ) -> None:
        """``musicbrainz_base`` (0.7.78): the MusicBrainz web service (a mirror's ``/ws/2``)."""

        if cache_days is not None and cache_days < 1:
            raise ValueError("Discogs artwork cache duration must be at least one day.")
        if http_client.requests_per_second > 1.0:
            raise ValueError("Linked Discogs artwork lookups allow at most one request per second.")
        self._http_client = http_client
        # 0.7.11: the MusicBrainz url-rels lookup runs on MusicBrainz's own shared quota and
        # breaker (it used Discogs' limiter, so it could exceed MusicBrainz's 1 request/s), and
        # a configured Discogs token raises Discogs' limit from 25 to 60 requests per minute.
        self._musicbrainz_http_client = musicbrainz_http_client or http_client
        self._musicbrainz_release_url = (
            _MUSICBRAINZ_RELEASE_URL
            if musicbrainz_base is None
            else f"{musicbrainz_base.rstrip('/')}/release"
        )
        self._token = (token or "").strip() or None
        self._cache = cache
        self._now = now
        self._cache_days = cache_days

    def release_artwork(
        self,
        release_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[CoverArtImage, ...]:
        """Return images from the Discogs release linked to one canonical MusicBrainz ID."""

        canonical_release_id = _canonical_uuid(release_id)
        timestamp = _as_utc(self._now())
        cache_key = (
            "linked-release:v1:" + hashlib.sha256(canonical_release_id.encode("ascii")).hexdigest()
        )
        cached = self._cache.get(provider="discogs", key=cache_key, now=timestamp)
        if cached is not None:
            return _parse_cached_images(cached.payload, canonical_release_id)

        query = urlencode({"inc": "url-rels", "fmt": "json"})
        musicbrainz_payload = self._musicbrainz_http_client.request_json(
            HttpRequest(
                method="GET",
                url=f"{self._musicbrainz_release_url}/{canonical_release_id}?{query}",
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                body=None,
                timeout=_ARTWORK_REQUEST_TIMEOUT_SECONDS,
                is_cancelled=is_cancelled,
            )
        )
        discogs_release_id = _linked_discogs_release_id(
            musicbrainz_payload, expected_release_id=canonical_release_id
        )
        images: tuple[CoverArtImage, ...] = ()
        if discogs_release_id is not None:
            discogs_payload = self._http_client.request_json(
                HttpRequest(
                    method="GET",
                    url=f"{_DISCOGS_RELEASE_URL}/{discogs_release_id}",
                    headers={
                        "Accept": "application/json",
                        "User-Agent": _USER_AGENT,
                        **(
                            {"Authorization": f"Discogs token={self._token}"} if self._token else {}
                        ),
                    },
                    body=None,
                    timeout=_ARTWORK_REQUEST_TIMEOUT_SECONDS,
                    is_cancelled=is_cancelled,
                )
            )
            images = _parse_discogs_release(
                discogs_payload,
                expected_discogs_release_id=discogs_release_id,
            )

        self._cache.upsert(
            provider="discogs",
            key=cache_key,
            payload=_cache_payload(canonical_release_id, images),
            retrieved_at=timestamp,
            expires_at=(
                None if self._cache_days is None else timestamp + timedelta(days=self._cache_days)
            ),
        )
        return images


class DiscogsMasterArtworkGateway:
    """Search Discogs album masters by artist and album title (0.7.30; personal token).

    Artwork discovery asks it for a reviewer-supplied album that has no Cover Art Archive front
    of its original edition. A master's image is its main release's, usually the original
    pressing. Database search needs a Discogs personal access token, so the gateway is built
    only when Settings enable the Discogs catalog and a token is stored.
    """

    provider_name = "Discogs album master"

    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        cache: ProviderCache,
        now: Callable[[], datetime],
        token: str,
        cache_days: int | None = 30,
    ) -> None:
        if cache_days is not None and cache_days < 1:
            raise ValueError("Discogs artwork cache duration must be at least one day.")
        if http_client.requests_per_second > 1.0:
            raise ValueError("Discogs master searches allow at most one request per second.")
        if not token.strip():
            raise ValueError("Discogs master search requires a personal access token.")
        self._http_client = http_client
        self._cache = cache
        self._now = now
        self._token = token.strip()
        self._cache_days = cache_days

    def search_album(
        self,
        *,
        artist: str,
        album: str,
        year: int | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        various_artists: bool = False,
    ) -> tuple[CoverArtImage, ...]:
        """Masters whose title names ``album`` (``album_titles_match``), the nearest year first;
        with ``year``, a master first released more than two years later is another album.

        The artist is only the search cue: the caller's another-act guard judges the credit
        ("Jimmy Page & Robert Plant" for the reviewer's "Page & Plant"). A master without an
        image is skipped.

        ``various_artists`` (0.7.94, part B; setting
        ``artwork_discogs_various_artists_master`` ``same_year``): a master credited to Various
        Artists is kept only when it was first released in ``year`` (none without a year), and
        when the artist-qualified search keeps no master, the album is searched once more as
        free text (artist and title): an act-presented compilation Discogs credits to "Various"
        is never found by its act's name ("Various - Bazmark Inq. Presents Something For
        Everybody", master 278046, for Baz Luhrmann's "Something for Everybody").
        """

        safe_artist = _bounded_text(artist, "Discogs artist")
        safe_album = _bounded_text(album, "Discogs album")
        material = f"{safe_artist}\0{safe_album}".casefold().encode()
        masters = self._cached_masters(
            "album-master-artwork:v1:" + hashlib.sha256(material).hexdigest(),
            {
                "type": "master",
                "artist": ascii_quotes(safe_artist),
                "release_title": ascii_quotes(safe_album),
                "per_page": "10",
            },
            is_cancelled=is_cancelled,
        )
        ordered = _ordered_masters(masters, album=safe_album, year=year, various=various_artists)
        if various_artists and not ordered:
            masters = self._cached_masters(
                "album-master-artwork-text:v1:" + hashlib.sha256(material).hexdigest(),
                {
                    "type": "master",
                    "q": ascii_quotes(f"{safe_artist} {safe_album}"),
                    "per_page": "10",
                },
                is_cancelled=is_cancelled,
            )
            ordered = _ordered_masters(masters, album=safe_album, year=year, various=True)
        return tuple(_master_image(*master) for master in ordered)

    def _cached_masters(
        self,
        cache_key: str,
        parameters: Mapping[str, str],
        *,
        is_cancelled: Callable[[], bool] | None,
    ) -> tuple[tuple[int, str, str, int | None, str, str], ...]:
        """One master search's answer, cached (every master with an image; the album's title is
        matched on reading, so the title rule can change without a new request)."""

        timestamp = _as_utc(self._now())
        cached = self._cache.get(provider="discogs", key=cache_key, now=timestamp)
        if cached is not None:
            return _parse_cached_masters(cached.payload)
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=f"{_DISCOGS_SEARCH_URL}?{urlencode(parameters)}",
                headers={
                    "Accept": "application/json",
                    "User-Agent": _USER_AGENT,
                    "Authorization": f"Discogs token={self._token}",
                },
                body=None,
                timeout=_ARTWORK_REQUEST_TIMEOUT_SECONDS,
                is_cancelled=is_cancelled,
            )
        )
        masters = _parse_master_search(payload)
        self._cache.upsert(
            provider="discogs",
            key=cache_key,
            payload={"masters": [list(master) for master in masters]},
            retrieved_at=timestamp,
            expires_at=(
                timestamp + timedelta(hours=_NEGATIVE_CACHE_HOURS)
                if not masters
                else None
                if self._cache_days is None
                else timestamp + timedelta(days=self._cache_days)
            ),
        )
        return masters


# 0.7.94 (part B): Discogs' credit of a compilation of several acts.
_VARIOUS_ARTISTS_CREDITS = frozenset({"various", "various artists"})


def _ordered_masters(
    masters: Iterable[tuple[int, str, str, int | None, str, str]],
    *,
    album: str,
    year: int | None,
    various: bool,
) -> list[tuple[int, str, str, int | None, str, str]]:
    """The masters titled as ``album``, the nearest year first; a master first released years
    after the album's year is a later album. With ``various`` (0.7.94) a Various Artists master
    counts only when it was first released in the album's own year."""

    return sorted(
        (
            master
            for master in masters
            if album_titles_match(master[2], album)
            and (year is None or master[3] is None or master[3] <= year + _LATER_YEARS)
            and (
                not various
                or master[1].casefold() not in _VARIOUS_ARTISTS_CREDITS
                or (year is not None and master[3] == year)
            )
        ),
        key=lambda master: (
            0 if year is None or master[3] is None else abs(master[3] - year),
            master[3] or 9999,
            master[0],
        ),
    )


def discogs_various_artists_master(image: CoverArtImage) -> bool:
    """A Discogs album master credited to Various Artists (0.7.94, part B)."""

    if image.provider_key != "discogs" or "/master/" not in (image.provider_url or ""):
        return False
    credit, separator, _title = (image.comment or "").partition(" · ")
    return bool(separator) and credit.strip().casefold() in _VARIOUS_ARTISTS_CREDITS


class DiscogsSingleArtworkGateway:
    """Search Discogs for the releases of a single or an EP (0.7.70, roadmap 13; personal token).

    A pre-LP single (a 45 or a 78) often had no picture sleeve: its only image is a label scan
    on Discogs, and the stores offer a modern graphic instead. The album-master search skips
    singles and the linked releases need a MusicBrainz link, so artwork discovery asks this
    gateway for a single or an EP: the releases whose title names the song (the whole title or
    one side of "A / B") and whose format is a 7-inch, 10-inch, 45 or 78 rpm (shellac) single or
    EP. Database search needs a Discogs personal access token, so the gateway is built only when
    Settings enable the Discogs catalog and a token is stored.

    0.7.71 (observed in real responses): the unfiltered relevance search crowds a popular
    song's original 78s off its first page (Bill Haley "Rock Around The Clock": 672 releases,
    no 78 among the first 25) and offers undated reissues and bootlegs. The search now asks
    format-filtered queries first (``format=Shellac`` with the original year for a single up
    to 1959, then ``format=Single`` with the year, then the wider queries) within a request
    budget, leaves out unofficial releases (and reissues when the year is known), ranks a
    single or a 78 above an EP and the original year, the release's own country and the
    preferred countries first, and offers an undated release only when nothing dated is
    found (``DiscogsSingleSearchPolicy``, Settings > Artwork).
    """

    provider_name = "Discogs single release"

    def __init__(
        self,
        *,
        http_client: JsonHttpClient,
        cache: ProviderCache,
        now: Callable[[], datetime],
        token: str,
        cache_days: int | None = 30,
        policy: DiscogsSingleSearchPolicy | None = None,
    ) -> None:
        if cache_days is not None and cache_days < 1:
            raise ValueError("Discogs artwork cache duration must be at least one day.")
        if http_client.requests_per_second > 1.0:
            raise ValueError("Discogs single searches allow at most one request per second.")
        if not token.strip():
            raise ValueError("Discogs single search requires a personal access token.")
        self._http_client = http_client
        self._cache = cache
        self._now = now
        self._token = token.strip()
        self._cache_days = cache_days
        self._policy = policy or DiscogsSingleSearchPolicy()

    @property
    def policy(self) -> DiscogsSingleSearchPolicy:
        return self._policy

    def search_single(
        self,
        *,
        artist: str,
        title: str,
        year: int | None = None,
        country: str | None = None,
        kind: str | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[CoverArtImage, ...]:
        """Single and EP releases of ``title`` by ``artist`` (the search cue), with an image.

        ``year`` is the song's original year: the queries ask that year first, a release more
        than ``policy.year_window`` years later is left out and (unless the policy offers
        them) so is a reissue. ``country`` is the release's own country (a MusicBrainz code
        such as "GB" or a Discogs name such as "UK"), ranked first. ``kind`` "ep" searches an
        EP's own releases. The artist is only the search cue: the caller judges the credit
        (another act's single of the same song is not offered).
        """

        safe_artist = _bounded_text(artist, "Discogs artist")
        safe_title = _bounded_text(title, "Discogs title")
        query_title = song_search_title(safe_title)
        policy = self._policy
        is_ep = kind == "ep"
        countries = _country_order(country, policy.countries)
        rows: dict[int, _SingleRow] = {}
        requests_made = 0
        answered = False
        for filters in _single_search_plan(year, is_ep=is_ep):
            found = self._cached_search(safe_artist, query_title, filters)
            if found is None:
                if requests_made >= policy.requests:
                    break
                if answered and is_cancelled is not None and is_cancelled():
                    break
                requests_made += 1
                try:
                    found = self._search(safe_artist, query_title, filters, is_cancelled)
                except (ProviderResponseError, OSError, RuntimeError, ValueError):
                    # A later query that fails leaves the earlier answers; the first one fails
                    # the search (the discovery reports the source as failed).
                    if not answered:
                        raise
                    break
            answered = True
            for row in found:
                rows.setdefault(row[0], row)
            if _has_original_single(rows.values(), safe_title, year, policy, is_ep=is_ep):
                break
        ordered = _ranked_singles(
            tuple(rows.values()), safe_title, year, policy, countries, is_ep=is_ep
        )
        return tuple(_single_image(*release) for release in ordered[:_SINGLE_SEARCH_LIMIT])

    def _cached_search(
        self, artist: str, title: str, filters: tuple[tuple[str, str], ...]
    ) -> tuple[_SingleRow, ...] | None:
        cached = self._cache.get(
            provider="discogs",
            key=_single_search_cache_key(artist, title, filters),
            now=_as_utc(self._now()),
        )
        return None if cached is None else _parse_cached_singles(cached.payload)

    def _search(
        self,
        artist: str,
        title: str,
        filters: tuple[tuple[str, str], ...],
        is_cancelled: Callable[[], bool] | None,
    ) -> tuple[_SingleRow, ...]:
        timestamp = _as_utc(self._now())
        query = urlencode(
            {
                "type": "release",
                "artist": ascii_quotes(artist),
                "release_title": ascii_quotes(title),
                **dict(filters),
                "per_page": str(_SINGLE_SEARCH_PAGE_SIZE),
            }
        )
        payload = self._http_client.request_json(
            HttpRequest(
                method="GET",
                url=f"{_DISCOGS_SEARCH_URL}?{query}",
                headers={
                    "Accept": "application/json",
                    "User-Agent": _USER_AGENT,
                    "Authorization": f"Discogs token={self._token}",
                },
                body=None,
                timeout=_ARTWORK_REQUEST_TIMEOUT_SECONDS,
                is_cancelled=is_cancelled,
            )
        )
        releases = _parse_single_search(payload)
        self._cache.upsert(
            provider="discogs",
            key=_single_search_cache_key(artist, title, filters),
            payload={"releases": [[*row[:4], list(row[4]), *row[5:]] for row in releases]},
            retrieved_at=timestamp,
            expires_at=(
                timestamp + timedelta(hours=_NEGATIVE_CACHE_HOURS)
                if not releases
                else None
                if self._cache_days is None
                else timestamp + timedelta(days=self._cache_days)
            ),
        )
        return releases


def discogs_searched_image(image: CoverArtImage) -> bool:
    """A Discogs image found by a search (an album master, or since 0.7.70 a single release),
    whose credit the caller judges, rather than one a MusicBrainz release links."""

    return image.provider_key == "discogs" and (
        "/master/" in (image.provider_url or "")
        or image.image_id % 100 == SINGLE_SEARCH_IMAGE_SUFFIX
    )


def _song_title_rank(release_title: str, song: str) -> int | None:
    """0 when the whole title names the song, 1 its first side, 2 another side; None when
    no side names it (0.7.70: the sides of "A / B"; 0.7.71: title variants such as "(We're
    Gonna) Rock Around The Clock" and a translated title "X = Y")."""

    if song_titles_match(release_title, song):
        return 0
    sides = [part.strip() for part in re.split(r"\s+/\s+", release_title) if part.strip()]
    for position, side in enumerate(sides):
        names = [side, *(part.strip() for part in re.split(r"\s+=\s+", side) if part.strip())]
        if any(song_titles_match(name, song) for name in names):
            return 1 if position == 0 else 2
    return None


# (release ID, artist, title, year, formats, image URL, thumbnail URL, country); 0.7.71 adds
# the country.
_SingleRow = tuple[int, str, str, int | None, tuple[str, ...], str, str, str]
_SearchFilters = tuple[tuple[str, str], ...]


def _single_search_plan(year: int | None, *, is_ep: bool) -> tuple[_SearchFilters, ...]:
    """The queries of one single search, in order (0.7.71; each costs a request unless it is
    cached).

    Observed in real responses: ``format=Shellac`` with the year found Bill Haley's 1954 US
    and UK 78s (16 releases), ``format=Single`` with the year the Kingsmen's 1963 originals
    (24). The unfiltered query (0.7.70's) comes next: it answers a small catalog whole (Les
    Paul & Mary Ford's 1951 78s and 45s) and a release whose format names no "Single"; the
    shellac releases of any year last (an original year MusicBrainz dates later).
    """

    if is_ep:
        dated: tuple[_SearchFilters, ...] = (
            ((("format", "EP"), ("year", str(year))),) if year is not None else ()
        )
        return (*dated, ())
    if year is None:
        return ((), (("format", "Shellac"),))
    if year > SHELLAC_LAST_YEAR:
        return ((("format", "Single"), ("year", str(year))), ())
    return (
        (("format", "Shellac"), ("year", str(year))),
        (("format", "Single"), ("year", str(year))),
        (),
        (("format", "Shellac"),),
    )


def _single_search_cache_key(artist: str, title: str, filters: _SearchFilters) -> str:
    material = "\0".join((artist, title, urlencode(sorted(filters)))).casefold().encode()
    return f"{_SINGLE_SEARCH_CACHE_PREFIX}{hashlib.sha256(material).hexdigest()}"


def _release_markers(formats: tuple[str, ...]) -> frozenset[str]:
    return frozenset(item.casefold() for item in formats)


def _is_ep_format(markers: frozenset[str]) -> bool:
    return bool(markers & _EP_FORMATS)


def _single_row_kept(
    row: _SingleRow,
    song: str,
    year: int | None,
    policy: DiscogsSingleSearchPolicy,
    *,
    is_ep: bool,
) -> bool:
    """A searched release that may be offered at all (0.7.71): it names the song, is no
    unofficial release, no EP when EPs are left out, no later than the year window and, with
    a known year, no reissue unless reissues are offered."""

    markers = _release_markers(row[4])
    if _song_title_rank(row[2], song) is None or markers & _UNOFFICIAL_FORMATS:
        return False
    if not is_ep and policy.eps == "never" and _is_ep_format(markers):
        return False
    if year is not None and row[3] is not None and row[3] > year + policy.year_window:
        return False
    return not (year is not None and not policy.offer_reissues and markers & _REISSUE_FORMATS)


def _original_single(
    row: _SingleRow, year: int | None, policy: DiscogsSingleSearchPolicy, *, is_ep: bool
) -> bool:
    """A dated release of the song's own kind that is no reissue (0.7.71): what ends the
    search before its next query."""

    markers = _release_markers(row[4])
    return (
        row[3] is not None
        and not markers & _REISSUE_FORMATS
        and (year is None or abs(row[3] - year) <= policy.year_window)
        and (is_ep == _is_ep_format(markers) or (not is_ep and policy.eps == "with_singles"))
    )


def _has_original_single(
    rows: Iterable[_SingleRow],
    song: str,
    year: int | None,
    policy: DiscogsSingleSearchPolicy,
    *,
    is_ep: bool,
) -> bool:
    return any(
        _single_row_kept(row, song, year, policy, is_ep=is_ep)
        and _original_single(row, year, policy, is_ep=is_ep)
        for row in rows
    )


def _ranked_singles(
    rows: tuple[_SingleRow, ...],
    song: str,
    year: int | None,
    policy: DiscogsSingleSearchPolicy,
    countries: tuple[str, ...],
    *,
    is_ep: bool,
) -> list[_SingleRow]:
    """The releases to offer, best first (0.7.71).

    Dated before undated (an undated release only when nothing dated is left, and only when
    the policy offers them), originals before reissues, the original year first, a single or
    a 78 before an EP (an EP's own release first for an EP; equal when the policy ranks them
    with the singles), the release's own country and the preferred countries in order, a
    stock copy before a promo (its label is the white promotional one), the whole title
    before the A side before another side, then the lowest release number.
    """

    kept = [row for row in rows if _single_row_kept(row, song, year, policy, is_ep=is_ep)]
    if any(row[3] is not None for row in kept):
        kept = [row for row in kept if row[3] is not None]
    elif not policy.offer_undated:
        return []
    folded_countries = [value.casefold() for value in countries]

    def rank(row: _SingleRow) -> tuple[int, ...]:
        markers = _release_markers(row[4])
        ep_format = _is_ep_format(markers)
        if is_ep:
            format_rank = 0 if ep_format else 1
        else:
            format_rank = 1 if ep_format and policy.eps != "with_singles" else 0
        country = row[7].casefold()
        return (
            1 if markers & _REISSUE_FORMATS else 0,
            0 if year is None or row[3] is None else abs(row[3] - year),
            row[3] or 9999,
            format_rank,
            folded_countries.index(country)
            if country in folded_countries
            else len(folded_countries),
            1 if markers & _PROMO_FORMATS else 0,
            _song_title_rank(row[2], song) or 0,
            row[0],
        )

    return sorted(kept, key=rank)


def _country_order(own: str | None, preferred: tuple[str, ...]) -> tuple[str, ...]:
    """The release's own country (a MusicBrainz code read as Discogs names it), then the
    preferred countries (0.7.71)."""

    text = " ".join((own or "").split())
    named = _DISCOGS_COUNTRY_NAMES.get(text.upper(), text if len(text) > 2 else "")
    ordered = [named] if named else []
    for value in preferred:
        if value.casefold() not in {item.casefold() for item in ordered}:
            ordered.append(value)
    return tuple(ordered)


def _parse_single_search(payload: Mapping[str, object]) -> tuple[_SingleRow, ...]:
    """(release ID, artist, title, year, formats, image URL, thumbnail URL, country) of the
    single and EP releases with an image; an LP, album or compilation is skipped (0.7.70).
    Every other release is kept, so the offering rules can change without a new request."""

    rows = payload.get("results")
    if not isinstance(rows, list) or len(rows) > 100:
        raise ProviderResponseError("Discogs release search response is invalid.")
    releases: list[_SingleRow] = []
    for row in rows:
        if not isinstance(row, Mapping) or row.get("type", "release") != "release":
            continue
        raw_id = row.get("id")
        combined = row.get("title")
        image_url = row.get("cover_image")
        thumbnail_url = row.get("thumb") or image_url
        raw_formats = row.get("format")
        formats = tuple(
            item.strip()[:40]
            for item in (raw_formats if isinstance(raw_formats, list) else [])[:12]
            if isinstance(item, str) and item.strip()
        )
        folded = {item.casefold() for item in formats}
        if (
            not isinstance(raw_id, int)
            or isinstance(raw_id, bool)
            or not 0 < raw_id < 10**12
            or not isinstance(combined, str)
            or " - " not in combined
            or not isinstance(image_url, str)
            or not isinstance(thumbnail_url, str)
            or not provider_artwork_url_permitted("discogs", image_url)
            or not provider_artwork_url_permitted("discogs", thumbnail_url)
            or not folded & _SINGLE_RELEASE_FORMATS
            or folded & _ALBUM_FORMATS
            or any(release[0] == raw_id for release in releases)
        ):
            continue
        credited, title = (part.strip() for part in combined.split(" - ", 1))
        if not credited or not title:
            continue
        raw_year = row.get("year")
        year = (
            int(raw_year)
            if isinstance(raw_year, (int, str))
            and not isinstance(raw_year, bool)
            and str(raw_year).isdecimal()
            and 1000 <= int(raw_year) <= 9999
            else None
        )
        raw_country = row.get("country")
        country = (
            " ".join(raw_country.split())[:60]
            if isinstance(raw_country, str) and "\x00" not in raw_country
            else ""
        )
        releases.append(
            (
                raw_id,
                _DISCOGS_NAME_NUMBER.sub("", credited.rstrip("*")).strip()[:300],
                title[:300],
                year,
                formats,
                _discogs_image_url(image_url),
                _discogs_image_url(thumbnail_url),
                country,
            )
        )
    return tuple(releases)


def _parse_cached_singles(payload: Mapping[str, object]) -> tuple[_SingleRow, ...]:
    rows = payload.get("releases")
    if not isinstance(rows, list) or len(rows) > 100:
        raise ProviderResponseError("Cached Discogs single releases are invalid.")
    releases: list[_SingleRow] = []
    for row in rows:
        if (
            not isinstance(row, list)
            or len(row) != 8
            or not isinstance(row[0], int)
            or not all(isinstance(value, str) for value in (row[1], row[2], row[5], row[6], row[7]))
            or not (row[3] is None or isinstance(row[3], int))
            or not isinstance(row[4], list)
            or not all(isinstance(value, str) for value in row[4])
        ):
            raise ProviderResponseError("Cached Discogs single release is invalid.")
        releases.append(
            (
                row[0],
                row[1],
                row[2],
                row[3],
                tuple(row[4]),
                _discogs_image_url(row[5]),
                _discogs_image_url(row[6]),
                row[7],
            )
        )
    return tuple(releases)


def _single_image(
    release_id: int,
    artist: str,
    title: str,
    year: int | None,
    formats: tuple[str, ...],
    image_url: str,
    thumbnail_url: str,
    country: str = "",
) -> CoverArtImage:
    """The release's primary image (its sleeve, or its label when it had no sleeve)."""

    details = ", ".join(value for value in (str(year) if year else "", country, *formats) if value)
    return CoverArtImage(
        image_id=release_id * 100 + SINGLE_SEARCH_IMAGE_SUFFIX,
        image_url=image_url,
        thumbnail_urls=(("150", thumbnail_url),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=f"{artist} · {title}" + (f" ({details})" if details else ""),
        provider_key="discogs",
        provider_name="Discogs",
        provider_url=f"https://www.discogs.com/release/{release_id}",
    )


def _parse_master_search(
    payload: Mapping[str, object],
) -> tuple[tuple[int, str, str, int | None, str, str], ...]:
    """(master ID, artist, title, year, image URL, thumbnail URL) of album masters with an
    image; a single's master is skipped."""

    rows = payload.get("results")
    if not isinstance(rows, list) or len(rows) > 100:
        raise ProviderResponseError("Discogs master search response is invalid.")
    masters: list[tuple[int, str, str, int | None, str, str]] = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        raw_id = row.get("master_id") or row.get("id")
        combined = row.get("title")
        image_url = row.get("cover_image")
        thumbnail_url = row.get("thumb") or image_url
        if (
            not isinstance(raw_id, int)
            or isinstance(raw_id, bool)
            or not 0 < raw_id < 10**12
            or not isinstance(combined, str)
            or " - " not in combined
            or not isinstance(image_url, str)
            or not isinstance(thumbnail_url, str)
            or not provider_artwork_url_permitted("discogs", image_url)
            or not provider_artwork_url_permitted("discogs", thumbnail_url)
            or any(master[0] == raw_id for master in masters)
        ):
            continue
        credited, title = (part.strip() for part in combined.split(" - ", 1))
        if not credited or not title or _single_format(row.get("format")):
            continue
        raw_year = row.get("year")
        year = (
            int(raw_year)
            if isinstance(raw_year, (int, str))
            and not isinstance(raw_year, bool)
            and str(raw_year).isdecimal()
            and 1000 <= int(raw_year) <= 9999
            else None
        )
        masters.append(
            (
                raw_id,
                _DISCOGS_NAME_NUMBER.sub("", credited.rstrip("*")).strip()[:300],
                title[:300],
                year,
                _discogs_image_url(image_url),
                _discogs_image_url(thumbnail_url),
            )
        )
    return tuple(masters)


def _single_format(value: object) -> bool:
    """A master released as a single or EP only (a 7-inch, a maxi-single), not an album."""

    formats = (
        {item.casefold() for item in value if isinstance(item, str)}
        if isinstance(value, list)
        else set()
    )
    return bool(formats & _SINGLE_FORMATS) and not formats & _ALBUM_FORMATS


def _parse_cached_masters(
    payload: Mapping[str, object],
) -> tuple[tuple[int, str, str, int | None, str, str], ...]:
    rows = payload.get("masters")
    if not isinstance(rows, list) or len(rows) > 100:
        raise ProviderResponseError("Cached Discogs masters are invalid.")
    masters: list[tuple[int, str, str, int | None, str, str]] = []
    for row in rows:
        if (
            not isinstance(row, list)
            or len(row) != 6
            or not isinstance(row[0], int)
            or not all(isinstance(value, str) for value in (row[1], row[2], row[4], row[5]))
            or not (row[3] is None or isinstance(row[3], int))
        ):
            raise ProviderResponseError("Cached Discogs master is invalid.")
        masters.append(
            (
                row[0],
                row[1],
                row[2],
                row[3],
                _discogs_image_url(row[4]),
                _discogs_image_url(row[5]),
            )
        )
    return tuple(masters)


def _master_image(
    master_id: int,
    artist: str,
    title: str,
    year: int | None,
    image_url: str,
    thumbnail_url: str,
) -> CoverArtImage:
    del year
    return CoverArtImage(
        # Distinct from release images (release number x 100 + image index, at most 31).
        image_id=master_id * 100 + MASTER_IMAGE_SUFFIX,
        image_url=image_url,
        thumbnail_urls=(("150", thumbnail_url),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=f"{artist} · {title}",
        provider_key="discogs",
        provider_name="Discogs",
        provider_url=f"https://www.discogs.com/master/{master_id}",
    )


def _linked_discogs_release_id(
    payload: Mapping[str, object], *, expected_release_id: str
) -> int | None:
    if payload.get("id") != expected_release_id:
        raise ProviderResponseError("MusicBrainz linked-release response identity is invalid.")
    relations = payload.get("relations", [])
    if not isinstance(relations, list) or len(relations) > _MAX_RELATIONS:
        raise ProviderResponseError("MusicBrainz linked-release relations are invalid.")
    release_ids: list[int] = []
    for raw in relations:
        if not isinstance(raw, Mapping):
            raise ProviderResponseError("MusicBrainz linked-release relation is invalid.")
        if raw.get("type") != "discogs":
            continue
        url = raw.get("url")
        resource = url.get("resource") if isinstance(url, Mapping) else None
        if not isinstance(resource, str):
            raise ProviderResponseError("MusicBrainz Discogs relation is invalid.")
        parsed = urlsplit(resource)
        parts = tuple(part for part in parsed.path.split("/") if part)
        if (
            parsed.scheme.casefold() != "https"
            or (parsed.hostname or "").casefold() not in {"discogs.com", "www.discogs.com"}
            or len(parts) < 2
            or parts[0].casefold() != "release"
            or not parts[1].isdecimal()
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port not in {None, 443}
        ):
            raise ProviderResponseError("MusicBrainz Discogs relation destination is invalid.")
        release_ids.append(int(parts[1]))
    return min(release_ids) if release_ids else None


def _parse_discogs_release(
    payload: Mapping[str, object], *, expected_discogs_release_id: int
) -> tuple[CoverArtImage, ...]:
    if payload.get("id") != expected_discogs_release_id:
        raise ProviderResponseError("Discogs release response identity is invalid.")
    title = _bounded_text(payload.get("title"), "Discogs release title")
    provider_url = _discogs_provider_url(payload.get("uri"), expected_discogs_release_id)
    artist = _discogs_artist(payload.get("artists"))
    raw_images = payload.get("images", [])
    if not isinstance(raw_images, list) or len(raw_images) > _MAX_IMAGES:
        raise ProviderResponseError("Discogs release images are invalid.")
    images: list[CoverArtImage] = []
    seen_urls: set[str] = set()
    for index, raw in enumerate(raw_images):
        if not isinstance(raw, Mapping):
            raise ProviderResponseError("Discogs release image is invalid.")
        image_url = _discogs_image_url(raw.get("uri"))
        thumbnail_url = _discogs_image_url(raw.get("uri150"))
        if image_url in seen_urls:
            continue
        seen_urls.add(image_url)
        width = _dimension(raw.get("width"), "width")
        height = _dimension(raw.get("height"), "height")
        image_type = raw.get("type")
        if image_type not in {"primary", "secondary"}:
            raise ProviderResponseError("Discogs release image type is invalid.")
        maximum_dimension = max(width, height)
        images.append(
            CoverArtImage(
                image_id=expected_discogs_release_id * 100 + index,
                image_url=image_url,
                thumbnail_urls=(("150", thumbnail_url), (str(maximum_dimension), image_url)),
                types=("Front",) if image_type == "primary" else (),
                front=image_type == "primary",
                back=False,
                approved=image_type == "primary",
                comment=f"{artist} · {title}",
                provider_key="discogs",
                provider_name="Discogs",
                provider_url=provider_url,
            )
        )
    return tuple(
        sorted(
            images,
            key=lambda image: (
                not image.front,
                -image.preferred_thumbnail_dimension,
                image.image_id,
            ),
        )
    )


def _parse_cached_images(
    payload: Mapping[str, object], expected_release_id: str
) -> tuple[CoverArtImage, ...]:
    if payload.get("musicbrainz_release_id") != expected_release_id:
        raise ProviderResponseError("Cached Discogs artwork identity is invalid.")
    raw_images = payload.get("images")
    if not isinstance(raw_images, list) or len(raw_images) > _MAX_IMAGES:
        raise ProviderResponseError("Cached Discogs artwork is invalid.")
    images: list[CoverArtImage] = []
    for raw in raw_images:
        if not isinstance(raw, Mapping):
            raise ProviderResponseError("Cached Discogs artwork image is invalid.")
        image_url = _discogs_image_url(raw.get("image_url"))
        thumbnail_url = _discogs_image_url(raw.get("thumbnail_url"))
        image_id = raw.get("image_id")
        dimension = _dimension(raw.get("dimension"), "dimension")
        front = raw.get("front")
        provider_url = raw.get("provider_url")
        comment = raw.get("comment")
        if (
            not isinstance(image_id, int)
            or isinstance(image_id, bool)
            or not isinstance(front, bool)
            or not isinstance(comment, str)
            or len(comment) > 600
        ):
            raise ProviderResponseError("Cached Discogs artwork fields are invalid.")
        images.append(
            CoverArtImage(
                image_id=image_id,
                image_url=image_url,
                thumbnail_urls=(("150", thumbnail_url), (str(dimension), image_url)),
                types=("Front",) if front else (),
                front=front,
                back=False,
                approved=front,
                comment=comment,
                provider_key="discogs",
                provider_name="Discogs",
                provider_url=_discogs_provider_url(provider_url, None),
            )
        )
    return tuple(images)


def _cache_payload(release_id: str, images: tuple[CoverArtImage, ...]) -> dict[str, object]:
    return {
        "musicbrainz_release_id": release_id,
        "images": [
            {
                "image_id": image.image_id,
                "image_url": image.image_url,
                "thumbnail_url": dict(image.thumbnail_urls)["150"],
                "dimension": image.preferred_thumbnail_dimension,
                "front": image.front,
                "comment": image.comment,
                "provider_url": image.provider_url,
            }
            for image in images
        ],
    }


def _discogs_artist(value: object) -> str:
    if not isinstance(value, list) or not value or len(value) > 64:
        raise ProviderResponseError("Discogs release artist credits are invalid.")
    first = value[0]
    if not isinstance(first, Mapping):
        raise ProviderResponseError("Discogs release artist credit is invalid.")
    return _bounded_text(first.get("name"), "Discogs release artist")


def _discogs_provider_url(value: object, expected_id: int | None) -> str:
    if not isinstance(value, str):
        raise ProviderResponseError("Discogs release provenance URL is invalid.")
    parsed = urlsplit(value)
    parts = tuple(part for part in parsed.path.split("/") if part)
    if (
        parsed.scheme.casefold() != "https"
        or (parsed.hostname or "").casefold() not in {"discogs.com", "www.discogs.com"}
        or len(parts) < 2
        or parts[0].casefold() != "release"
        or not parts[1].split("-", 1)[0].isdecimal()
        or (expected_id is not None and int(parts[1].split("-", 1)[0]) != expected_id)
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in {None, 443}
    ):
        raise ProviderResponseError("Discogs release provenance URL is invalid.")
    return value


def _discogs_image_url(value: object) -> str:
    if not isinstance(value, str) or not provider_artwork_url_permitted("discogs", value):
        raise ProviderResponseError("Discogs artwork URL is invalid.")
    parsed = urlsplit(value)
    if parsed.username is not None or parsed.password is not None or parsed.port not in {None, 443}:
        raise ProviderResponseError("Discogs artwork URL is invalid.")
    return value


def _dimension(value: object, label: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= _MAX_DIMENSION:
        raise ProviderResponseError(f"Discogs artwork {label} is invalid.")
    return value


def _bounded_text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 500 or "\x00" in value:
        raise ProviderResponseError(f"{label} is invalid.")
    return value.strip()


def _canonical_uuid(value: str) -> str:
    try:
        parsed = UUID(value)
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("Discogs artwork requires a canonical MusicBrainz release ID.") from exc
    if str(parsed) != value:
        raise ValueError("Discogs artwork requires a canonical MusicBrainz release ID.")
    return value


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Provider timestamps must be timezone-aware.")
    return value.astimezone(UTC)
