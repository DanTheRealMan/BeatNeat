"""One user-initiated report for live display, outside the durable evidence pipeline."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Final

from beatneat.application.ai_evidence import (
    AiEvidenceUnavailable,
    dossier_for,
    report_settings,
    select_tracks,
)
from beatneat.application.ai_evidence_runs import saved_connect
from beatneat.application.assistant_setup import key_store_factory
from beatneat.application.paid_budget import COMBINED_REFUSAL, PAID_REQUEST, exceeds_ceiling
from beatneat.config import UserSettings
from beatneat.db.ai_evidence_repository import AiEvidenceStore, month_of, utc_now
from beatneat.db.engine import SessionFactory
from beatneat.domain.ai_evidence import (
    MODEL_PRICES,
    AiUsage,
    Spend,
    budget_refusal,
    cost_microusd,
    dossier_text,
    refusal_sentence,
)
from beatneat.domain.assistant import AssistantError
from beatneat.domain.gemini_grounding import GroundedResult
from beatneat.providers.additional_ai_clients import GeminiGroundingClient
from beatneat.providers.ai_evidence_clients import REPORT_MAX_TOKENS

# Gemini determines the query count. Reserve for ten queries at the published marginal rate.
_SEARCH_ALLOWANCE: Final = 10


def request_grounded_result(
    session_factory: SessionFactory,
    settings: UserSettings,
    path: Path,
    *,
    is_cancelled: Callable[[], bool] | None = None,
    client: GeminiGroundingClient | None = None,
) -> GroundedResult | None:
    """Send the selected track's dossier, keeping the response only for its initiating Review."""

    feature = report_settings(settings)
    if feature.provider != "gemini":
        raise AiEvidenceUnavailable("Choose Gemini as the AI report provider in Settings first.")
    if feature.model not in MODEL_PRICES["gemini"]:
        raise AiEvidenceUnavailable("Choose a Gemini model with a documented price in Settings.")
    rows = select_tracks(session_factory, settings, paths=[str(path)])
    if not rows:
        raise AiEvidenceUnavailable("The selected track is unavailable.")
    dossier = dossier_for(session_factory, rows[0], feature.sends)
    prompt = (
        "Use Google Search to identify this exact recording and its earliest release. "
        "Explain uncertainty and cite the sources that support the answer.\n\n"
        + dossier_text(dossier, feature.sends)
    )
    estimated = cost_microusd(
        "gemini",
        feature.model,
        AiUsage(
            input_tokens=len(prompt.encode("utf-8")) + 256,
            output_tokens=REPORT_MAX_TOKENS * 2,
            web_searches=_SEARCH_ALLOWANCE,
        ),
    )
    if estimated > feature.budget.item:
        raise AiEvidenceUnavailable("The track budget cannot cover the Gemini request estimate.")
    store = AiEvidenceStore(session_factory)
    with PAID_REQUEST:
        if is_cancelled is not None and is_cancelled():
            return None
        month, _run = store.spent("research_report", month=month_of(utc_now()))
        refusal = budget_refusal(feature.budget, Spend(month=month), paid=True)
        if refusal is not None:
            raise AiEvidenceUnavailable(
                refusal_sentence(refusal, "research_report", feature.budget)
            )
        with session_factory() as session:
            if exceeds_ceiling(
                session,
                month_of(utc_now()),
                feature.budget.item,
                run_ceiling=settings.ai_evidence_monthly_ceiling_usd,
            ):
                raise AiEvidenceUnavailable(COMBINED_REFUSAL)
        if client is None:
            key = key_store_factory().key("gemini")
            if not key:
                raise AssistantError(
                    "no_key", "Store the Gemini key in Settings > AI providers > Assistant."
                )
            client = GeminiGroundingClient(
                feature.model, key, connect=saved_connect(session_factory, settings, feature)
            )
        result, usage = client.search_report(prompt, is_cancelled=is_cancelled)
        store.record_gemini_research_spend(
            feature.model, usage, cost_microusd("gemini", feature.model, usage)
        )
    return None if is_cancelled is not None and is_cancelled() else result
