"""0.9.10: a conversion that no start can settle is in the notices, without a check that can't
help it."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from beatneat.application.recovery_attention import RecoveryAttention, RecoveryAttentionReport
from beatneat.ui.activity_wiring import interrupted_summary
from beatneat.ui.recovery_notice import notice_text


@pytest.mark.parametrize("kind", ["format_conversion", "audio_leveling", "lossless_conversion"])
def test_the_notices_say_what_a_person_can_do(kind: str) -> None:
    said = "The original is in recovery. To use it, copy it to another name or folder."
    report = RecoveryAttentionReport(
        items=(
            RecoveryAttention(
                category="file",
                operation_id="a" * 32,
                transaction_kind=kind,
                event_type="RECOVERY_REQUIRED",
                stage="Recovery required",
                severity="failure",
                occurred_at=datetime(2026, 12, 25, tzinfo=UTC),
                path="C:\\Music\\Two.wav",
                detail=said,
            ),
        )
    )

    summary = interrupted_summary(report)

    assert notice_text(report).endswith(said) and "Two.wav" in notice_text(report)
    assert summary is not None and summary.detail.endswith(said)
    assert not (summary.can_check or summary.can_settle or summary.can_review)
    assert report.projection_blocked == 0
