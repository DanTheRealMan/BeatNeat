"""Whether an artwork search searched every source (0.7.96, part C: A6).

Example: ``artwork.discover`` answered with zero
candidates while MusicBrainz was in the shared circuit-breaker cooldown ("MusicBrainz album
search unavailable" for most keys while research ran beside it); only ``source_outcomes`` showed
it, and a reviewer could not tell "nothing exists" from "not searched". Likewise the
representative-cover search's MusicBrainz and Wikidata sources answered HTTP 503 the same way.

``completeness`` reads a search's source outcomes (``{"source", "state", "summary"}``) and the
shared circuit breakers' snapshots and names every source the search could not search, with
why: ``cooldown`` (its provider's shared breaker is open now, with the seconds left), ``failed``
(the provider failed or did not answer) or ``deadline`` (the search's time budget ended before
the later sources). A source that answered (``succeeded`` or ``no_match``) was searched, and so
was a provider whose previews alone failed validation. Pure: no I/O.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Final

COMPLETE: Final = "complete"
INCOMPLETE: Final = "incomplete"
# The outcome the artwork search records when its time budget ends (artwork_service).
DEADLINE_SOURCE: Final = "Artwork search time budget"
# A source name's first words -> its provider's shared circuit breaker (case-folded).
_SOURCE_BREAKERS: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("cover art archive", ("cover art archive",)),
    ("musicbrainz", ("musicbrainz", "musicbrainz mirror")),
    ("apple itunes", ("apple itunes",)),
    ("itunes", ("apple itunes",)),
    ("deezer", ("deezer",)),
    ("discogs", ("discogs",)),
    ("fanart.tv", ("fanart.tv",)),
    ("theaudiodb", ("theaudiodb",)),
    ("last.fm", ("last.fm",)),
    ("brave", ("brave search",)),
    ("wikidata", ("wikidata",)),
    ("wikimedia", ("wikimedia commons", "wikidata")),
)


def _breakers_of(source: str) -> tuple[str, ...]:
    folded = " ".join(source.split()).casefold()
    for prefix, breakers in _SOURCE_BREAKERS:
        if folded.startswith(prefix):
            return breakers
    return ()


def _cooldowns(breakers: Iterable[Mapping[str, Any]]) -> dict[str, float]:
    found: dict[str, float] = {}
    for snapshot in breakers:
        name = " ".join(str(snapshot.get("provider") or "").split()).casefold()
        remaining = snapshot.get("cooldown_remaining_seconds")
        if (
            name
            and isinstance(remaining, int | float)
            and not isinstance(remaining, bool)
            and remaining > 0
        ):
            found[name] = max(found.get(name, 0.0), float(remaining))
    return found


def not_searched(
    outcomes: Sequence[Mapping[str, Any]], breakers: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """The sources a search could not search, each with its reason (see the module)."""

    cooldowns = _cooldowns(breakers)
    found: list[dict[str, Any]] = []
    for outcome in outcomes:
        source = str(outcome.get("source") or "")
        state = outcome.get("state")
        if not source or state not in {"failed"}:
            continue
        if source.casefold().endswith(" preview validation"):
            continue  # the provider answered; only its previews failed
        entry: dict[str, Any] = {"source": source, "summary": str(outcome.get("summary") or "")}
        if source == DEADLINE_SOURCE:
            entry["reason"] = "deadline"
        else:
            remaining = max(
                (cooldowns.get(name, 0.0) for name in _breakers_of(source)), default=0.0
            )
            if remaining > 0:
                entry["reason"] = "cooldown"
                entry["cooldown_remaining_seconds"] = round(remaining, 3)
            else:
                entry["reason"] = "failed"
        found.append(entry)
    return found


def completeness(
    outcomes: Sequence[Mapping[str, Any]], breakers: Iterable[Mapping[str, Any]]
) -> dict[str, Any]:
    """``{"status": complete | incomplete, "sources_not_searched": [...]}`` of one search."""

    missing = not_searched(outcomes, breakers)
    return {"status": INCOMPLETE if missing else COMPLETE, "sources_not_searched": missing}


def cooldown_wait_seconds(entries: Sequence[Mapping[str, Any]] | None) -> float:
    """How long until every cooling-down source of a search may be asked again (0: none)."""

    return max(
        (
            float(entry.get("cooldown_remaining_seconds") or 0.0)
            for entry in entries or ()
            if entry.get("reason") == "cooldown"
        ),
        default=0.0,
    )


def of_outcomes(outcomes: Iterable[Any], breakers: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """``completeness`` of source outcome objects (``source``, ``state``, ``summary``)."""

    return completeness(
        [
            {
                "source": getattr(outcome, "source", ""),
                "state": getattr(outcome, "state", ""),
                "summary": getattr(outcome, "summary", ""),
            }
            for outcome in outcomes
        ],
        breakers,
    )
