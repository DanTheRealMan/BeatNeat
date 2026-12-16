"""0.7.71 (part A): the Discogs single search, fixed against real Discogs responses.

A read-only probe of 0.7.70's ``DiscogsSingleArtworkGateway.search_single`` (13
requests) found that the unfiltered relevance search crowds a popular song's original 78s off
its first page (Bill Haley "Rock Around The Clock": 672 releases and no 78 among the first 25;
Elvis Presley "Heartbreak Hotel" and Patti Page "Tennessee Waltz" none either), offers undated
reissues and "Unofficial Release" bootlegs (Patti Page: no dated single, five undated offers,
two of them bootlegs) and ranks four-track EPs like the single (Elvis, 1956). Format-filtered
queries (``format=Shellac`` with the year, ``format=Single`` with the year) answered with the
originals. The pages are in ``data/discogs_single_search_20261016.json`` (public catalog data,
trimmed); a fake client answers each query with the page Discogs gave for exactly that query.
No network.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from tests.unit.providers.test_v0730_reviewer_album_providers import _NOW, _TOKEN, FakeCache

from beatneat.application.provider_runtime import discogs_single_search_policy
from beatneat.config import UserSettings
from beatneat.domain.album_title import song_search_title, song_titles_match
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.providers.discogs import (
    SINGLE_SEARCH_IMAGE_SUFFIX,
    DiscogsSingleArtworkGateway,
    DiscogsSingleSearchPolicy,
)
from beatneat.providers.http import HttpRequest, ProviderResponseError

_PAGES = json.loads(
    (Path(__file__).parent / "data" / "discogs_single_search_20261016.json").read_text(
        encoding="utf-8"
    )
)["pages"]


def _page(release_title: str, **filters: str) -> dict[str, Any]:
    return next(
        page
        for page in _PAGES
        if page["release_title"] == release_title and page["filters"] == filters
    )


def _year_subset(page: Mapping[str, Any], year: int) -> dict[str, Any]:
    """What Discogs answers with ``year=`` added to a query whose whole answer fits one page."""

    assert page["items"] == len(page["results"]), "only a complete answer can be subset"
    return {"results": [row for row in page["results"] if row.get("year") == str(year)]}


class _Discogs:
    """Answers each search with the page recorded for exactly its filters; any other query
    finds nothing (as a format-filtered query of a song Discogs has no such release of)."""

    requests_per_second = 1.0

    def __init__(
        self,
        answers: Mapping[tuple[tuple[str, str], ...], Mapping[str, Any]],
        *,
        fail_on: int | None = None,
    ) -> None:
        self.answers = answers
        self.fail_on = fail_on
        self.requests: list[HttpRequest] = []

    def queries(self) -> list[dict[str, str]]:
        return [
            {key: values[0] for key, values in parse_qs(urlsplit(request.url).query).items()}
            for request in self.requests
        ]

    def filters(self) -> list[tuple[tuple[str, str], ...]]:
        return [
            tuple(sorted((key, query[key]) for key in ("format", "year") if key in query))
            for query in self.queries()
        ]

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        self.requests.append(request)
        if self.fail_on is not None and len(self.requests) == self.fail_on:
            raise ProviderResponseError("Discogs is unavailable.")
        query = self.queries()[-1]
        key = tuple(sorted((name, query[name]) for name in ("format", "year") if name in query))
        answer = self.answers.get(key)
        return {"results": list(answer["results"])} if answer is not None else {"results": []}


def _gateway(
    client: _Discogs, policy: DiscogsSingleSearchPolicy | None = None, cache: Any = None
) -> DiscogsSingleArtworkGateway:
    return DiscogsSingleArtworkGateway(
        http_client=client,  # type: ignore[arg-type]
        cache=cache or FakeCache(),  # type: ignore[arg-type]
        now=lambda: _NOW,
        token=_TOKEN,
        policy=policy,
    )


def _ids(images: tuple[CoverArtImage, ...]) -> list[int]:
    assert {image.image_id % 100 for image in images} <= {SINGLE_SEARCH_IMAGE_SUFFIX}
    return [image.image_id // 100 for image in images]


def _rows(*pages: Mapping[str, Any]) -> dict[int, dict[str, Any]]:
    return {row["id"]: row for page in pages for row in page["results"]}


_SHELLAC = (("format", "Shellac"),)
_SINGLE = (("format", "Single"),)


def _with_year(filters: tuple[tuple[str, str], ...], year: int) -> tuple[tuple[str, str], ...]:
    return tuple(sorted((*filters, ("year", str(year)))))


def test_the_unfiltered_first_page_of_a_popular_song_holds_no_78() -> None:
    """The evidence: 0.7.70's only query answers 25 of 672 releases and none is a 78."""

    for title in ("Rock Around The Clock", "Heartbreak Hotel", "Tennessee Waltz"):
        page = _page(title)
        assert page["items"] > 100
        assert not any("Shellac" in row["format"] for row in page["results"]), title


def test_bill_haleys_1954_78s_are_found_by_the_shellac_query_of_the_year() -> None:
    haley_1954 = _page("Rock Around The Clock", format="Shellac", year="1954")
    client = _Discogs({_with_year(_SHELLAC, 1954): haley_1954, (): _page("Rock Around The Clock")})

    images = _gateway(client).search_single(
        artist="Bill Haley And His Comets",
        title="(We're Gonna) Rock Around the Clock",
        year=1954,
        country="US",
    )

    # One request: the 78s of the original year, asked by the song's core title.
    assert client.filters() == [_with_year(_SHELLAC, 1954)]
    query = client.queries()[0]
    assert (query["type"], query["artist"], query["release_title"]) == (
        "release",
        "Bill Haley And His Comets",
        "Rock Around the Clock",
    )
    rows = _rows(haley_1954)
    offered = [rows[release_id] for release_id in _ids(images)]
    assert len(offered) == 8
    assert all(row["year"] == "1954" and "Shellac" in row["format"] for row in offered)
    # The US Decca originals first (the release's own country), the B side naming the song.
    assert {row["country"] for row in offered[:5]} == {"US"}
    assert "(We're Gonna) Rock Around The Clock" in offered[0]["title"]
    assert images[0].comment is not None and "(1954, US, Shellac" in images[0].comment
    # A British release ranks its own country's 78s first.
    uk_first = _gateway(_Discogs({_with_year(_SHELLAC, 1954): haley_1954})).search_single(
        artist="Bill Haley And His Comets",
        title="Rock Around the Clock",
        year=1954,
        country="GB",
    )
    assert rows[_ids(uk_first)[0]]["country"] == "UK"


def test_078s_of_elvis_rank_by_the_release_country_and_the_preferred_countries() -> None:
    shellac = _page("Heartbreak Hotel", format="Shellac")
    answers = {_with_year(_SHELLAC, 1956): _year_subset(shellac, 1956)}
    rows = _rows(shellac)

    def first_country(**options: Any) -> str:
        policy = options.pop("policy", None)
        images = _gateway(_Discogs(answers), policy).search_single(
            artist="Elvis Presley", title="Heartbreak Hotel", year=1956, **options
        )
        assert all(rows[release_id]["year"] == "1956" for release_id in _ids(images))
        return str(rows[_ids(images)[0]]["country"])

    assert first_country() == "US"
    assert first_country(country="GB") == "UK"
    assert first_country(country="XE") == "US"  # Europe pressed none: the preferred ones
    assert first_country(policy=DiscogsSingleSearchPolicy(countries=("Canada",))) == "Canada"


def test_a_single_ranks_above_its_eps_and_the_ep_policy_is_selectable() -> None:
    unfiltered = _page("Heartbreak Hotel")
    rows = _rows(unfiltered)
    # The filtered queries of 1956 find nothing here, so the unfiltered page answers.
    client = _Discogs({(): unfiltered})

    images = _gateway(client).search_single(
        artist="Elvis Presley", title="Heartbreak Hotel", year=1956, country="US"
    )

    assert client.filters() == [_with_year(_SHELLAC, 1956), _with_year(_SINGLE, 1956), ()]
    offered = [rows[release_id] for release_id in _ids(images)]
    # The UK single of 1956 first, then the 1956 EPs, the US ones first.
    assert offered[0]["id"] == 27615072 and "Single" in offered[0]["format"]
    assert [row["country"] for row in offered[1:3]] == ["US", "US"]
    assert all("EP" in row["format"] for row in offered[1:5])
    # Reissues (1997) and later singles (1971, 1988) are not offered.
    assert all(int(row["year"]) <= 1958 for row in offered)
    assert not any("Reissue" in row["format"] for row in offered)

    never = _gateway(_Discogs({(): unfiltered}), DiscogsSingleSearchPolicy(eps="never"))
    without_eps = never.search_single(artist="Elvis Presley", title="Heartbreak Hotel", year=1956)
    assert not any("EP" in rows[release_id]["format"] for release_id in _ids(without_eps))
    assert 27615072 in _ids(without_eps)
    together = _gateway(_Discogs({(): unfiltered}), DiscogsSingleSearchPolicy(eps="with_singles"))
    with_singles = together.search_single(
        artist="Elvis Presley", title="Heartbreak Hotel", year=1956, country="US"
    )
    assert rows[_ids(with_singles)[0]]["country"] == "US"
    assert "EP" in rows[_ids(with_singles)[0]]["format"]


def test_unofficial_releases_are_never_offered_and_undated_ones_only_as_a_last_resort() -> None:
    unfiltered = _page("Tennessee Waltz")
    rows = _rows(unfiltered)
    assert sum("Unofficial Release" in row["format"] for row in unfiltered["results"]) == 3

    images = _gateway(_Discogs({(): unfiltered})).search_single(
        artist="Patti Page", title="The Tennessee Waltz", year=1950
    )

    offered = [rows[release_id] for release_id in _ids(images)]
    # Nothing dated within two years of 1950 is on the page: the undated singles are the
    # last resort, an undated EP after them, never a bootleg.
    assert offered and all("year" not in row for row in offered)
    assert not any("Unofficial Release" in row["format"] for row in offered)
    assert "EP" in offered[-1]["format"] and "EP" not in offered[0]["format"]
    assert (
        _gateway(
            _Discogs({(): unfiltered}), DiscogsSingleSearchPolicy(offer_undated=False)
        ).search_single(artist="Patti Page", title="The Tennessee Waltz", year=1950)
        == ()
    )

    # A fourth search (78s of any year) finds the 1950 Mercury 78s: the undated rows go.
    shellac = _page("Tennessee Waltz", format="Shellac")
    client = _Discogs({(): unfiltered, _SHELLAC: shellac})
    found = _gateway(client, DiscogsSingleSearchPolicy(requests=4)).search_single(
        artist="Patti Page", title="The Tennessee Waltz", year=1950
    )
    assert client.filters()[-1] == _SHELLAC
    shellac_rows = _rows(shellac)
    first = shellac_rows[_ids(found)[0]]
    assert (first["year"], first["country"]) == ("1950", "US")
    assert "- The Tennessee Waltz /" in first["title"]
    assert all("year" in shellac_rows[release_id] for release_id in _ids(found))


def test_reissues_are_left_out_with_a_known_year_unless_offered() -> None:
    unfiltered = _page("Rock Around The Clock")
    rows = _rows(unfiltered)
    # The 1968 French EP and the 1973 French single are marked Reissue.
    reissues = {
        row["id"]
        for row in unfiltered["results"]
        if "Reissue" in row["format"] and row.get("year") in {"1968", "1973"}
    }
    assert reissues == {14407012, 24905681}
    # A year and a window that reach both reissues, so only the reissue rule decides.
    wide = {"year_window": 10}

    default = _gateway(_Discogs({(): unfiltered}), DiscogsSingleSearchPolicy(**wide))
    offered = _ids(
        default.search_single(
            artist="Bill Haley And His Comets", title="Rock Around the Clock", year=1963
        )
    )
    assert offered and not reissues.intersection(offered)

    offering = _gateway(
        _Discogs({(): unfiltered}), DiscogsSingleSearchPolicy(offer_reissues=True, **wide)
    )
    with_reissues = _ids(
        offering.search_single(
            artist="Bill Haley And His Comets", title="Rock Around the Clock", year=1963
        )
    )
    assert reissues <= set(with_reissues)
    # Every original before every reissue.
    flags = ["Reissue" in rows[release_id]["format"] for release_id in with_reissues]
    assert flags == sorted(flags)


def test_the_kingsmens_1963_45s_come_from_the_single_query_of_the_year() -> None:
    singles = _page("Louie Louie", format="Single", year="1963")
    client = _Discogs({_with_year(_SINGLE, 1963): singles, (): _page("Louie Louie")})

    images = _gateway(client).search_single(
        artist="The Kingsmen", title="Louie Louie", year=1963, country="US"
    )

    assert client.filters() == [_with_year(_SINGLE, 1963)]
    rows = _rows(singles)
    offered = [rows[release_id] for release_id in _ids(images)]
    assert all(row["year"] == "1963" for row in offered)
    assert all(row["country"] == "US" for row in offered)
    # Stock copies before the promos (a promo's label is the white promotional one).
    promo = ["Promo" in row["format"] for row in offered]
    assert promo == sorted(promo)


def test_a_small_catalog_is_answered_whole_by_the_unfiltered_query() -> None:
    client = _Discogs({(): _page("How High the Moon")})

    images = _gateway(client).search_single(
        artist="Les Paul & Mary Ford", title="How High the Moon", year=1951, country="US"
    )

    assert client.filters() == [_with_year(_SHELLAC, 1951), _with_year(_SINGLE, 1951), ()]
    rows = _rows(_page("How High the Moon"))
    offered = [rows[release_id] for release_id in _ids(images)]
    assert [row["year"] for row in offered[:3]] == ["1951", "1951", "1951"]
    assert {row["country"] for row in offered[:3]} == {"US"}
    assert any("Shellac" in row["format"] for row in offered[:3])
    assert all(int(row["year"]) <= 1953 for row in offered)


def test_the_request_budget_and_the_cache_of_each_query() -> None:
    unfiltered = _page("Heartbreak Hotel")
    cache = FakeCache()
    client = _Discogs({(): unfiltered})

    first = _gateway(client, DiscogsSingleSearchPolicy(requests=1), cache).search_single(
        artist="Elvis Presley", title="Heartbreak Hotel", year=1956
    )

    # One request: the 78s of 1956, which found nothing here.
    assert first == () and client.filters() == [_with_year(_SHELLAC, 1956)]
    # A larger budget asks only what is not cached yet; each query is cached on its own.
    second = _gateway(client, DiscogsSingleSearchPolicy(requests=2), cache).search_single(
        artist="Elvis Presley", title="Heartbreak Hotel", year=1956
    )
    assert client.filters()[1:] == [_with_year(_SINGLE, 1956), ()]
    assert second
    assert all(key.startswith("single-release-search:v2:") for _provider, key in cache.records)
    assert len(cache.records) == 3
    # Another choice reads the cached answers again without a request.
    again = _gateway(client, DiscogsSingleSearchPolicy(eps="never"), cache).search_single(
        artist="Elvis Presley", title="Heartbreak Hotel", year=1956
    )
    assert len(client.requests) == 3 and again and len(again) < len(second)
    assert _TOKEN not in json.dumps([record.payload for record in cache.records.values()])


def test_a_later_query_that_fails_keeps_the_earlier_answers() -> None:
    unfiltered = _page("Tennessee Waltz")
    client = _Discogs({(): unfiltered}, fail_on=3)
    # 1950: the 78s and the singles of the year answer nothing; the third request fails.
    with pytest.raises(ProviderResponseError):
        _gateway(_Discogs({}, fail_on=1)).search_single(
            artist="Patti Page", title="Tennessee Waltz", year=1950
        )
    assert (
        _gateway(client).search_single(artist="Patti Page", title="Tennessee Waltz", year=1950)
        == ()
    )
    assert len(client.requests) == 3


def test_title_variants_and_the_search_title() -> None:
    assert song_titles_match("(We're Gonna) Rock Around The Clock", "Rock Around the Clock")
    assert song_titles_match("Rock Around The Clock", "(We're Gonna) Rock Around the Clock")
    assert song_titles_match("The Tennessee Waltz", "Tennessee Waltz")
    assert song_titles_match("Louie, Louie", "Louie Louie")
    assert not song_titles_match("Thirteen Women", "Rock Around the Clock")
    assert song_search_title("(We're Gonna) Rock Around the Clock") == "Rock Around the Clock"
    assert song_search_title("The Tennessee Waltz") == "Tennessee Waltz"
    assert song_search_title("Heartbreak Hotel (Remastered)") == "Heartbreak Hotel"
    # A translated title names the song on either side of "=" (Argentina, 1954).
    haley = _page("Rock Around The Clock", format="Shellac", year="1954")
    images = _gateway(_Discogs({_with_year(_SHELLAC, 1954): haley})).search_single(
        artist="Bill Haley And His Comets",
        title="Rock Around the Clock",
        year=1954,
        country="AR",
    )
    assert _ids(images)[0] == 14994020


def test_the_policy_comes_from_the_settings_and_is_bounded() -> None:
    settings = UserSettings(
        artwork_discogs_single_requests=5,
        artwork_discogs_single_eps="never",
        artwork_discogs_single_offer_reissues=True,
        artwork_discogs_single_offer_undated=False,
        artwork_discogs_single_year_window=0,
        artwork_discogs_single_countries="UK,  Canada ",
    )
    assert discogs_single_search_policy(settings) == DiscogsSingleSearchPolicy(
        requests=5,
        eps="never",
        offer_reissues=True,
        offer_undated=False,
        year_window=0,
        countries=("UK", "Canada"),
    )
    assert discogs_single_search_policy(UserSettings()) == DiscogsSingleSearchPolicy()
    assert UserSettings(artwork_discogs_single_countries="").artwork_discogs_single_countries == ""
    for bad in ("US, us", "U$", ", ".join(f"Country{chr(65 + index)}" for index in range(9))):
        with pytest.raises(ValueError):
            UserSettings(artwork_discogs_single_countries=bad)
    for bad_policy in (
        {"requests": 0},
        {"requests": 7},
        {"eps": "first"},
        {"year_window": 11},
        {"countries": ("",)},
    ):
        with pytest.raises(ValueError):
            DiscogsSingleSearchPolicy(**bad_policy)


def test_discovery_passes_the_release_country_and_kind_to_a_gateway_that_takes_them() -> None:
    from tests.unit.application.test_v0765_linked_discogs_artwork import _Linked
    from tests.unit.application.test_v0770_singles_artwork import _discover, _service

    class _CountrySingles:
        provider_name = "Discogs single release"

        def __init__(self) -> None:
            self.asked: list[dict[str, Any]] = []

        def search_single(
            self,
            *,
            artist: str,
            title: str,
            year: int | None = None,
            country: str | None = None,
            kind: str | None = None,
        ) -> tuple[CoverArtImage, ...]:
            self.asked.append({"year": year, "country": country, "kind": kind})
            return ()

    singles = _CountrySingles()
    _discover(
        _service(_Linked(), singles),  # type: ignore[arg-type]
        release_types=("ep",),
        release_country="GB",
    )

    assert singles.asked == [{"year": 1960, "country": "GB", "kind": "ep"}]
