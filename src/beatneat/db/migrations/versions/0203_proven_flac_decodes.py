"""Clear the saved damage of FLAC files whose checksum of all samples is right.

Before 0.9.10 the Full decode check judged such a file by the decoder's errors alone, so bytes
after the audio (an old ID3 tag, for example) could mark an intact file as damaged and hold it.
The saved measurement holds the proof: the checksum matches and the decoded length is full. Only
those verdicts and findings change, by the rule of 0.9.10 (the errors stay as a note, digital
silence is worth a look). No file is read again and no measurement changes.

Downgrade changes nothing: an earlier version judges a file again when it decodes it again.
"""

import json
from typing import Any

import sqlalchemy as sa
from alembic import op

from beatneat.db.migrations.atomic import atomic_step

revision = "0203_proven_flac_decodes"
down_revision = "0202_file_comparison_decisions"
branch_labels = None
depends_on = None
# Only scalar columns of existing rows change. No references are added or rebuilt.
FOREIGN_KEY_CHECK_AFTER = False

_SEVERITY = {"decoder_errors": "note", "zero_runs": "attention"}


def _judged_again(findings: list[Any]) -> tuple[str, list[Any]] | None:
    """The verdict and the findings of a proven file (None: they hold something unknown)."""

    if not all(isinstance(item, dict) for item in findings):
        return None
    new = [{**item, **_new_severity(item)} for item in findings]
    severities = {item.get("severity") for item in new}
    if "damage" in severities:
        return None
    return ("attention" if "attention" in severities else "verified"), new


def _new_severity(item: dict[str, Any]) -> dict[str, str]:
    severity = _SEVERITY.get(str(item.get("code")))
    return {} if severity is None else {"severity": severity}


@atomic_step
def upgrade() -> None:
    connection = op.get_bind()
    # The table's own checks keep both documents valid JSON, the findings a list.
    rows = connection.execute(
        sa.text("""
            SELECT normalized_path, status, findings_document FROM decode_verifications
            WHERE status IN ('attention', 'damaged')
                AND json_extract(measurement_document, '$.status') = 'decoded'
                AND json_extract(measurement_document, '$.error') IS NULL
                AND json_extract(measurement_document, '$.md5') = 'match'
                AND json_extract(measurement_document, '$.decoded_seconds') > 0
                AND round(
                    coalesce(json_extract(measurement_document, '$.header_seconds'), 0)
                    - json_extract(measurement_document, '$.decoded_seconds'), 2) <= 1.0
        """)
    ).all()
    changed = []
    for path, status, document in rows:
        findings = json.loads(document)
        judged = _judged_again(findings)
        if judged is not None and judged != (status, findings):
            changed.append(
                {
                    "path": path,
                    "status": judged[0],
                    "findings": json.dumps(judged[1], ensure_ascii=False),
                }
            )
    if changed:
        connection.execute(
            sa.text("""
                UPDATE decode_verifications SET status = :status, findings_document = :findings
                WHERE normalized_path = :path
            """),
            changed,
        )


@atomic_step
def downgrade() -> None:
    # A verdict is judged from the measurement, which did not change. Nothing to undo.
    pass
