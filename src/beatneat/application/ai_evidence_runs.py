"""The AI evidence runs: research reports and cover readings (0.8.37 part AI).

``library.ai_research_report.run`` and ``library.cover_reading.run`` are long jobs: as operation
runs they have Pause, Stop and Continue, progress as a percentage of the tracks counted first,
and an estimated time from that percentage (``automation/runs.py``). Each answer is stored as it
arrives (``db/ai_evidence_repository``), keyed by the track's identity (a report) or the
picture's SHA-256 (a reading), so Continue, or any later run, sends nothing for what is already
answered; ``refresh`` asks again.

Budgets (paid providers only): before each request the run checks that this month's and this
run's remaining budgets each still cover the per-item cap (``domain.ai_evidence
.budget_refusal``); when either cannot, nothing more is sent and the run ends with the reason.
The request itself is bounded (the searches per track, the answer's length), and the cost of
every request is recorded from the provider's own usage report. A request whose cost passed the
per-item cap is counted in ``over_item_cap``.

Never a write: a run writes only its own tables. A failed request is recorded ``failed`` with its
sentence and asked again by the next run; a refused key, a missing model or an address that is
not allowed ends the run at once (every later request would fail the same way).
"""

from __future__ import annotations

import hashlib
import io
import uuid
from collections.abc import Callable, Sequence
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.ai_evidence import (
    AiEvidenceUnavailable,
    FeatureSettings,
    TrackRow,
    configuration_problem,
    cover_settings,
    dossier_for,
    report_settings,
    select_tracks,
)
from beatneat.application.lookup_consent import saved_consent
from beatneat.application.paid_budget import COMBINED_REFUSAL, PAID_REQUEST, exceeds_ceiling
from beatneat.config import UserSettings
from beatneat.db.ai_evidence_repository import AiEvidenceStore, month_of, utc_now
from beatneat.db.engine import SessionFactory
from beatneat.db.recognition_repository import RecognitionRepository
from beatneat.domain.ai_evidence import (
    AiUsage,
    BudgetRefusal,
    Spend,
    budget_refusal,
    cost_microusd,
    dollars,
    dossier_text,
    parse_cover_reading,
    parse_report,
    refusal_sentence,
    report_from_dict,
    report_prompt,
    to_microusd,
    track_key,
)
from beatneat.domain.assistant import AssistantError, provider_label
from beatneat.providers.ai_evidence_clients import REPORT_MAX_TOKENS, EvidenceClient
from beatneat.providers.outgoing import NOT_CONNECTED, Connect, open_transport

# Errors after which every later request would fail the same way: the run ends.
FATAL_KINDS: Final = frozenset(
    {
        "no_key",
        "key_refused",
        "not_configured",
        "endpoint",
        "model",
        "rate_limited",
        "switched_off",
    }
)
MAX_ITEMS_REPORTED: Final = 500
# Failures in a row after which the run ends (a provider that stopped answering, or a local
# model still loading): the rest would fail the same way; Continue tries again.
MAX_CONSECUTIVE_FAILURES: Final = 3
# The longest side a cover is sent at, and the most bytes it may have (the request's body is
# bounded at 1 MB, base64 adds a third).
COVER_MAX_SIDE: Final = 1024
COVER_MAX_BYTES: Final = 700_000
# The response limit covers visible text. Reserve extra for reasoning and each search turn.
GROK_REASONING_TOKENS: Final = 8_192
GROK_SEARCH_CONTEXT_TOKENS: Final = 4_096

type ClientFactory = Callable[[FeatureSettings], EvidenceClient]


def saved_connect(
    session_factory: SessionFactory, settings: Any, feature: FeatureSettings
) -> Connect:
    """``feature``'s way out: open while the saved settings keep its provider, its address and
    what it may be told."""

    report = feature.feature == "research_report"

    def unchanged(now: UserSettings) -> bool:
        current = report_settings(now) if report else cover_settings(now)
        return (current.provider, current.endpoint, current.sends) == (
            feature.provider,
            feature.endpoint,
            feature.sends,
        )

    return partial(
        open_transport,
        "ai_report" if report else "ai_cover",
        saved_consent(session_factory, settings),
        only_while=unchanged,
    )


def default_client(feature: FeatureSettings, *, connect: Connect = NOT_CONNECTED) -> EvidenceClient:
    """Build a client, sharing each cloud key with the Assistant."""

    from beatneat.providers.additional_ai_clients import (
        GeminiCoverClient,
        LMStudioEvidenceClient,
        OpenAICompatibleEvidenceClient,
        ResponsesEvidenceClient,
    )
    from beatneat.providers.ai_evidence_clients import (
        ClaudeEvidenceClient,
        OllamaEvidenceClient,
    )

    if feature.provider == "openai_compatible":
        from beatneat.application import assistant_setup

        key = (
            None
            if feature.custom_free
            else assistant_setup.key_store_factory().key(feature.provider)
        )
        return OpenAICompatibleEvidenceClient(
            feature.model, feature.endpoint, api_key=key, connect=connect
        )
    if feature.paid:
        from beatneat.application import assistant_setup

        key = assistant_setup.key_store_factory().key(feature.provider)
        if not key:
            raise AssistantError(
                "no_key",
                f"No API key is stored for {provider_label(feature.provider)}. "
                "Choose that provider and use Store key… in Settings > AI providers > Assistant.",
            )
        if feature.provider == "claude":
            return ClaudeEvidenceClient(api_key=key, model=feature.model, connect=connect)
        if feature.provider == "gemini":
            return GeminiCoverClient(feature.model, key, connect=connect)
        return ResponsesEvidenceClient(feature.provider, feature.model, key, connect=connect)
    if feature.provider == "ollama":
        return OllamaEvidenceClient(model=feature.model, endpoint=feature.endpoint, connect=connect)
    if feature.provider == "lm_studio":
        return LMStudioEvidenceClient(feature.model, feature.endpoint, connect=connect)
    raise AssistantError("not_configured", "Choose the provider in Settings first.")


@dataclass(slots=True)
class _Tally:
    """What one run did, for its result."""

    selected: int = 0
    asked: int = 0
    cached: int = 0
    answered: int = 0
    unreadable: int = 0
    refused: int = 0
    failed: int = 0
    skipped: int = 0
    over_item_cap: int = 0
    consecutive_failures: int = 0
    spent: int = 0
    usage: AiUsage = field(default_factory=AiUsage)
    items: list[dict[str, Any]] = field(default_factory=list)

    def item(self, path: str, outcome: str, **detail: Any) -> None:
        if len(self.items) < MAX_ITEMS_REPORTED:
            self.items.append({"path": path, "outcome": outcome, **detail})


def _after_failure(tally: _Tally, error: AssistantError) -> tuple[str, str] | None:
    """Whether a failed request ends the run: a refused key, a missing model or a refused
    address at once; any failure after :data:`MAX_CONSECUTIVE_FAILURES` in a row."""

    tally.consecutive_failures += 1
    if error.kind in FATAL_KINDS:
        return f"provider_{error.kind}", error.message
    if tally.consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
        return (
            "provider_unavailable",
            f"{MAX_CONSECUTIVE_FAILURES} requests in a row failed; the last: {error.message} "
            "A local model may still be loading. Continue tries again.",
        )
    return None


def _budget_view(feature: FeatureSettings, month_spent: int) -> dict[str, Any]:
    return {
        "run_usd": feature.budget.run / 1_000_000,
        "month_usd": feature.budget.month / 1_000_000,
        "item_usd": feature.budget.item / 1_000_000,
        "month_spent_usd": round(month_spent / 1_000_000, 6),
        "month_left_usd": round(max(0, feature.budget.month - month_spent) / 1_000_000, 6),
    }


class _Run:
    """What both runs share: settings, store, client, budget and progress."""

    feature_settings: FeatureSettings

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        settings: Any,
        *,
        client_factory: ClientFactory | None = None,
        now: Callable[[], datetime] = utc_now,
        run_id: str | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._client_factory = client_factory or (
            lambda feature: default_client(
                feature, connect=saved_connect(session_factory, settings, feature)
            )
        )
        self._client: EvidenceClient | None = None
        self._now = now
        self.run_id = run_id or uuid.uuid4().hex
        self.store = AiEvidenceStore(session_factory)

    def _require(self) -> None:
        problem = configuration_problem(self.feature_settings)
        if problem is not None:
            raise AiEvidenceUnavailable(problem)

    def client(self) -> EvidenceClient:
        if self._client is None:
            self._client = self._client_factory(self.feature_settings)
        return self._client

    def spent(self) -> Spend:
        month_total, run_total = self.store.spent(
            self.feature_settings.feature, month=month_of(self._now()), run_id=self.run_id
        )
        return Spend(run=run_total, month=month_total)

    def combined_refusal(self, estimate: int = 0) -> bool:
        feature = self.feature_settings
        if not feature.paid:
            return False
        with self._session_factory() as session:
            return exceeds_ceiling(
                session,
                month_of(self._now()),
                max(estimate, feature.budget.item),
                run_ceiling=getattr(self._settings, "ai_evidence_monthly_ceiling_usd", None),
            )

    def refusal(self) -> BudgetRefusal | None:
        return budget_refusal(
            self.feature_settings.budget, self.spent(), paid=self.feature_settings.paid
        )

    def cost(self, model: str, usage: AiUsage) -> int:
        return cost_microusd(
            self.feature_settings.provider, model, usage, price=self.feature_settings.custom_price
        )

    def result(
        self,
        tally: _Tally,
        *,
        stopped: bool,
        stop_reason: str | None,
        message: str | None,
    ) -> dict[str, Any]:
        feature = self.feature_settings
        month_total, _run_total = self.store.spent(feature.feature, month=month_of(self._now()))
        return {
            "feature": feature.feature,
            "provider": feature.provider,
            "model": feature.model,
            "run_id": self.run_id,
            "selected": tally.selected,
            "asked": tally.asked,
            "cached": tally.cached,
            "answered": tally.answered,
            "unreadable": tally.unreadable,
            "refused": tally.refused,
            "failed": tally.failed,
            "skipped": tally.skipped,
            "over_item_cap": tally.over_item_cap,
            "cost_usd": round(tally.spent / 1_000_000, 6),
            "cost_text": dollars(tally.spent),
            "tokens": {
                "input": tally.usage.all_input_tokens,
                "output": tally.usage.output_tokens,
                "web_searches": tally.usage.web_searches,
            },
            "budget": _budget_view(feature, month_total),
            "cancelled": stopped,
            "stop_reason": stop_reason,
            "message": message,
            "items": tally.items,
            "items_truncated": tally.asked + tally.cached + tally.skipped > len(tally.items),
        }


class ResearchReportRun(_Run):
    """``library.ai_research_report.run``: a report for each hard track (or named track)."""

    def __init__(self, session_factory: sessionmaker[Session], settings: Any, **options: Any):
        super().__init__(session_factory, settings, **options)
        self.feature_settings = report_settings(settings)

    def _grok_estimate(self, system: str, user: str) -> int:
        feature = self.feature_settings
        return self.cost(
            feature.model,
            AiUsage(
                input_tokens=len(system.encode("utf-8"))
                + len(user.encode("utf-8"))
                + feature.searches_per_track * GROK_SEARCH_CONTEXT_TOKENS
                + 256,  # roles, tool declarations and message framing
                output_tokens=REPORT_MAX_TOKENS + GROK_REASONING_TOKENS,
                web_searches=feature.searches_per_track,
            ),
        )

    def _grok_budget(self, *, estimate: int = 0, item_cost: int = 0) -> tuple[str, str] | None:
        budget = self.feature_settings.budget
        spent = self.spent()
        if spent.month >= budget.month or estimate > budget.month - spent.month:
            return (
                "budget_month",
                "Grok has reached the monthly budget or cannot cover another request.",
            )
        if spent.run >= budget.run or estimate > budget.run - spent.run:
            return (
                "budget_run",
                "Grok has reached this run's budget or cannot cover another request.",
            )
        if estimate > budget.item or item_cost >= budget.item:
            return (
                "budget_item",
                "Grok has reached this track's budget or cannot cover its request.",
            )
        return None

    def run(
        self,
        *,
        paths: Sequence[str] | None = None,
        limit: int | None = None,
        refresh: bool = False,
        count_only: bool = False,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        self._require()
        feature = self.feature_settings
        rows = select_tracks(self._session_factory, self._settings, paths=paths, limit=limit)
        tally = _Tally(selected=len(rows))
        if count_only:
            result = self.result(tally, stopped=False, stop_reason=None, message=None)
            result["count_only"] = True
            result["estimated_cost_ceiling_usd"] = (
                round(len(rows) * feature.budget.item / 1_000_000, 2) if feature.paid else 0.0
            )
            return result
        stopped = False
        stop_reason: str | None = None
        message: str | None = None
        total = len(rows)
        for index, row in enumerate(rows):
            if is_cancelled is not None and is_cancelled():
                stopped = True
                break
            if progress is not None:
                progress(index, total, row.path)
            with PAID_REQUEST if feature.paid else nullcontext():
                if is_cancelled is not None and is_cancelled():
                    stopped = True
                    break
                outcome = self._one(row, refresh=refresh, tally=tally, is_cancelled=is_cancelled)
            if outcome is None:
                continue
            kind, sentence = outcome
            if kind == "cancelled":
                stopped = True
                break
            stop_reason, message = kind, sentence
            break
        if progress is not None and not stopped and stop_reason is None:
            progress(total, total, "")
        return self.result(tally, stopped=stopped, stop_reason=stop_reason, message=message)

    def _one(
        self,
        row: TrackRow,
        *,
        refresh: bool,
        tally: _Tally,
        is_cancelled: Callable[[], bool] | None,
    ) -> tuple[str, str] | None:
        """Ask about one track; a (stop reason, sentence) pair ends the run."""

        feature = self.feature_settings
        dossier = dossier_for(self._session_factory, row, feature.sends)
        key = track_key(dossier, feature.sends)
        cached = self.store.report(key, feature.provider, feature.model, feature.prompt_version)
        if cached is not None and cached.status != "failed" and not refresh:
            tally.cached += 1
            tally.item(row.path, "cached", status=cached.status)
            return None
        sent = dossier_text(dossier, feature.sends)
        grok = feature.provider == "xai"
        estimate = 0
        if grok:
            system, user = report_prompt(sent, web=True)
            estimate = self._grok_estimate(system, user)
            if outcome := self._grok_budget(estimate=estimate):
                return outcome
        else:
            refusal = self.refusal()
            if refusal is not None:
                return f"budget_{refusal}", refusal_sentence(
                    refusal, "research_report", feature.budget
                )
        if self.combined_refusal(estimate):
            return "budget_combined", COMBINED_REFUSAL
        tally.asked += 1
        try:
            client = self.client()
            if not grok:
                system, user = report_prompt(sent, web=client.web_search)
            answer = client.research(
                system, user, max_searches=feature.searches_per_track, is_cancelled=is_cancelled
            )
        except AssistantError as error:
            if error.kind == "cancelled":
                tally.asked -= 1
                return "cancelled", error.message
            tally.failed += 1
            tally.item(row.path, "failed", error=error.message)
            self.store.save_report(
                track_key=key,
                provider=feature.provider,
                model=feature.model,
                prompt_version=feature.prompt_version,
                inventory_record_id=row.inventory_record_id,
                status="failed",
                dossier=sent,
                document={},
                error=error.message,
                usage=AiUsage(),
                cost_microusd=0,
                run_id=self.run_id,
                feature_spend=False,
                now=self._now(),
            )
            if grok and error.kind not in FATAL_KINDS:
                return (
                    "budget_unknown",
                    f"{error.message} Grok did not report a charge. The run stopped.",
                )
            return _after_failure(tally, error)
        tally.consecutive_failures = 0
        # A source counts only when the provider's own search returned it: a model without web
        # access (Ollama) cites nothing, so its candidates are shown in Review, never counted.
        report = parse_report(answer.text, searched=answer.searched_urls, require_searched=True)
        status = (
            "refused"
            if answer.stop == "refusal"
            else "answered"
            if report.readable
            else "unreadable"
        )
        cost = answer.billed_cost_microusd
        if cost is None:
            cost = self.cost(answer.model or feature.model, answer.usage)
        document = report.as_dict()
        document["searches"] = list(answer.searches)
        document["stop"] = answer.stop
        self.store.save_report(
            track_key=key,
            provider=feature.provider,
            model=feature.model,
            prompt_version=feature.prompt_version,
            inventory_record_id=row.inventory_record_id,
            status=status,
            dossier=sent,
            document=document,
            error=None,
            usage=answer.usage,
            cost_microusd=cost,
            run_id=self.run_id,
            now=self._now(),
        )
        tally.spent += cost
        tally.usage = tally.usage.plus(answer.usage)
        if feature.paid and cost > feature.budget.item:
            tally.over_item_cap += 1
        if status == "answered":
            tally.answered += 1
        elif status == "refused":
            tally.refused += 1
        else:
            tally.unreadable += 1
        lead = report.candidates[0] if report.candidates else None
        tally.item(
            row.path,
            status,
            cost_usd=round(cost / 1_000_000, 6),
            candidates=len(report.candidates),
            lead=None
            if lead is None
            else {
                "artist": lead.artist,
                "title": lead.title,
                "album": lead.album,
                "date": lead.date,
                "confidence": lead.confidence,
                "cited": lead.cited,
            },
        )
        if grok:
            if answer.billed_cost_microusd is None:
                return (
                    "budget_unknown",
                    "Grok did not report a charge. The run stopped after this request.",
                )
            return self._grok_budget(item_cost=cost)
        return None


# ---- cover readings ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PreparedPicture:
    """A cover as it is sent: JPEG at most :data:`COVER_MAX_SIDE` pixels on its longer side."""

    data: bytes
    media_type: str
    width: int
    height: int


def prepare_picture(data: bytes) -> PreparedPicture | None:
    """The picture scaled down (never up) and re-encoded as JPEG, or None when it does not
    decode. The original's SHA-256 names the reading; only these bytes are sent."""

    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(bytes(data))) as image:
            image.load()
            width, height = image.size
            converted = image.convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return None
    side = COVER_MAX_SIDE
    quality = 88
    while True:
        copy = converted.copy()
        copy.thumbnail((side, side))
        buffer = io.BytesIO()
        copy.save(buffer, format="JPEG", quality=quality)
        payload = buffer.getvalue()
        if len(payload) <= COVER_MAX_BYTES or side <= 256:
            return PreparedPicture(payload, "image/jpeg", width, height)
        side = int(side * 0.75)
        quality = max(60, quality - 8)


type PictureReader = Callable[[str], tuple[bytes, str] | None]


def read_embedded_cover(path: str) -> tuple[bytes, str] | None:
    """The file's embedded front cover (else its first picture), read only: (bytes, type)."""

    from beatneat.application.cover_fact_reader import read_front_picture

    picture = read_front_picture(Path(path))
    if picture is None:
        return None
    return bytes(picture.data), str(getattr(picture, "mime_type", "") or "")


class CoverReadingRun(_Run):
    """``library.cover_reading.run``: what each hard track's (or named track's) cover says."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        settings: Any,
        *,
        picture_reader: PictureReader | None = None,
        **options: Any,
    ) -> None:
        super().__init__(session_factory, settings, **options)
        self.feature_settings = cover_settings(settings)
        self._read_picture = picture_reader or read_embedded_cover

    def _known_digests(self, rows: Sequence[TrackRow]) -> dict[int, str]:
        """The pictures' SHA-256 the cover facts already hold for the rows' current files."""

        found: dict[int, str] = {}
        ids = [row.inventory_record_id for row in rows]
        identity = {row.inventory_record_id: (row.size_bytes, row.modified_time_ns) for row in rows}
        with self._session_factory() as session:
            for start in range(0, len(ids), 500):
                chunk = ids[start : start + 500]
                if not chunk:
                    continue
                marks = ", ".join(str(int(value)) for value in chunk)
                for record_id, sha, size, modified in session.execute(
                    text(
                        # Integer ids only.
                        "SELECT inventory_record_id, sha256, size_bytes, modified_time_ns FROM "
                        f"cover_facts WHERE inventory_record_id IN ({marks}) "  # nosec B608
                        "AND stale_at IS NULL "
                        "AND sha256 IS NOT NULL"
                    )
                ):
                    if identity.get(int(record_id)) == (int(size), int(modified)):
                        found[int(record_id)] = str(sha)
        return found

    def run(
        self,
        *,
        paths: Sequence[str] | None = None,
        limit: int | None = None,
        refresh: bool = False,
        count_only: bool = False,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        self._require()
        feature = self.feature_settings
        rows = select_tracks(self._session_factory, self._settings, paths=paths, limit=limit)
        tally = _Tally(selected=len(rows))
        if count_only:
            result = self.result(tally, stopped=False, stop_reason=None, message=None)
            result["count_only"] = True
            result["estimated_cost_ceiling_usd"] = (
                round(len(rows) * feature.budget.item / 1_000_000, 2) if feature.paid else 0.0
            )
            return result
        known = self._known_digests(rows)
        seen: set[str] = set()
        stopped = False
        stop_reason: str | None = None
        message: str | None = None
        total = len(rows)
        for index, row in enumerate(rows):
            if is_cancelled is not None and is_cancelled():
                stopped = True
                break
            if progress is not None:
                progress(index, total, row.path)
            with PAID_REQUEST if feature.paid else nullcontext():
                if is_cancelled is not None and is_cancelled():
                    stopped = True
                    break
                outcome = self._one(
                    row,
                    known=known.get(row.inventory_record_id),
                    seen=seen,
                    refresh=refresh,
                    tally=tally,
                    is_cancelled=is_cancelled,
                )
            if outcome is None:
                continue
            kind, sentence = outcome
            if kind == "cancelled":
                stopped = True
                break
            stop_reason, message = kind, sentence
            break
        if progress is not None and not stopped and stop_reason is None:
            progress(total, total, "")
        return self.result(tally, stopped=stopped, stop_reason=stop_reason, message=message)

    def _cached(self, sha: str, refresh: bool) -> bool:
        feature = self.feature_settings
        stored = self.store.reading(sha, feature.provider, feature.model, feature.prompt_version)
        return stored is not None and stored.status != "failed" and not refresh

    def _one(
        self,
        row: TrackRow,
        *,
        known: str | None,
        seen: set[str],
        refresh: bool,
        tally: _Tally,
        is_cancelled: Callable[[], bool] | None,
    ) -> tuple[str, str] | None:
        feature = self.feature_settings
        if known is not None and (known in seen or self._cached(known, refresh)):
            # The cover facts name the picture, and it is answered: the file is not even read.
            tally.cached += 1
            tally.item(row.path, "cached", image_sha256=known)
            seen.add(known)
            return None
        try:
            picture = self._read_picture(row.path)
        except (OSError, ValueError) as error:
            tally.skipped += 1
            tally.item(row.path, "file_unreadable", error=type(error).__name__)
            return None
        except Exception as error:  # a tag the reader refuses (mutagen's errors)
            tally.skipped += 1
            tally.item(row.path, "tag_unreadable", error=type(error).__name__)
            return None
        if picture is None:
            tally.skipped += 1
            tally.item(row.path, "no_picture")
            return None
        data, _mime = picture
        sha = hashlib.sha256(data).hexdigest()
        if sha in seen or self._cached(sha, refresh):
            tally.cached += 1
            tally.item(row.path, "cached", image_sha256=sha)
            seen.add(sha)
            return None
        seen.add(sha)
        prepared = prepare_picture(data)
        if prepared is None:
            tally.skipped += 1
            tally.item(row.path, "picture_unreadable", image_sha256=sha)
            return None
        refusal = self.refusal()
        if refusal is not None:
            return f"budget_{refusal}", refusal_sentence(refusal, "cover_reading", feature.budget)
        if self.combined_refusal():
            return "budget_combined", COMBINED_REFUSAL
        tally.asked += 1
        try:
            answer = self.client().read_cover(
                prepared.data, prepared.media_type, is_cancelled=is_cancelled
            )
        except AssistantError as error:
            if error.kind == "cancelled":
                tally.asked -= 1
                return "cancelled", error.message
            tally.failed += 1
            tally.item(row.path, "failed", image_sha256=sha, error=error.message)
            return _after_failure(tally, error)
        tally.consecutive_failures = 0
        reading = parse_cover_reading(answer.text)
        status = (
            "refused"
            if answer.stop == "refusal"
            else "answered"
            if reading.readable
            else "unreadable"
        )
        cost = self.cost(answer.model or feature.model, answer.usage)
        self.store.save_reading(
            image_sha256=sha,
            provider=feature.provider,
            model=feature.model,
            prompt_version=feature.prompt_version,
            width=prepared.width,
            height=prepared.height,
            status=status,
            document=reading.as_dict(),
            error=None,
            usage=answer.usage,
            cost_microusd=cost,
            run_id=self.run_id,
            now=self._now(),
        )
        tally.spent += cost
        tally.usage = tally.usage.plus(answer.usage)
        if feature.paid and cost > feature.budget.item:
            tally.over_item_cap += 1
        if status == "answered":
            tally.answered += 1
        elif status == "refused":
            tally.refused += 1
        else:
            tally.unreadable += 1
        tally.item(
            row.path,
            status,
            image_sha256=sha,
            cost_usd=round(cost / 1_000_000, 6),
            album_title=reading.album_title,
            artist=reading.artist,
            generic_sleeve=reading.is_generic_sleeve,
        )
        return None


# ---- reads for the operations -----------------------------------------------------------------


def spend_summary(
    session_factory: sessionmaker[Session],
    settings: Any,
    *,
    now: Callable[[], datetime] = utc_now,
) -> dict[str, Any]:
    """``library.ai_evidence.spend``: this month's requests, tokens and cost per feature, against
    each feature's caps. ``now`` is the clock the runs take, so a summary can read the month a
    run with the same clock recorded its spend in."""

    store = AiEvidenceStore(session_factory)
    month = month_of(now())
    summary = store.month_summary(month)
    features: dict[str, Any] = {}
    for feature in (report_settings(settings), cover_settings(settings)):
        used = summary.get(feature.feature, {})
        cost = int(used.get("cost_microusd", 0))
        features[feature.feature] = {
            "provider": feature.provider,
            "model": feature.model,
            "requests": int(used.get("requests", 0)),
            "input_tokens": int(used.get("input_tokens", 0)),
            "output_tokens": int(used.get("output_tokens", 0)),
            "web_searches": int(used.get("web_searches", 0)),
            "cost_usd": round(cost / 1_000_000, 6),
            "cost_text": dollars(cost),
            "budget": _budget_view(feature, cost),
        }
    with session_factory() as session:
        recognition = RecognitionRepository(session)
        held = recognition.held_spending_microunits()
        reserved = recognition.month_held_microunits(month)
    cumulative = getattr(settings, "commercial_recognition_spending_limit_microunits", 0)
    ceiling = getattr(settings, "ai_evidence_monthly_ceiling_usd", None)
    spent = reserved + sum(summary.get(key, {}).get("cost_microusd", 0) for key in features)
    return {
        "month": month,
        "features": features,
        "audd": {
            "held_usd": held / 1_000_000,
            "month_held_usd": reserved / 1_000_000,
            "limit_usd": cumulative / 1_000_000,
            "left_usd": max(0, cumulative - held) / 1_000_000,
            "reset": "never",
        },
        "combined": {
            "month_usd": ceiling,
            "month_spent_usd": spent / 1_000_000,
            "month_left_usd": None
            if ceiling is None
            else max(0, to_microusd(ceiling) - spent) / 1_000_000,
            "reset": "monthly_utc",
        },
    }


def reports_listing(
    session_factory: sessionmaker[Session], settings: Any, paths: Sequence[str]
) -> dict[str, Any]:
    """``library.ai_research_report.list``: each named track's stored reports, newest first,
    with the exact text that was sent."""

    from beatneat.application.ai_evidence import track_keys_of

    store = AiEvidenceStore(session_factory)
    rows = select_tracks(session_factory, settings, paths=paths)
    tracks: list[dict[str, Any]] = []
    for row in rows:
        reports = store.reports_for(
            inventory_record_ids=(row.inventory_record_id,),
            track_keys=track_keys_of(row),
        )
        tracks.append(
            {
                "path": row.path,
                "reports": [
                    {
                        "provider": report.provider,
                        "model": report.model,
                        "prompt_version": report.prompt_version,
                        "status": report.status,
                        "created_at": report.created_at,
                        "cost_usd": round(report.cost_microusd / 1_000_000, 6),
                        "web_searches": report.web_searches,
                        "sent": report.dossier,
                        "report": dict(report.document),
                        "citation_exclusions": [
                            {"url": url, "reason": f"not used ({reason})"}
                            for candidate in report_from_dict(report.document).candidates
                            for url, reason in candidate.excluded_sources
                        ],
                        "error": report.error,
                    }
                    for report in reports
                ],
            }
        )
    found = {track["path"] for track in tracks}
    return {
        "tracks": tracks,
        "not_in_library": [path for path in paths if path not in found and not _known(path, found)],
    }


def _known(path: str, found: set[str]) -> bool:
    import os

    key = os.path.normcase(os.path.abspath(path))
    return any(os.path.normcase(os.path.abspath(item)) == key for item in found)


def readings_listing(
    session_factory: sessionmaker[Session],
    settings: Any,
    paths: Sequence[str],
    *,
    picture_reader: PictureReader | None = None,
) -> dict[str, Any]:
    """``library.cover_reading.list``: each named track's embedded cover's stored readings."""

    store = AiEvidenceStore(session_factory)
    reader = picture_reader or read_embedded_cover
    rows = select_tracks(session_factory, settings, paths=paths)
    tracks: list[dict[str, Any]] = []
    for row in rows:
        try:
            picture = reader(row.path)
        except Exception as error:  # an unreadable file or tag: nothing to look up
            tracks.append({"path": row.path, "error": type(error).__name__, "readings": []})
            continue
        if picture is None:
            tracks.append({"path": row.path, "image_sha256": None, "readings": []})
            continue
        sha = hashlib.sha256(picture[0]).hexdigest()
        tracks.append(
            {
                "path": row.path,
                "image_sha256": sha,
                "readings": [
                    {
                        "provider": reading.provider,
                        "model": reading.model,
                        "prompt_version": reading.prompt_version,
                        "status": reading.status,
                        "created_at": reading.created_at,
                        "cost_usd": round(reading.cost_microusd / 1_000_000, 6),
                        "reading": dict(reading.document),
                        "error": reading.error,
                    }
                    for reading in store.readings_for((sha,))
                ],
            }
        )
    found = {track["path"] for track in tracks}
    return {
        "tracks": tracks,
        "not_in_library": [path for path in paths if path not in found and not _known(path, found)],
    }


__all__ = [
    "COVER_MAX_SIDE",
    "CoverReadingRun",
    "PreparedPicture",
    "ResearchReportRun",
    "default_client",
    "prepare_picture",
    "read_embedded_cover",
    "readings_listing",
    "reports_listing",
    "spend_summary",
]
