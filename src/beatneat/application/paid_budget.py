"""Additional admission check for reports, cover readings and prepaid recognition.

Only the database writer sends requests. Serialize each paid AI check through its spend
commit. AudD already reserves durably, so only that reservation needs the same lock.
No gate here grants consent or replaces any of the per-service checks.
"""

from threading import Lock
from typing import Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from beatneat.db.recognition_repository import RecognitionRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.ai_evidence import to_microusd

PAID_REQUEST: Final = Lock()
COMBINED_REFUSAL: Final = "The combined monthly limit cannot cover this request."


def exceeds_ceiling(
    session: Session, month: str, amount: int, *, run_ceiling: float | None = None
) -> bool:
    """Use the tighter of the run snapshot and today's saved ceiling, in microdollars."""
    saved = UserSettingsRepository(session).read().ai_evidence_monthly_ceiling_usd
    limits = [to_microusd(v) for v in (saved, run_ceiling) if v is not None]
    if not limits:
        return False
    ceiling = min(limits)
    if ceiling == 0 or amount > ceiling:
        return True
    evidence = session.execute(
        text(
            "SELECT coalesce(sum(cost_microusd), 0) FROM ai_evidence_spend "
            "WHERE feature IN ('research_report', 'cover_reading') AND month = :month"
        ),
        {"month": month},
    ).scalar_one()
    held = RecognitionRepository(session).month_held_microunits(month)
    return int(evidence) + held + amount > ceiling
