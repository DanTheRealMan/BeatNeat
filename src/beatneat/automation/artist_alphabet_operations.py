"""Count, then look up, the artists whose name in your alphabet is not saved yet (0.9.8).

``library.artist_names.alphabet_lookup.run`` without a ``confirmation_id`` reads the Library
only (no file, no provider): every artist or album-artist name outside your alphabets
(``artist_names_alphabet_scripts``) that research ties to one MusicBrainz artist, how many of
those artists are already looked up, and which have no name in your languages. It saves the
names it found (local data) and gives a ``confirmation_id`` when some artists still need a
lookup. Repeated with that ID (once, within one hour), it asks MusicBrainz for each such artist's
aliases (``/ws/2/artist/<id>?inc=aliases``), one request per artist, and saves the answers and
the names in the alias graph. An answer past its cache days stays in effect and is refreshed by
the same lookup (also for the artists behind names already converted). Both steps save the
evidence of the library's names (``db/artist_alphabet``) approvals check pairs against. Nothing
is written to any file: Library > Artist names then shows each artist's name in your alphabet,
and its confirmed Apply writes them.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, Field

from beatneat.application import provider_runtime
from beatneat.application.artist_alphabet import (
    AlphabetChoice,
    evidence_keys,
    invalidate_alphabet_names,
    library_names_to_look_up,
    name_evidence,
    names_from,
)
from beatneat.application.artist_names import (
    read_alias_graph,
    read_library_spellings,
    read_research_evidence,
)
from beatneat.application.lookup_consent import SettingsUnreadableError
from beatneat.config import UserSettings
from beatneat.db import artist_alphabet as saved
from beatneat.db.engine import SessionFactory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.domain.artist_names import artist_spelling_key
from beatneat.providers.http import ProviderHttpError, ProviderResponseError

OPERATION: Final = "library.artist_names.alphabet_lookup.run"
_SCOPE: Final = "library"
OFF: Final = "Turn on Write artist names in your alphabet in Settings, then count again."
OFFLINE: Final = "Turn on online lookups and MusicBrainz in Settings, then count again."


class AlphabetLookupRequest(BaseModel):
    """A count (no arguments), or its confirmation."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    confirmation_id: str | None = Field(default=None, strict=True, pattern=r"^[a-f0-9]{64}$")


def _policy(settings: UserSettings, choice: AlphabetChoice) -> tuple[object, ...]:
    return (
        settings.online_lookup_enabled,
        settings.musicbrainz_enabled,
        settings.musicbrainz_mirror_url,
        settings.musicbrainz_mirror_fallback,
        settings.musicbrainz_mirror_requests_per_second,
        settings.musicbrainz_requests_per_second,
        provider_runtime.musicbrainz_fixed_id_cache_days(settings),
        choice.digest(),
    )


def _refusal(settings: UserSettings) -> str:
    if not settings.artist_names_alphabet:
        return OFF
    if not settings.online_lookup_enabled or not settings.musicbrainz_enabled:
        return OFFLINE
    return ""


def _consent(settings: UserSettings, missing: int) -> str:
    if not missing:
        return "Every artist written in another alphabet is looked up."
    if reason := _refusal(settings):
        return reason
    text = (
        "This looks up one artist at MusicBrainz now."
        if missing == 1
        else f"This looks up {missing:,} artists at MusicBrainz now."
    )
    if settings.musicbrainz_mirror_url:
        text += " The configured MusicBrainz mirror is tried first."
    return text + " Only artist IDs are sent."


def lookup(
    sessions: SessionFactory,
    read_settings: Callable[[], UserSettings],
    arguments: Mapping[str, Any],
    *,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    """The count, or the confirmed lookups of the artists it counted."""

    request = AlphabetLookupRequest.model_validate(arguments)
    stopped = is_cancelled or (lambda: False)
    confirmed = (
        saved.consume(sessions, _SCOPE, request.confirmation_id)
        if request.confirmation_id is not None
        else None
    )
    settings = read_settings()
    if not settings.artist_names_alphabet:
        raise ValueError(OFF)
    choice = AlphabetChoice.of(settings)
    policy = _policy(settings, choice)
    library = read_library_spellings(
        sessions, intake_folders=settings.intake_folders, is_cancelled=stopped
    )
    if stopped():
        return _cancelled()
    spellings = [*library.counts["artist"], *library.counts["album_artist"]]
    outside = [value for value in spellings if not choice.readable(value)]
    research = read_research_evidence(sessions, library.rows)
    graph = read_alias_graph(sessions, names=outside)
    names = library_names_to_look_up(outside, research.by_value, graph.unique_artist, choice)
    with sessions.begin() as session:
        entries = saved.read_alias_entries(session)
        expired = saved.expired_alias_ids(session)
        converted = saved.read_converted(session)
        evidence = name_evidence(
            library,
            research,
            converted=converted,
            keys=evidence_keys(outside, choice, entries),
        )
        saved.store_library_names(session, names, evidence=evidence)
    invalidate_alphabet_names()
    wanted = sorted(set(names.values()))
    # The artists behind names already converted that the library still uses (their original
    # names are gone from it): a missing answer is looked up again, an expired one refreshed.
    present = {artist_spelling_key(value) for value in spellings}
    behind = {name.artist_id for key, name in converted.items() if key in present}
    missing = sorted(artist_id for artist_id in {*wanted, *behind} if artist_id not in entries)
    # An answer past its cache days stays in effect; the lookup refreshes it.
    refresh = sorted(expired & (set(wanted) | behind))
    fetch = [*missing, *refresh]
    current = names_from(choice, {key: entries[key] for key in wanted if key in entries}, names)
    bound = json.dumps([OPERATION, policy, fetch], sort_keys=True, separators=(",", ":"))
    plan = hashlib.sha256(bound.encode()).hexdigest() if fetch and not _refusal(settings) else None
    result: dict[str, Any] = {
        "names_outside_your_alphabet": len(outside),
        "artists": len(wanted),
        "missing": len(missing),
        "refresh": len(refresh),
        "cached": sum(artist_id in entries for artist_id in wanted),
        "names_in_your_alphabet": len(current.pairs.pairs),
        "without_name": current.without_name()[:100],
        "languages": list(choice.languages),
        "mirror": bool(settings.musicbrainz_mirror_url),
        "online": settings.online_lookup_enabled and settings.musicbrainz_enabled,
        "message": _consent(settings, len(fetch)),
        "confirmation_id": None,
        "cancelled": False,
        "looked_up": 0,
        "failed": 0,
        "retired": 0,
    }
    if request.confirmation_id is None:
        result["confirmation_id"] = saved.issue(sessions, _SCOPE, plan)
        return result
    if refusal := _refusal(settings):
        raise ValueError(refusal)
    if confirmed != plan:
        raise ValueError("Artists or settings changed. Count the artists to look up again.")
    gateway = provider_runtime.create_musicbrainz_artist_profile_gateway(sessions, settings)
    if gateway is None:
        raise ValueError(OFFLINE)
    for index, artist_id in enumerate(fetch):
        if stopped():
            result["cancelled"] = True
            break
        if _policy(read_settings(), AlphabetChoice.of(read_settings())) != policy:
            result["stop_reason"] = "settings_changed"
            break
        try:
            artist = gateway.aliases(artist_id, is_cancelled=stopped)
        except ProviderHttpError as exc:
            if exc.failure_kind == "cancelled" or stopped():
                result["cancelled"] = True
                break
            if exc.failure_kind == "not_sent":
                unreadable = isinstance(exc, SettingsUnreadableError)
                result["stop_reason"] = "settings_unreadable" if unreadable else "settings_changed"
                break
            if exc.failure_kind == "http" and exc.status in (404, 410) and not exc.retryable:
                # A merged or removed artist says nothing about the next one.
                result["retired"] += 1
                continue
            result["failed"] += 1
            result["stop_reason"] = "provider_unavailable"
            break
        except ProviderResponseError:
            result["failed"] += 1
        else:
            if artist is not None:
                with sessions.begin() as session:
                    IdentificationWorkRepository(session).store_artist_alias_names(
                        provider="musicbrainz",
                        artist_id=artist.artist_id,
                        names=artist.names(),
                        retrieved_at=datetime.now(UTC),
                    )
                result["looked_up"] += 1
        if progress is not None:
            progress(index + 1, len(fetch), "Looking up names in your alphabet")
    with sessions.begin() as session:
        entries = saved.read_alias_entries(session)
        evidence = name_evidence(
            library,
            research,
            converted=converted,
            keys=evidence_keys(outside, choice, entries),
        )
        saved.store_library_names(session, names, evidence=evidence)
    invalidate_alphabet_names()
    _forget_artist_name_model()
    result["remaining"] = len(fetch) - result["looked_up"] - result["retired"]
    looked, left = result["looked_up"], result["remaining"]
    done = "Looked up 1 artist." if looked == 1 else f"Looked up {looked:,} artists."
    rest = "1 still needs a lookup." if left == 1 else f"{left:,} still need a lookup."
    result["message"] = f"{done} {rest}" if left else done
    return result


def _cancelled() -> dict[str, Any]:
    return {
        "cancelled": True,
        "looked_up": 0,
        "failed": 0,
        "retired": 0,
        "confirmation_id": None,
    }


def _forget_artist_name_model() -> None:
    from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache

    invalidate_artist_name_model_cache()


__all__ = ["OPERATION", "AlphabetLookupRequest", "lookup"]
