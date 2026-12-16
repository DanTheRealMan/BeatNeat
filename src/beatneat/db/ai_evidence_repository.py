"""The AI evidence's answers and spend (0.8.37 part AI, migration 0099).

``AiEvidenceStore`` keeps the research reports by track identity, the cover readings by picture
(SHA-256) and the spend of every request sent. Each answer is written in its own short
transaction right after it arrives, so a stopped or interrupted run keeps every answer it paid
for, and a later run (Continue) finds them and sends nothing for them again.

A report or reading row is replaced only by a new answer to the same question (the same track
key or picture, provider, model and prompt version): a ``failed`` row is asked again by the next
run, an answered one only when the caller asks to refresh. The spend rows are only ever added.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.domain.ai_evidence import AiUsage

MAX_ERROR: Final = 2_000
MAX_DOSSIER: Final = 20_000
_CHUNK: Final = 500


def utc_now() -> datetime:
    return datetime.now(UTC)


def month_of(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m")


def _document(value: object) -> dict[str, Any]:
    try:
        document = json.loads(str(value))
    except (TypeError, ValueError):
        return {}
    return document if isinstance(document, dict) else {}


def _error(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(str(value).split())
    return cleaned[:MAX_ERROR] or None


@dataclass(frozen=True, slots=True)
class StoredReport:
    """One stored research report."""

    track_key: str
    provider: str
    model: str
    prompt_version: str
    inventory_record_id: int | None
    status: str
    dossier: str
    document: Mapping[str, Any]
    error: str | None
    input_tokens: int
    output_tokens: int
    web_searches: int
    cost_microusd: int
    run_id: str | None
    created_at: str


@dataclass(frozen=True, slots=True)
class StoredReading:
    """One stored cover reading."""

    image_sha256: str
    provider: str
    model: str
    prompt_version: str
    width: int | None
    height: int | None
    status: str
    document: Mapping[str, Any]
    error: str | None
    input_tokens: int
    output_tokens: int
    cost_microusd: int
    run_id: str | None
    created_at: str


_REPORT_COLUMNS: Final = (
    "track_key, provider, model, prompt_version, inventory_record_id, status, dossier, "
    "document, error, input_tokens, output_tokens, web_searches, cost_microusd, run_id, "
    "created_at"
)
_READING_COLUMNS: Final = (
    "image_sha256, provider, model, prompt_version, width, height, status, document, error, "
    "input_tokens, output_tokens, cost_microusd, run_id, created_at"
)


def _report(row: Sequence[Any]) -> StoredReport:
    return StoredReport(
        track_key=str(row[0]),
        provider=str(row[1]),
        model=str(row[2]),
        prompt_version=str(row[3]),
        inventory_record_id=None if row[4] is None else int(row[4]),
        status=str(row[5]),
        dossier=str(row[6]),
        document=_document(row[7]),
        error=None if row[8] is None else str(row[8]),
        input_tokens=int(row[9] or 0),
        output_tokens=int(row[10] or 0),
        web_searches=int(row[11] or 0),
        cost_microusd=int(row[12] or 0),
        run_id=None if row[13] is None else str(row[13]),
        created_at=str(row[14]),
    )


def _reading(row: Sequence[Any]) -> StoredReading:
    return StoredReading(
        image_sha256=str(row[0]),
        provider=str(row[1]),
        model=str(row[2]),
        prompt_version=str(row[3]),
        width=None if row[4] is None else int(row[4]),
        height=None if row[5] is None else int(row[5]),
        status=str(row[6]),
        document=_document(row[7]),
        error=None if row[8] is None else str(row[8]),
        input_tokens=int(row[9] or 0),
        output_tokens=int(row[10] or 0),
        cost_microusd=int(row[11] or 0),
        run_id=None if row[12] is None else str(row[12]),
        created_at=str(row[13]),
    )


def _chunks(values: Sequence[Any]) -> Iterable[Sequence[Any]]:
    for start in range(0, len(values), _CHUNK):
        yield values[start : start + _CHUNK]


class AiEvidenceStore:
    """Reads and writes the AI evidence tables (raw SQL; the tables have no ORM model)."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    # -- reports --------------------------------------------------------------------------------

    def report(
        self, track_key: str, provider: str, model: str, prompt_version: str
    ) -> StoredReport | None:
        with self._session_factory() as session:
            row = session.execute(
                text(
                    f"SELECT {_REPORT_COLUMNS} FROM ai_research_reports "  # nosec B608
                    "WHERE track_key = :key "
                    "AND provider = :provider AND model = :model AND prompt_version = :version"
                ),
                {"key": track_key, "provider": provider, "model": model, "version": prompt_version},
            ).first()
        return None if row is None else _report(row)

    def save_report(
        self,
        *,
        track_key: str,
        provider: str,
        model: str,
        prompt_version: str,
        inventory_record_id: int | None,
        status: str,
        dossier: str,
        document: Mapping[str, Any],
        error: str | None,
        usage: AiUsage,
        cost_microusd: int,
        run_id: str | None,
        feature_spend: bool = True,
        now: datetime | None = None,
    ) -> None:
        """Store (or replace) one answer and, when anything was sent, its spend, together."""

        moment = now or utc_now()
        values = {
            "key": track_key,
            "provider": provider,
            "model": model,
            "version": prompt_version,
            "record": inventory_record_id,
            "status": status,
            "dossier": dossier[:MAX_DOSSIER] or "(empty)",
            "document": json.dumps(document, ensure_ascii=False, sort_keys=True),
            "error": _error(error),
            "input": usage.all_input_tokens,
            "output": usage.output_tokens,
            "searches": usage.web_searches,
            "cost": cost_microusd,
            "run": run_id,
            "at": moment.isoformat(),
        }
        with self._session_factory() as session:
            session.execute(
                text(
                    "INSERT INTO ai_research_reports (track_key, provider, model, "
                    "prompt_version, inventory_record_id, status, dossier, document, error, "
                    "input_tokens, output_tokens, web_searches, cost_microusd, run_id, "
                    "created_at) VALUES (:key, :provider, :model, :version, :record, :status, "
                    ":dossier, :document, :error, :input, :output, :searches, :cost, :run, :at) "
                    "ON CONFLICT (track_key, provider, model, prompt_version) DO UPDATE SET "
                    "inventory_record_id = excluded.inventory_record_id, "
                    "status = excluded.status, dossier = excluded.dossier, "
                    "document = excluded.document, error = excluded.error, "
                    "input_tokens = excluded.input_tokens, "
                    "output_tokens = excluded.output_tokens, "
                    "web_searches = excluded.web_searches, "
                    "cost_microusd = excluded.cost_microusd, run_id = excluded.run_id, "
                    "created_at = excluded.created_at"
                ),
                values,
            )
            if feature_spend:
                self._spend(
                    session,
                    "research_report",
                    provider,
                    model,
                    run_id,
                    usage,
                    cost_microusd,
                    moment,
                )
            session.commit()

    def reports_for(
        self, *, inventory_record_ids: Sequence[int] = (), track_keys: Sequence[str] = ()
    ) -> list[StoredReport]:
        """Every stored report of these tracks (by the record that asked or by track key),
        newest first."""

        found: dict[tuple[str, str, str, str], StoredReport] = {}
        with self._session_factory() as session:
            for column, values in (
                ("inventory_record_id", list(dict.fromkeys(inventory_record_ids))),
                ("track_key", list(dict.fromkeys(track_keys))),
            ):
                for chunk in _chunks(values):
                    statement = text(
                        # Fixed columns; the column is one of the two names above.
                        f"SELECT {_REPORT_COLUMNS} FROM ai_research_reports "  # nosec B608
                        f"WHERE {column} IN :values"
                    ).bindparams(bindparam("values", expanding=True))
                    for row in session.execute(statement, {"values": list(chunk)}):
                        report = _report(row)
                        found[
                            (report.track_key, report.provider, report.model, report.prompt_version)
                        ] = report
        return sorted(found.values(), key=lambda report: report.created_at, reverse=True)

    # -- cover readings -------------------------------------------------------------------------

    def reading(
        self, image_sha256: str, provider: str, model: str, prompt_version: str
    ) -> StoredReading | None:
        with self._session_factory() as session:
            row = session.execute(
                text(
                    f"SELECT {_READING_COLUMNS} FROM ai_cover_readings "  # nosec B608
                    "WHERE image_sha256 = :sha "
                    "AND provider = :provider AND model = :model AND prompt_version = :version"
                ),
                {
                    "sha": image_sha256,
                    "provider": provider,
                    "model": model,
                    "version": prompt_version,
                },
            ).first()
        return None if row is None else _reading(row)

    def save_reading(
        self,
        *,
        image_sha256: str,
        provider: str,
        model: str,
        prompt_version: str,
        width: int | None,
        height: int | None,
        status: str,
        document: Mapping[str, Any],
        error: str | None,
        usage: AiUsage,
        cost_microusd: int,
        run_id: str | None,
        now: datetime | None = None,
    ) -> None:
        moment = now or utc_now()
        values = {
            "sha": image_sha256,
            "provider": provider,
            "model": model,
            "version": prompt_version,
            "width": width if width and width > 0 else None,
            "height": height if height and height > 0 else None,
            "status": status,
            "document": json.dumps(document, ensure_ascii=False, sort_keys=True),
            "error": _error(error),
            "input": usage.all_input_tokens,
            "output": usage.output_tokens,
            "cost": cost_microusd,
            "run": run_id,
            "at": moment.isoformat(),
        }
        with self._session_factory() as session:
            session.execute(
                text(
                    "INSERT INTO ai_cover_readings (image_sha256, provider, model, "
                    "prompt_version, width, height, status, document, error, input_tokens, "
                    "output_tokens, cost_microusd, run_id, created_at) VALUES (:sha, :provider, "
                    ":model, :version, :width, :height, :status, :document, :error, :input, "
                    ":output, :cost, :run, :at) ON CONFLICT (image_sha256, provider, model, "
                    "prompt_version) DO UPDATE SET width = excluded.width, "
                    "height = excluded.height, status = excluded.status, "
                    "document = excluded.document, error = excluded.error, "
                    "input_tokens = excluded.input_tokens, "
                    "output_tokens = excluded.output_tokens, "
                    "cost_microusd = excluded.cost_microusd, run_id = excluded.run_id, "
                    "created_at = excluded.created_at"
                ),
                values,
            )
            self._spend(
                session, "cover_reading", provider, model, run_id, usage, cost_microusd, moment
            )
            session.commit()

    def readings_for(self, image_sha256s: Sequence[str]) -> list[StoredReading]:
        """Every stored reading of these pictures, newest first."""

        found: list[StoredReading] = []
        values = list(dict.fromkeys(image_sha256s))
        with self._session_factory() as session:
            for chunk in _chunks(values):
                statement = text(
                    f"SELECT {_READING_COLUMNS} FROM ai_cover_readings "  # nosec B608
                    "WHERE image_sha256 IN :values"
                ).bindparams(bindparam("values", expanding=True))
                found.extend(
                    _reading(row) for row in session.execute(statement, {"values": list(chunk)})
                )
        return sorted(found, key=lambda reading: reading.created_at, reverse=True)

    # -- spend ----------------------------------------------------------------------------------

    def record_gemini_research_spend(self, model: str, usage: AiUsage, cost_microusd: int) -> None:
        """Record numeric usage without creating a research report."""

        with self._session_factory() as session:
            self._spend(
                session, "research_report", "gemini", model, None, usage, cost_microusd, utc_now()
            )
            session.commit()

    @staticmethod
    def _spend(
        session: Session,
        feature: str,
        provider: str,
        model: str,
        run_id: str | None,
        usage: AiUsage,
        cost_microusd: int,
        moment: datetime,
    ) -> None:
        session.execute(
            text(
                "INSERT INTO ai_evidence_spend (feature, provider, model, run_id, input_tokens, "
                "output_tokens, web_searches, cost_microusd, month, recorded_at) VALUES "
                "(:feature, :provider, :model, :run, :input, :output, :searches, :cost, :month, "
                ":at)"
            ),
            {
                "feature": feature,
                "provider": provider,
                "model": model,
                "run": run_id,
                "input": usage.all_input_tokens,
                "output": usage.output_tokens,
                "searches": usage.web_searches,
                "cost": cost_microusd,
                "month": month_of(moment),
                "at": moment.isoformat(),
            },
        )

    def spent(self, feature: str, *, month: str, run_id: str | None = None) -> tuple[int, int]:
        """(this month's spend, this run's spend) of one feature, in micro-dollars."""

        with self._session_factory() as session:
            month_total = session.execute(
                text(
                    "SELECT coalesce(sum(cost_microusd), 0) FROM ai_evidence_spend "
                    "WHERE feature = :feature AND month = :month"
                ),
                {"feature": feature, "month": month},
            ).scalar_one()
            run_total = 0
            if run_id is not None:
                run_total = session.execute(
                    text(
                        "SELECT coalesce(sum(cost_microusd), 0) FROM ai_evidence_spend "
                        "WHERE feature = :feature AND run_id = :run"
                    ),
                    {"feature": feature, "run": run_id},
                ).scalar_one()
        return int(month_total or 0), int(run_total or 0)

    def month_summary(self, month: str) -> dict[str, dict[str, int]]:
        """Per feature: requests, tokens, web searches and cost of one month."""

        summary: dict[str, dict[str, int]] = {}
        with self._session_factory() as session:
            for row in session.execute(
                text(
                    "SELECT feature, count(*), coalesce(sum(input_tokens), 0), "
                    "coalesce(sum(output_tokens), 0), coalesce(sum(web_searches), 0), "
                    "coalesce(sum(cost_microusd), 0) FROM ai_evidence_spend WHERE month = :month "
                    "GROUP BY feature"
                ),
                {"month": month},
            ):
                summary[str(row[0])] = {
                    "requests": int(row[1]),
                    "input_tokens": int(row[2]),
                    "output_tokens": int(row[3]),
                    "web_searches": int(row[4]),
                    "cost_microusd": int(row[5]),
                }
        return summary


__all__ = [
    "AiEvidenceStore",
    "StoredReading",
    "StoredReport",
    "month_of",
    "utc_now",
]
