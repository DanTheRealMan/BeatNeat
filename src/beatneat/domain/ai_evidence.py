"""AI evidence: the research report for hard tracks and cover image reading (0.8.37 part AI).

Optional features include a web research report for hard tracks, with Claude or a local model
through Ollama, and cover image understanding with a local or cloud model.
Both are off by default and both are **evidence only**: an answer feeds Review's
Why area and the confidence model, never a write.

This module holds what every layer shares and nothing that does I/O:

* the settings' closed choices and their labels;
* the price list and the cost of one request in micro-dollars (``cost_microusd``), and the
  budget rule (``budget_refusal``): a paid request starts only while the run's and the month's
  remaining budgets each still cover the per-item cap;
* the **dossier**: the exact text the research report sends (``dossier_text``), built only from
  tag values, the length, research's own proposals and evidence summaries, and, only when the
  user chose it, the file name and its two parent folder names (never a drive, a share or a full
  path); and the track key the answers are cached by (``track_key``);
* the prompts, and the parsers that turn a model's answer into validated candidates
  (``parse_report``) or a cover reading (``parse_cover_reading``). A cited source survives only
  when it is an ``https://`` address the provider's own search returned in the same answer
  (``verified_sources``); a local model has no web access, so its candidates are *uncited*.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Literal
from urllib.parse import unquote, urlsplit

from beatneat.domain.ai_models import DEFAULT_MODELS
from beatneat.domain.outgoing_text import song_fact

type ResearchReportProvider = Literal[
    "off", "claude", "ollama", "openai", "xai", "lm_studio", "openai_compatible", "gemini"
]
type CoverReadingProvider = Literal[
    "off", "ollama", "claude", "openai", "xai", "gemini", "lm_studio", "openai_compatible"
]
type ReportSends = Literal["tags", "tags_and_names"]
type AiFeature = Literal["research_report", "cover_reading"]

FEATURES: Final[tuple[AiFeature, ...]] = ("research_report", "cover_reading")
FEATURE_LABELS: Final[dict[str, str]] = {
    "research_report": "AI research report",
    "cover_reading": "Cover image reading",
}
REPORT_PROVIDER_LABELS: Final[dict[str, str]] = {
    "off": "Off",
    "claude": "Claude (Anthropic, with web search)",
    "ollama": "Ollama (a model on this computer, no web access)",
    "openai": "OpenAI (with web search)",
    "xai": "Grok (xAI, with web search)",
    "gemini": "Gemini (Google Search, Review session)",
    "lm_studio": "LM Studio (on this computer, no web access)",
    "openai_compatible": "Custom OpenAI-compatible endpoint",
}
COVER_PROVIDER_LABELS: Final[dict[str, str]] = {
    "off": "Off",
    "ollama": "Ollama (a vision model on this computer)",
    "claude": "Claude (Anthropic)",
    "openai": "OpenAI",
    "xai": "Grok (xAI)",
    "gemini": "Gemini (Google)",
    "openai_compatible": "Custom OpenAI-compatible endpoint",
    "lm_studio": "LM Studio (a vision model on this computer)",
}
# The answers' shapes: a change of prompt or parser raises the version, so cached answers of the
# older shape are asked again (they stay stored, as history).
REPORT_PROMPT_VERSION: Final = "ai-research-report-v1"
COVER_PROMPT_VERSION: Final = "ai-cover-reading-v1"

# ---- prices ------------------------------------------------------------------------------------

MICRO: Final = 1_000_000
# Anthropic's web search: $10 per 1,000 searches (a failed search is not billed).
WEB_SEARCH_MICROUSD: Final = 10_000


@dataclass(frozen=True, slots=True)
class ModelPrice:
    """US dollars per million tokens."""

    input: float
    output: float
    cache_read: float
    # Above this input token count the provider uses its long-context rates.
    long_threshold: int | None = None
    long_input: float | None = None
    long_output: float | None = None
    long_cache_read: float | None = None


CLAUDE_PRICES: Final[dict[str, ModelPrice]] = {
    "claude-opus-5-5": ModelPrice(input=4.0, output=20.0, cache_read=0.20),
    "claude-sonnet-5-5": ModelPrice(input=2.0, output=10.0, cache_read=0.10),
    "claude-haiku-5-5": ModelPrice(
        input=0.10,
        output=0.50,
        cache_read=0.01,
        long_threshold=100_000,
        long_input=0.50,
        long_output=2.50,
        long_cache_read=0.05,
    ),
}
# Standard USD rates checked November 22, 2026. Search fees are micro-dollars per call.
# https://platform.claude.com/docs/en/about-claude/pricing
# https://developers.openai.com/api/docs/models/gpt-5.4-mini
# https://developers.openai.com/api/docs/pricing
# https://docs.x.ai/developers/models/grok-4.7
# https://docs.x.ai/developers/pricing
# https://aistudio.google.com/docs/pricing#gemini-3.5-flash-lite
MODEL_PRICES: Final = {
    "claude": CLAUDE_PRICES,
    "openai": {
        DEFAULT_MODELS["openai"]: ModelPrice(0.75, 4.5, 0.075),
        "gpt-5.4-mini-2026-03-17": ModelPrice(0.75, 4.5, 0.075),
    },
    "xai": {
        DEFAULT_MODELS["xai"]: ModelPrice(
            2.0,
            6.0,
            0.50,
            long_threshold=199_999,
            long_input=4.0,
            long_output=12.0,
            long_cache_read=1.0,
        ),
    },
    "gemini": {DEFAULT_MODELS["gemini"]: ModelPrice(0.30, 2.50, 0.03)},
}
SEARCH_PRICES: Final = {
    "claude": WEB_SEARCH_MICROUSD,
    "openai": 10_000,
    "xai": 5_000,
    "gemini": 14_000,
}
CLAUDE_MODELS: Final[tuple[tuple[str, str], ...]] = (
    ("claude-opus-5-5", "Claude Opus 5.5"),
    ("claude-sonnet-5-5", "Claude Sonnet 5.5"),
    ("claude-haiku-5-5", "Claude Haiku 5.5"),
)
DEFAULT_CLAUDE_MODEL: Final = "claude-sonnet-5-5"


@dataclass(frozen=True, slots=True)
class AiUsage:
    """What one request used, as the provider reported it."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0
    web_searches: int = 0
    # False when the provider reported no usage (the cost is then unknown, never zero).
    reported: bool = True

    def plus(self, other: AiUsage) -> AiUsage:
        return AiUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cache_creation_input_tokens=self.cache_creation_input_tokens
            + other.cache_creation_input_tokens,
            cache_read_input_tokens=self.cache_read_input_tokens + other.cache_read_input_tokens,
            web_searches=self.web_searches + other.web_searches,
            reported=self.reported and other.reported,
        )

    @property
    def all_input_tokens(self) -> int:
        return self.input_tokens + self.cache_creation_input_tokens + self.cache_read_input_tokens


def cost_microusd(
    provider: str, model: str, usage: AiUsage, *, price: ModelPrice | None = None
) -> int:
    """What one request cost in millionths of a US dollar (a local model costs nothing).

    A returned snapshot or fallback can have a different name from the configured model. The
    caller validates the configured price before sending anything."""

    if price is None:
        prices = MODEL_PRICES.get(provider)
        if prices is None:
            return 0
        price = prices.get(model) or max(prices.values(), key=lambda value: value.output)
    long = (
        price.long_threshold is not None
        and usage.all_input_tokens > price.long_threshold
        and price.long_input is not None
        and price.long_output is not None
    )
    input_price = price.long_input if long and price.long_input is not None else price.input
    output_price = price.long_output if long and price.long_output is not None else price.output
    cached_price = (
        price.long_cache_read if long and price.long_cache_read is not None else price.cache_read
    )
    dollars_per_million = (
        usage.input_tokens * input_price
        + usage.cache_creation_input_tokens * input_price * 1.25
        + usage.cache_read_input_tokens * cached_price
        + usage.output_tokens * output_price
    )
    # Tokens x (dollars per million tokens) is micro-dollars; round up so spend is never lost.
    tokens_part = -(-round(dollars_per_million * 1000) // 1000)
    return tokens_part + usage.web_searches * SEARCH_PRICES.get(provider, 0)


def dollars(microusd: int) -> str:
    """Micro-dollars as US dollars for a sentence ("$0.0123", "$1.20")."""

    value = microusd / MICRO
    if 0 < value < 0.0001:
        return "under $0.0001"
    if 0 < value < 0.01:
        return f"${value:.4f}"
    return f"${value:,.2f}"


def to_microusd(value: float) -> int:
    return max(0, round(float(value) * MICRO))


# ---- budgets -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Budget:
    """The caps of one feature, in micro-dollars."""

    run: int
    month: int
    item: int


@dataclass(frozen=True, slots=True)
class Spend:
    """What was spent so far in this run and in this calendar month (UTC)."""

    run: int = 0
    month: int = 0


type BudgetRefusal = Literal["month", "run"]


def budget_refusal(budget: Budget, spend: Spend, *, paid: bool) -> BudgetRefusal | None:
    """Why the next paid request may not start (None: it may).

    A request starts only while the month's and the run's remaining budgets each still cover the
    per-item cap, so a run never knowingly passes either cap; a local model is never refused."""

    if not paid:
        return None
    if budget.month - spend.month < budget.item:
        return "month"
    if budget.run - spend.run < budget.item:
        return "run"
    return None


def refusal_sentence(refusal: BudgetRefusal, feature: AiFeature, budget: Budget) -> str:
    name = FEATURE_LABELS[feature]
    if refusal == "month":
        return (
            f"{name}: this month's budget ({dollars(budget.month)}) cannot cover another item "
            f"at its cap of {dollars(budget.item)}. Nothing more was sent; raise the monthly "
            "budget in Settings or wait for next month."
        )
    return (
        f"{name}: this run's budget ({dollars(budget.run)}) cannot cover another item at its "
        f"cap of {dollars(budget.item)}. Nothing more was sent; Continue starts a new budget."
    )


# ---- text helpers ------------------------------------------------------------------------------

_SPACE: Final = re.compile(r"\s+")
# A drive, a share or a folder separator: text that names a path never leaves the computer.
PATH_LIKE: Final = re.compile(r"[A-Za-z]:[\\/]|\\\\|[\\/][^\s\\/]+[\\/]")
MAX_FIELD: Final = 300
MAX_SUMMARY: Final = 1_200
MAX_SOURCES: Final = 6
EXCLUDED_CITATION_HOSTS: Final = {
    "deezer.com": "Deezer",
    "dzr.page.link": "Deezer",
}
MAX_CANDIDATES: Final = 5
MAX_LINES: Final = 12


def clean_text(value: object, limit: int = MAX_FIELD) -> str:
    """One line of plain text: control characters removed, spaces collapsed, bounded."""

    if value is None:
        return ""
    text = "".join(
        character if unicodedata.category(character)[0] != "C" else " " for character in str(value)
    )
    text = _SPACE.sub(" ", text).strip()
    return text[:limit].rstrip()


def fold(value: object) -> str:
    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "", text.casefold().replace("&", " and "))


# ---- the research report's dossier -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DossierProposal:
    """One of research's proposals, as the dossier states it."""

    artist: str
    title: str
    album: str = ""
    date: str = ""
    confidence: float | None = None


@dataclass(frozen=True, slots=True)
class DossierTrack:
    """What the research report may say about one track (no path ever)."""

    artist: str = ""
    title: str = ""
    album: str = ""
    album_artist: str = ""
    year: str = ""
    duration_seconds: float | None = None
    track_number: int | None = None
    # Only sent with ``ai_research_report_sends`` = ``tags_and_names``.
    file_name: str = ""
    folders: tuple[str, ...] = ()
    # Of ``folders``, a home folder's own names ("Users", "Dana"): never sent (0.9.10).
    withheld: tuple[str, ...] = ()
    proposals: tuple[DossierProposal, ...] = ()
    evidence: tuple[str, ...] = ()


def _duration_text(seconds: float | None) -> str:
    if seconds is None or seconds <= 0:
        return ""
    whole = round(seconds)
    return f"{whole // 60}:{whole % 60:02d} ({whole} s)"


def _shared(value: object, limit: int = MAX_FIELD) -> str:
    """One fact as the report may send it (0.9.10: never a path or an e-mail address)."""

    return song_fact(clean_text(value, limit)) or ""


def dossier_text(track: DossierTrack, sends: ReportSends) -> str:
    """The exact text that leaves the computer for one track (besides the fixed instructions)."""

    lines = ["Track to identify:"]
    for label, value in (
        ("Artist tag", track.artist),
        ("Title tag", track.title),
        ("Album tag", track.album),
        ("Album artist tag", track.album_artist),
        ("Year tag", track.year),
    ):
        text = _shared(value)
        lines.append(f"- {label}: {text or '(empty)'}")
    duration = _duration_text(track.duration_seconds)
    lines.append(f"- Length: {duration or '(unknown)'}")
    if track.track_number:
        lines.append(f"- Track number tag: {int(track.track_number)}")
    if sends == "tags_and_names":
        name = _shared(track.file_name)
        if name:
            lines.append(f"- File name: {name}")
        for depth, folder in enumerate(track.folders[:2]):
            text = _shared(folder)
            if text and folder not in track.withheld:
                lines.append(f"- {'Folder' if depth == 0 else 'Parent folder'}: {text}")
    if track.proposals:
        lines.append("Research so far proposed (not confirmed):")
        for proposal in track.proposals[:3]:
            artist, title = _shared(proposal.artist), _shared(proposal.title)
            if not (artist or title):
                continue
            parts = [f'"{artist} - {title}"']
            if album := _shared(proposal.album):
                parts.append(f'on "{album}"')
            if proposal.date:
                parts.append(f"({clean_text(proposal.date, 10)})")
            if proposal.confidence is not None:
                parts.append(f"score {round(float(proposal.confidence) * 100)} %")
            lines.append("- " + " ".join(parts))
    else:
        lines.append("Research so far found no candidate.")
    evidence = [
        clean_text(item, 240)
        for item in track.evidence[:8]
        if _shared(item, 240) and not PATH_LIKE.search(str(item))
    ]
    if evidence:
        lines.append("Evidence so far:")
        lines.extend(f"- {item}" for item in evidence)
    return "\n".join(lines)


def track_key(track: DossierTrack, sends: ReportSends) -> str:
    """The identity a report is cached by: the tag values, the length (to the second) and, when
    sent, the file and folder names. Copies of one track share one answer; a changed tag asks
    again."""

    parts = [
        fold(track.artist),
        fold(track.title),
        fold(track.album),
        fold(track.album_artist),
        fold(track.year)[:4],
        "" if track.duration_seconds is None else str(round(track.duration_seconds)),
    ]
    if sends == "tags_and_names":
        parts.append(fold(track.file_name))
        parts.extend(fold(folder) for folder in track.folders[:2])
    digest = hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()
    return f"{sends}:{digest}"


REPORT_INSTRUCTIONS: Final = (
    "You are a music-catalogue researcher. A person's music library has one audio file that "
    "automated research could not identify with confidence. From the facts below, find the "
    "recording and the release it first appeared on. Prefer the original release (the first "
    "album, single or soundtrack that carried this recording) over later compilations. Never "
    "invent a release, a date or a web address; say when you are unsure.\n\n"
    "Answer with one JSON object and nothing else, of this shape:\n"
    '{"summary": "<two or three plain sentences: what you found and how sure you are>", '
    '"candidates": [{"artist": "...", "title": "...", "album": "...", "album_artist": "...", '
    '"date": "YYYY or YYYY-MM-DD", "release_kind": "album|single|ep|soundtrack|compilation|'
    'live|other", "note": "<one sentence: the version, the edition or why it fits>", '
    '"confidence": 0.0-1.0, "sources": ["https://..."]}], "not_found": false}\n'
    "List at most five candidates, the most likely first. Leave a field empty when unknown. "
    'Set "not_found" to true and leave "candidates" empty when nothing fits.'
)
REPORT_WEB_INSTRUCTIONS: Final = (
    "Use web search. Every candidate's sources must be addresses your searches returned; a "
    "candidate without a source will not be trusted."
)
REPORT_LOCAL_INSTRUCTIONS: Final = (
    "You have no web access: answer from what you know, give no sources (an empty list), and "
    "keep the confidence low unless you are certain."
)


# The JSON Schema of a report (Ollama's ``format``; Claude's answer is read from its text, since
# its web search citations come with the text).
REPORT_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "candidates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "artist": {"type": "string"},
                    "title": {"type": "string"},
                    "album": {"type": "string"},
                    "album_artist": {"type": "string"},
                    "date": {"type": "string"},
                    "release_kind": {"type": "string"},
                    "note": {"type": "string"},
                    "confidence": {"type": "number"},
                    "sources": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["artist", "title", "album", "date", "confidence", "sources"],
            },
        },
        "not_found": {"type": "boolean"},
    },
    "required": ["summary", "candidates", "not_found"],
}


def report_prompt(dossier: str, *, web: bool) -> tuple[str, str]:
    """The system text and the user text of one research report request."""

    system = (
        f"{REPORT_INSTRUCTIONS}\n{REPORT_WEB_INSTRUCTIONS if web else REPORT_LOCAL_INSTRUCTIONS}"
    )
    return system, dossier


# ---- parsing a research report -----------------------------------------------------------------

RELEASE_KINDS: Final = frozenset(
    {"album", "single", "ep", "soundtrack", "compilation", "live", "other"}
)
_FENCE: Final = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def json_object(text: str) -> dict[str, Any] | None:
    """The first JSON object in a model's text (a code fence and words around it are ignored)."""

    stripped = _FENCE.sub("", text.strip())
    try:
        value = json.loads(stripped)
    except ValueError:
        value = None
    if isinstance(value, dict):
        return value
    decoder = json.JSONDecoder()
    for index, character in enumerate(text):
        if character != "{":
            continue
        try:
            value, _end = decoder.raw_decode(text, index)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return None


def https_url(value: object) -> str | None:
    """An ``https://`` address without credentials, at most 500 characters, or None."""

    text = clean_text(value, 500)
    if not text:
        return None
    try:
        parsed = urlsplit(text)
    except ValueError:
        return None
    if parsed.scheme.casefold() != "https" or not parsed.hostname:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    return text


def url_key(url: str) -> str:
    """How two addresses of one page compare (scheme, case of the host, a trailing slash)."""

    parsed = urlsplit(url)
    host = (parsed.hostname or "").casefold().removeprefix("www.")
    path = parsed.path.rstrip("/")
    return f"{host}{path}?{parsed.query}" if parsed.query else f"{host}{path}"


def citation_exclusion(url: str) -> str | None:
    """The service whose citation may be shown but cannot be used as evidence."""

    try:
        host = unquote(urlsplit(url).hostname or "").encode("idna").decode("ascii")
    except ValueError:
        return None
    normalized = host.rstrip(".").casefold()
    for domain, label in EXCLUDED_CITATION_HOSTS.items():
        if normalized == domain or normalized.endswith("." + domain):
            return label
    return None


@dataclass(frozen=True, slots=True)
class ReportCandidate:
    """One recording and release the report proposes, with its verified sources."""

    artist: str
    title: str
    album: str = ""
    album_artist: str = ""
    date: str = ""
    release_kind: str = "other"
    note: str = ""
    confidence: float = 0.0
    sources: tuple[str, ...] = ()
    # Sources the model named that its own searches did not return (dropped, counted).
    dropped_sources: int = 0

    @property
    def cited(self) -> bool:
        return bool(self.evidence_sources)

    @property
    def evidence_sources(self) -> tuple[str, ...]:
        return tuple(url for url in self.sources if citation_exclusion(url) is None)

    @property
    def excluded_sources(self) -> tuple[tuple[str, str], ...]:
        return tuple(
            (url, reason) for url in self.sources if (reason := citation_exclusion(url)) is not None
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "artist": self.artist,
            "title": self.title,
            "album": self.album,
            "album_artist": self.album_artist,
            "date": self.date,
            "release_kind": self.release_kind,
            "note": self.note,
            "confidence": self.confidence,
            "sources": list(self.sources),
            "dropped_sources": self.dropped_sources,
        }


@dataclass(frozen=True, slots=True)
class ParsedReport:
    """A report as stored: a summary, the candidates, and whether the answer could be read."""

    summary: str
    candidates: tuple[ReportCandidate, ...]
    not_found: bool = False
    readable: bool = True
    searched_sources: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "summary": self.summary,
            "candidates": [candidate.as_dict() for candidate in self.candidates],
            "not_found": self.not_found,
            "readable": self.readable,
            "searched_sources": list(self.searched_sources),
        }


def _date(value: object) -> str:
    text = clean_text(value, 32)
    match = re.match(r"^(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?", text)
    if not match:
        return ""
    return "-".join(part for part in match.groups() if part)


def _confidence(value: object) -> float:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
    if number != number:  # NaN
        return 0.0
    if number > 1.0 and number <= 100.0:
        number /= 100.0
    return round(min(1.0, max(0.0, number)), 3)


def verified_sources(
    named: Iterable[object], searched: Iterable[str], *, require_searched: bool
) -> tuple[tuple[str, ...], int]:
    """The named sources that are ``https://`` addresses (and, with ``require_searched``, that
    the provider's own searches returned), capped separately for eligible and excluded
    citations. Also return how many addresses failed verification."""

    allowed = {url_key(url) for url in searched}
    kept: list[str] = []
    counts = {False: 0, True: 0}
    dropped = 0
    for value in named:
        url = https_url(value)
        if url is None or (require_searched and url_key(url) not in allowed):
            dropped += 1
            continue
        excluded = citation_exclusion(url) is not None
        if url not in kept and counts[excluded] < MAX_SOURCES:
            kept.append(url)
            counts[excluded] += 1
    return tuple(kept), dropped


def parse_report(
    text: str, *, searched: Sequence[str] = (), require_searched: bool = True
) -> ParsedReport:
    """A model's answer as a report. Unreadable text keeps its first words as the summary and
    proposes nothing."""

    searched_kept = tuple(dict.fromkeys(url for url in map(https_url, searched) if url))[:50]
    document = json_object(text)
    if document is None:
        return ParsedReport(
            summary=clean_text(text, MAX_SUMMARY),
            candidates=(),
            readable=False,
            searched_sources=searched_kept,
        )
    candidates: list[ReportCandidate] = []
    raw = document.get("candidates")
    for item in raw if isinstance(raw, list) else ():
        if not isinstance(item, Mapping):
            continue
        artist = clean_text(item.get("artist"))
        title = clean_text(item.get("title"))
        if not artist or not title:
            continue
        sources_value = item.get("sources")
        sources, dropped = verified_sources(
            sources_value if isinstance(sources_value, list) else (),
            searched_kept,
            require_searched=require_searched,
        )
        kind = clean_text(item.get("release_kind"), 32).casefold()
        candidates.append(
            ReportCandidate(
                artist=artist,
                title=title,
                album=clean_text(item.get("album")),
                album_artist=clean_text(item.get("album_artist")),
                date=_date(item.get("date")),
                release_kind=kind if kind in RELEASE_KINDS else "other",
                note=clean_text(item.get("note"), 400),
                confidence=_confidence(item.get("confidence")),
                sources=sources,
                dropped_sources=dropped,
            )
        )
        if len(candidates) >= MAX_CANDIDATES:
            break
    return ParsedReport(
        summary=clean_text(document.get("summary"), MAX_SUMMARY),
        candidates=tuple(candidates),
        not_found=bool(document.get("not_found")) and not candidates,
        searched_sources=searched_kept,
    )


def report_from_dict(document: Mapping[str, Any]) -> ParsedReport:
    """A stored report document back as a :class:`ParsedReport` (unknown shapes read empty)."""

    candidates: list[ReportCandidate] = []
    raw = document.get("candidates")
    for item in raw if isinstance(raw, list) else ():
        if not isinstance(item, Mapping):
            continue
        sources = item.get("sources")
        try:
            dropped = int(item.get("dropped_sources") or 0)
        except (TypeError, ValueError, OverflowError):
            dropped = 0
        candidates.append(
            ReportCandidate(
                artist=clean_text(item.get("artist")),
                title=clean_text(item.get("title")),
                album=clean_text(item.get("album")),
                album_artist=clean_text(item.get("album_artist")),
                date=_date(item.get("date")),
                release_kind=clean_text(item.get("release_kind"), 32) or "other",
                note=clean_text(item.get("note"), 400),
                confidence=_confidence(item.get("confidence")),
                sources=tuple(
                    url
                    for url in map(https_url, sources if isinstance(sources, list) else ())
                    if url
                ),
                dropped_sources=dropped,
            )
        )
    searched = document.get("searched_sources")
    return ParsedReport(
        summary=clean_text(document.get("summary"), MAX_SUMMARY),
        candidates=tuple(candidates),
        not_found=bool(document.get("not_found")),
        readable=bool(document.get("readable", True)),
        searched_sources=tuple(
            url for url in map(https_url, searched if isinstance(searched, list) else ()) if url
        ),
    )


# ---- cover reading -----------------------------------------------------------------------------

COVER_INSTRUCTIONS: Final = (
    "You read album cover images for a music library. Report only what is printed or clearly "
    "shown on this image; never guess from the style. Answer with one JSON object and nothing "
    "else."
)
COVER_QUESTION: Final = (
    "Read this cover. Give: the album title printed on it, the artist printed on it, the other "
    "printed text lines (at most twelve), catalogue marks (catalogue numbers, label names, "
    "barcodes), disc or side labels (such as Disc 2 or Side A), whether it is a generic sleeve "
    "(a plain or template sleeve, a blank, or a photo with no release text), whether it is "
    "cover art at all (not a photo of a disc, a booklet page or a screenshot), and how sure "
    "you are (0 to 1). Leave a text empty when it is not printed."
)
# The JSON Schema of a reading (Claude's structured outputs and Ollama's ``format``).
COVER_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "album_title": {"type": "string"},
        "artist": {"type": "string"},
        "other_text": {"type": "array", "items": {"type": "string"}},
        "catalogue_marks": {"type": "array", "items": {"type": "string"}},
        "disc_labels": {"type": "array", "items": {"type": "string"}},
        "is_generic_sleeve": {"type": "boolean"},
        "is_cover_art": {"type": "boolean"},
        "confidence": {"type": "number"},
    },
    "required": [
        "album_title",
        "artist",
        "other_text",
        "catalogue_marks",
        "disc_labels",
        "is_generic_sleeve",
        "is_cover_art",
        "confidence",
    ],
    "additionalProperties": False,
}


@dataclass(frozen=True, slots=True)
class CoverReading:
    """What a model read on one cover image."""

    album_title: str = ""
    artist: str = ""
    other_text: tuple[str, ...] = ()
    catalogue_marks: tuple[str, ...] = ()
    disc_labels: tuple[str, ...] = ()
    is_generic_sleeve: bool = False
    is_cover_art: bool = True
    confidence: float = 0.0
    readable: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "album_title": self.album_title,
            "artist": self.artist,
            "other_text": list(self.other_text),
            "catalogue_marks": list(self.catalogue_marks),
            "disc_labels": list(self.disc_labels),
            "is_generic_sleeve": self.is_generic_sleeve,
            "is_cover_art": self.is_cover_art,
            "confidence": self.confidence,
            "readable": self.readable,
        }


def _lines(value: object, limit: int = MAX_LINES) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    kept: list[str] = []
    for item in value:
        text = clean_text(item, 160)
        if text and text not in kept:
            kept.append(text)
        if len(kept) >= limit:
            break
    return tuple(kept)


def cover_from_dict(document: Mapping[str, Any], *, readable: bool = True) -> CoverReading:
    return CoverReading(
        album_title=clean_text(document.get("album_title")),
        artist=clean_text(document.get("artist")),
        other_text=_lines(document.get("other_text")),
        catalogue_marks=_lines(document.get("catalogue_marks"), 8),
        disc_labels=_lines(document.get("disc_labels"), 8),
        is_generic_sleeve=document.get("is_generic_sleeve") is True,
        is_cover_art=document.get("is_cover_art") is not False,
        confidence=_confidence(document.get("confidence")),
        readable=bool(document.get("readable", readable)),
    )


def parse_cover_reading(text: str) -> CoverReading:
    """A model's answer as a cover reading (unreadable text reads nothing)."""

    document = json_object(text)
    if document is None:
        return CoverReading(readable=False, is_cover_art=False)
    return cover_from_dict(document)


# ---- comparing an answer with a proposal (the evidence) -----------------------------------------

_BRACKETS: Final = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")
_LEADING_THE: Final = re.compile(r"^the\s+", re.IGNORECASE)


def title_key(value: object) -> str:
    return fold(_BRACKETS.sub("", str(value or ""))) or fold(value)


def same_title(left: object, right: object) -> bool:
    return bool(title_key(left)) and title_key(left) == title_key(right)


def same_artist(left: object, right: object) -> bool:
    a = fold(_LEADING_THE.sub("", str(left or "")))
    b = fold(_LEADING_THE.sub("", str(right or "")))
    return bool(a) and bool(b) and (a == b or a in b or b in a)


@dataclass(frozen=True, slots=True)
class Verdict:
    """Whether an answer supports a proposal: True, False, or None (it says nothing)."""

    supports: bool | None
    differing: tuple[str, ...] = field(default_factory=tuple)


def report_verdict(candidate: ReportCandidate, values: Mapping[str, Any]) -> Verdict:
    """The report's lead candidate against a proposal's title, artist and album."""

    checks: list[tuple[str, bool]] = []
    for name, compare in (("title", same_title), ("artist", same_artist), ("album", same_title)):
        mine = getattr(candidate, name)
        theirs = values.get(name)
        if mine and theirs:
            checks.append((name, compare(mine, theirs)))
    if not checks:
        return Verdict(None)
    differing = tuple(name for name, ok in checks if not ok)
    return Verdict(not differing, differing)


def cover_verdict(reading: CoverReading, values: Mapping[str, Any]) -> Verdict:
    """A cover reading against a proposal's album and album artist (or artist)."""

    if not reading.readable or reading.is_generic_sleeve or not reading.is_cover_art:
        return Verdict(None)
    checks: list[tuple[str, bool]] = []
    if reading.album_title and values.get("album"):
        checks.append(("album", same_title(reading.album_title, values.get("album"))))
    artist = values.get("album_artist") or values.get("artist")
    if reading.artist and artist and fold(artist) != fold("Various Artists"):
        checks.append(("artist", same_artist(reading.artist, artist)))
    if not checks:
        return Verdict(None)
    differing = tuple(name for name, ok in checks if not ok)
    return Verdict(not differing, differing)


__all__ = [
    "CLAUDE_MODELS",
    "CLAUDE_PRICES",
    "COVER_PROMPT_VERSION",
    "COVER_PROVIDER_LABELS",
    "COVER_SCHEMA",
    "DEFAULT_CLAUDE_MODEL",
    "FEATURES",
    "FEATURE_LABELS",
    "REPORT_PROMPT_VERSION",
    "REPORT_PROVIDER_LABELS",
    "AiUsage",
    "Budget",
    "CoverReading",
    "DossierProposal",
    "DossierTrack",
    "ParsedReport",
    "ReportCandidate",
    "Spend",
    "Verdict",
    "budget_refusal",
    "cost_microusd",
    "cover_from_dict",
    "cover_verdict",
    "dollars",
    "dossier_text",
    "parse_cover_reading",
    "parse_report",
    "report_from_dict",
    "report_prompt",
    "report_verdict",
    "to_microusd",
    "track_key",
    "verified_sources",
]
