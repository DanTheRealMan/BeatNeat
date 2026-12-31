"""The one way out (0.9.10): every connection BeatNeat makes to a service is opened here.

``open_transport(service, consent)`` names the service, and :data:`SERVICES` names the switch in
Settings that it needs. Right before each request and each retry the transport

* asks ``consent`` for the settings as they are saved now (``application/lookup_consent``), so a
  switch turned off holds at once, also in a job that is running, and
* looks through a music lookup for a file's path or an e-mail address
  (``domain/outgoing_text``), the last net behind the places that hand the facts out.

Either way :class:`NotSentError` is raised and nothing leaves. A service without a switch says
why (:attr:`Service.because`). A new service is one more entry, and
``tests/unit/providers/test_v0910_outgoing_transports.py`` finds a connection made anywhere else.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import parse_qsl, urlsplit

from beatneat.domain.outgoing_text import is_private
from beatneat.providers.http import HttpRequest, HttpResponse, ProviderHttpError, UrllibTransport

if TYPE_CHECKING:
    from beatneat.config import UserSettings

# The settings as they are saved now.
type Consent = Callable[[], UserSettings]
type Switch = Callable[[UserSettings], bool]
# Opens a client's transport with the options it needs (``UrllibTransport``'s).
type Connect = Callable[..., GatedTransport]

LOOKUPS_OFF: Final = "Online provider lookups are disabled in Settings."
PRIVATE_TEXT: Final = "The request held a file's path or an e-mail address, so it was not sent."


class NotSentError(ProviderHttpError):
    """The request was held back on this computer: a switch is off, or it held a path."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message, status=None, retryable=retryable, failure_kind="not_sent")


@dataclass(frozen=True, slots=True)
class Service:
    """One service, and what must be on in Settings before anything is sent to it."""

    label: str
    # The service's own switch, besides (``lookup``) Allow online identification requests.
    own: Switch | None = None
    lookup: bool = True
    # Its queries are Lucene's: phrases in quotes, with "\\" before a quote or a backslash.
    phrases: bool = False
    # Why no saved switch is asked here.
    because: str = ""

    def __post_init__(self) -> None:
        if not self.lookup and self.own is None and not self.because:
            raise ValueError(f"{self.label} names neither its switch nor why it has none.")

    @property
    def switched(self) -> bool:
        return self.lookup or self.own is not None

    def off(self, settings: UserSettings) -> str | None:
        """Why nothing may be sent under ``settings`` (None: it may)."""

        if self.lookup and not settings.online_lookup_enabled:
            return LOOKUPS_OFF
        if self.own is not None and not self.own(settings):
            return f"{self.label} is off in Settings."
        return None


SERVICES: Final[Mapping[str, Service]] = {
    # ---- music lookups ----
    "musicbrainz": Service("MusicBrainz", lambda s: s.musicbrainz_enabled, phrases=True),
    "acoustid": Service("AcoustID", lambda s: s.acoustid_enabled),
    "acoustid_contribution": Service(
        "Contributing to AcoustID",
        lambda s: s.acoustid_enabled and s.acoustid_contributions_enabled,
    ),
    "itunes": Service("Apple"),
    "deezer": Service("Ask Deezer", lambda s: s.deezer_enabled),
    "discogs": Service("Discogs"),
    "discogs_search": Service("Discogs search", lambda s: s.discogs_search_enabled),
    "discogs_styles": Service(
        "Discogs styles", lambda s: s.discogs_search_enabled and s.genre_discogs_styles
    ),
    "coverartarchive": Service("Cover Art Archive"),
    "wikidata": Service("Wikidata"),
    "wikidata_releases": Service(
        "Checking releases with Wikidata", lambda s: s.wikidata_release_corroboration_enabled
    ),
    "wikimedia": Service("Wikimedia Commons"),
    "fanarttv": Service("Fanart.tv", lambda s: s.fanarttv_enabled),
    "theaudiodb": Service("TheAudioDB", lambda s: s.theaudiodb_enabled),
    "lastfm": Service("Last.fm", lambda s: s.lastfm_enabled),
    "lastfm_tags": Service("Last.fm genres", lambda s: s.genre_lastfm_tags),
    "brave": Service("Brave Search", lambda s: s.brave_image_search_enabled),
    "lrclib": Service("LRCLIB"),
    "internet_archive": Service(
        "Live Music Archive", lambda s: s.research_live_music_archive == "on"
    ),
    "audd": Service("AudD", lambda s: s.commercial_recognition == "on"),
    # ---- AI: apart from the lookups, each with its own switch ----
    "assistant": Service("The Assistant", lambda s: s.assistant_enabled, lookup=False),
    "ai_report": Service(
        "The AI research report", lambda s: s.ai_research_report_provider != "off", lookup=False
    ),
    "ai_cover": Service(
        "AI cover reading", lambda s: s.ai_cover_reading_provider != "off", lookup=False
    ),
    # ---- no saved switch ----
    "key_test": Service(
        "Test", lookup=False, because="A person presses Test; network_block asks the switches."
    ),
    "media_server": Service(
        "Your media server",
        lookup=False,
        because="The person's own server; each caller asks its Enabled switch first.",
    ),
    "local_ai": Service(
        "Ollama and LM Studio", lookup=False, because="Programs on this computer, never beyond."
    ),
    "mirror_health": Service(
        "Your MusicBrainz copy", lookup=False, because="The person's own copy, asked if it runs."
    ),
    "plugin": Service(
        "A plugin", lookup=False, because="The plugin broker asks its grants before each request."
    ),
    "updates": Service(
        "Updates", lookup=False, because="The update settings, on their own; no library value."
    ),
}


class GatedTransport:
    """``UrllibTransport`` behind the switch of the service it goes to."""

    __slots__ = ("_consent", "_inner", "_service", "_while", "name")

    def __init__(
        self, name: str, consent: Consent | None, only_while: Switch | None, inner: UrllibTransport
    ) -> None:
        self.name = name
        self._service = SERVICES[name]
        self._consent = consent
        self._while = only_while
        self._inner = inner

    def check(self) -> None:
        """Raise :class:`NotSentError` unless the saved settings allow a request now."""

        if not self._service.switched:
            return
        if self._consent is None:
            raise NotSentError(f"{self._service.label} was not asked: no settings to go by.")
        settings = self._consent()
        if reason := self._service.off(settings):
            raise NotSentError(reason)
        if self._while is not None and not self._while(settings):
            raise NotSentError(f"{self._service.label} was changed in Settings.")

    def send(self, request: HttpRequest) -> HttpResponse:
        self.check()
        if self._service.lookup and any(
            map(is_private, _sent_texts(request, self._service.phrases))
        ):
            raise NotSentError(PRIVATE_TEXT)
        return self._inner.send(request)


def open_transport(
    service: str,
    consent: Consent | None,
    *,
    only_while: Switch | None = None,
    **options: Any,
) -> GatedTransport:
    """The transport to ``service`` (a name in :data:`SERVICES`).

    ``consent`` reads the saved settings; without it a service that has a switch gets nothing.
    ``only_while`` is one more condition on them, such as the provider a report was started with.
    ``options`` are ``UrllibTransport``'s.
    """

    if service not in SERVICES:
        raise ValueError(f"No service is named {service}: add it to SERVICES with its switch.")
    inner = UrllibTransport(**options)
    transport = GatedTransport(service, consent, only_while, inner)
    inner.before_redirect = transport.check
    return transport


def _not_connected(**options: Any) -> GatedTransport:
    return open_transport("assistant", None, **options)


# An AI client that was given no way out: it can be built, and it sends nothing.
NOT_CONNECTED: Final[Connect] = _not_connected

_PHRASE: Final = re.compile(r'"((?:[^"\\]|\\.)*)"')
_ESCAPED: Final = re.compile(r"\\(.)")
# A picture or a fingerprint in a request is no text.
_ENCODED: Final = re.compile(r"[A-Za-z0-9+/=_-]{400,}")


def _sent_texts(request: HttpRequest, phrases: bool) -> Iterator[str]:
    """The texts a lookup sends, as the service reads them. The address's own path is ours."""

    for value in _values(request):
        if _ENCODED.fullmatch(value):
            continue
        found = _PHRASE.findall(value) if phrases else []
        if found:
            yield from (_ESCAPED.sub(r"\1", phrase) for phrase in found)
        else:
            yield value


def _values(request: HttpRequest) -> Iterator[str]:
    yield from (value for _name, value in parse_qsl(urlsplit(request.url).query))
    body = request.body
    if not body or b"\0" in body:
        return
    kind = next(
        (value for name, value in request.headers.items() if name.casefold() == "content-type"), ""
    ).casefold()
    text = body.decode("utf-8", "replace")
    if "json" in kind:
        try:
            yield from _strings(json.loads(text))
        except ValueError:
            yield text
    elif "form-urlencoded" in kind:
        yield from (value for _name, value in parse_qsl(text))


def _strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


__all__ = [
    "LOOKUPS_OFF",
    "NOT_CONNECTED",
    "PRIVATE_TEXT",
    "SERVICES",
    "Connect",
    "Consent",
    "GatedTransport",
    "NotSentError",
    "Service",
    "Switch",
    "open_transport",
]
