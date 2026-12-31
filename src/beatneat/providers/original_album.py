"""Composition boundary for independent structured original-album catalogs."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Protocol

from beatneat.providers.http import ProviderHttpError, ProviderResponseError
from beatneat.providers.presence import ProviderAwayError
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch


class OriginalAlbumGateway(Protocol):
    """One bounded provider of structured track-to-album relationships."""

    def search_original_albums(
        self,
        *,
        title: str,
        artist: str,
        limit: int = 5,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[WikidataOriginalAlbumMatch, ...]: ...


class CombinedOriginalAlbumGateway:
    """Merge independent catalog results while tolerating one unavailable source."""

    provider_name = "Structured original-album catalogs"

    def __init__(self, *providers: OriginalAlbumGateway) -> None:
        if not providers:
            raise ValueError("At least one original-album provider is required.")
        self.providers = providers

    def search_original_albums(
        self,
        *,
        title: str,
        artist: str,
        limit: int = 5,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[WikidataOriginalAlbumMatch, ...]:
        # These catalogs are independent hosts with independent quotas. Start them together so
        # a slow catalog cannot make every other source wait behind it, then merge in configured
        # order to keep ranking deterministic.
        workers = min(4, len(self.providers))
        futures: list[Future[tuple[WikidataOriginalAlbumMatch, ...]]]
        with ThreadPoolExecutor(
            max_workers=workers,
            thread_name_prefix="original-album-catalog",
        ) as executor:
            futures = [
                executor.submit(
                    provider.search_original_albums,
                    title=title,
                    artist=artist,
                    limit=limit,
                    is_cancelled=is_cancelled,
                )
                for provider in self.providers
            ]

        matches: list[WikidataOriginalAlbumMatch] = []
        failures: list[ProviderHttpError | ProviderResponseError | ValueError] = []
        seen: set[tuple[str, str, str, str]] = set()
        for future in futures:
            try:
                results = future.result()
            except ProviderAwayError:
                # 0.9.10: a catalog that has refused everything for days is no missing source.
                continue
            except (ProviderHttpError, ProviderResponseError, ValueError) as error:
                failures.append(error)
                continue
            for match in results:
                # Same album from two independent catalogs is corroboration, not a duplicate.
                key = (
                    match.provider_key,
                    match.title.casefold(),
                    match.artist.casefold(),
                    match.album.casefold(),
                )
                if key not in seen:
                    seen.add(key)
                    matches.append(match)
        if not matches and failures:
            # An empty successful catalog cannot certify a negative result for an unavailable one.
            raise next(
                (
                    error
                    for error in failures
                    if isinstance(error, ProviderHttpError) and error.retryable
                ),
                failures[0],
            )
        return tuple(matches)
