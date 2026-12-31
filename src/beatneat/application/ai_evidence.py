"""AI evidence: settings, the tracks a run asks about, the dossier and the read side (0.8.37 AI).

The two features are off by default.

* the **research report** asks Claude (with web search) or a local Ollama model about a hard
  track still unresolved after research: the tags, the length, research's own proposals and
  evidence summaries, and, only when ``ai_research_report_sends`` says so, the file name and its
  two parent folders (:func:`dossier_for`; never a drive, share or full path);
* **cover image reading** asks a local Ollama vision model or Claude what an embedded front
  cover says (album title, artist, catalogue marks, disc labels, a generic sleeve).

Both are evidence only. :func:`track_evidence` reads a track's stored answers;
:func:`why_sources` turns them into rows of Review's Why area ("Evidence used"), judged against
the candidate shown; :func:`suggestions` turns them into hard-track evidence suggestions
(``application/hard_track_evidence.Suggestion``), which research appends to its candidates as
evidence items (kinds :data:`REPORT_KIND` and :data:`COVER_KIND`) when
``ai_evidence_in_research`` is on, so the confidence model (part AC2) can weigh them as one more
independent kind of evidence. Nothing here writes a file, a tag or a decision.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PureWindowsPath
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.ai_evidence_repository import AiEvidenceStore, StoredReading, StoredReport
from beatneat.domain.ai_evidence import (
    COVER_PROMPT_VERSION,
    MODEL_PRICES,
    PATH_LIKE,
    REPORT_PROMPT_VERSION,
    Budget,
    CoverReading,
    DossierProposal,
    DossierTrack,
    ModelPrice,
    ParsedReport,
    ReportSends,
    cover_from_dict,
    cover_verdict,
    report_from_dict,
    report_verdict,
    to_microusd,
    track_key,
)
from beatneat.domain.ai_models import DEFAULT_MODELS
from beatneat.domain.assistant import local_endpoint_problem, provider_label
from beatneat.domain.outgoing_text import shareable_folders
from beatneat.domain.why import WhySource

REPORT_KIND: Final = "ai_research_report"
COVER_KIND: Final = "ai_cover_reading"
REPORT_SOURCE: Final = "AI research report"
COVER_SOURCE: Final = "Cover image reading"
_EVIDENCE_LINES: Final = 8


class AiEvidenceUnavailable(ValueError):
    """The feature is off or not configured; the sentence says what to set."""


# ---- settings ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FeatureSettings:
    """One feature's provider, model, endpoint and caps, read from the settings."""

    feature: str
    provider: str
    model: str
    endpoint: str
    budget: Budget
    prompt_version: str
    sends: ReportSends = "tags"
    searches_per_track: int = 5
    custom_price: ModelPrice | None = None
    custom_free: bool = False

    @property
    def enabled(self) -> bool:
        return self.provider != "off"

    @property
    def paid(self) -> bool:
        return self.provider in MODEL_PRICES or (
            self.provider == "openai_compatible" and not self.custom_free
        )


def _model_and_endpoint(settings: Any, prefix: str, provider: str) -> tuple[str, str]:
    if provider == "claude":
        return str(getattr(settings, f"{prefix}_claude_model", "claude-sonnet-5-5")), ""
    if provider == "ollama":
        return str(getattr(settings, f"{prefix}_ollama_model", "")).strip(), str(
            getattr(settings, "ai_evidence_ollama_url", "") or ""
        )
    model = str(getattr(settings, f"{prefix}_model", "")).strip()
    if provider == "openai_compatible":
        return model, str(getattr(settings, "assistant_endpoint_url", "") or "")
    endpoint = getattr(settings, "ai_evidence_lm_studio_url", "") if provider == "lm_studio" else ""
    return model or DEFAULT_MODELS.get(provider, ""), endpoint


def _custom_pricing(settings: Any, provider: str) -> tuple[ModelPrice | None, bool]:
    if provider != "openai_compatible":
        return None, False
    if getattr(settings, "ai_evidence_custom_free", False):
        return None, True
    input_price = getattr(settings, "ai_evidence_custom_input_price_usd", None)
    output_price = getattr(settings, "ai_evidence_custom_output_price_usd", None)
    if input_price is None or output_price is None:
        return None, False
    return ModelPrice(input_price, output_price, cache_read=input_price), False


def report_settings(settings: Any) -> FeatureSettings:
    provider = str(getattr(settings, "ai_research_report_provider", "off"))
    model, endpoint = _model_and_endpoint(settings, "ai_research_report", provider)
    sends = str(getattr(settings, "ai_research_report_sends", "tags"))
    price, free = _custom_pricing(settings, provider)
    return FeatureSettings(
        feature="research_report",
        provider=provider,
        model=model,
        endpoint=endpoint,
        budget=Budget(
            run=to_microusd(getattr(settings, "ai_research_report_run_budget_usd", 5.0)),
            month=to_microusd(getattr(settings, "ai_research_report_monthly_budget_usd", 20.0)),
            item=to_microusd(getattr(settings, "ai_research_report_track_budget_usd", 0.5)),
        ),
        prompt_version=REPORT_PROMPT_VERSION,
        sends="tags_and_names" if sends == "tags_and_names" else "tags",
        searches_per_track=int(getattr(settings, "ai_research_report_searches_per_track", 5)),
        custom_price=price,
        custom_free=free,
    )


def cover_settings(settings: Any) -> FeatureSettings:
    provider = str(getattr(settings, "ai_cover_reading_provider", "off"))
    model, endpoint = _model_and_endpoint(settings, "ai_cover_reading", provider)
    price, free = _custom_pricing(settings, provider)
    return FeatureSettings(
        feature="cover_reading",
        provider=provider,
        model=model,
        endpoint=endpoint,
        budget=Budget(
            run=to_microusd(getattr(settings, "ai_cover_reading_run_budget_usd", 2.0)),
            month=to_microusd(getattr(settings, "ai_cover_reading_monthly_budget_usd", 5.0)),
            item=to_microusd(getattr(settings, "ai_cover_reading_image_budget_usd", 0.05)),
        ),
        prompt_version=COVER_PROMPT_VERSION,
        custom_price=price,
        custom_free=free,
    )


def configuration_problem(feature: FeatureSettings) -> str | None:
    """Why a run cannot start (None: it can), in a sentence."""

    name = (
        "The AI research report"
        if feature.feature == "research_report"
        else ("Cover image reading")
    )
    setting = (
        "ai_research_report_provider"
        if feature.feature == "research_report"
        else "ai_cover_reading_provider"
    )
    if not feature.enabled:
        return f"{name} is off. Choose its provider in Settings ({setting}) first."
    if feature.provider == "gemini" and feature.feature == "research_report":
        return "Gemini grounded results are available only in Review for the current selection."
    if feature.provider == "openai_compatible":
        if not feature.endpoint:
            return "Enter the custom endpoint's address in Settings > AI providers > Assistant."
        if feature.custom_free and local_endpoint_problem(feature.endpoint) is not None:
            return "Only an endpoint on this computer can be marked free."
        if not feature.custom_free and feature.custom_price is None:
            return "Enter both input and output prices, or mark the endpoint free if it runs here."
        if not feature.model:
            return f"{name} needs the custom endpoint's model name."
    if feature.provider in MODEL_PRICES and feature.model not in MODEL_PRICES[feature.provider]:
        return (
            f"BeatNeat has no price for this {provider_label(feature.provider)} model. "
            "Choose a documented model in Settings."
        )
    if feature.provider == "ollama" and not feature.model:
        model_setting = (
            "ai_research_report_ollama_model"
            if feature.feature == "research_report"
            else "ai_cover_reading_ollama_model"
        )
        return f"{name} needs the Ollama model's name ({model_setting})."
    return None


# ---- the tracks a run asks about ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TrackRow:
    """One inventory row as the runs read it."""

    inventory_record_id: int
    path: str
    title: str | None
    artist: str | None
    album: str | None
    album_artist: str | None
    year: int | None
    date: str | None
    duration_seconds: float | None
    track_number: int | None
    confidence_score: float | None
    identification_state: str
    review_state: str
    current_identification_run_id: str | None
    size_bytes: int
    modified_time_ns: int


_ROW_COLUMNS: Final = (
    "r.id, r.path, r.title, r.artist, r.album, r.album_artist, r.year, r.date, "
    "r.duration_seconds, r.track_number, r.confidence_score, r.identification_state, "
    "r.review_state, r.current_identification_run_id, r.size_bytes, r.modified_time_ns"
)


def _track_row(row: Sequence[Any]) -> TrackRow:
    return TrackRow(
        inventory_record_id=int(row[0]),
        path=str(row[1]),
        title=row[2],
        artist=row[3],
        album=row[4],
        album_artist=row[5],
        year=None if row[6] is None else int(row[6]),
        date=row[7],
        duration_seconds=None if row[8] is None else float(row[8]),
        track_number=None if row[9] is None else int(row[9]),
        confidence_score=None if row[10] is None else float(row[10]),
        identification_state=str(row[11] or ""),
        review_state=str(row[12] or ""),
        current_identification_run_id=None if row[13] is None else str(row[13]),
        size_bytes=int(row[14] or 0),
        modified_time_ns=int(row[15] or 0),
    )


def routing_cutoff(threshold: float, routing: str) -> float:
    """The raw score under which a proposal is a hard track: the threshold itself, or with
    calibrated routing the lowest score whose calibrated value reaches it."""

    if routing != "calibrated":
        return threshold
    from beatneat.application.confidence_calibration import DECISIONS_MAP

    for low, _high, accuracy in DECISIONS_MAP:
        if accuracy >= threshold:
            return low
    return 1.000001


def hard_track_cutoff(settings: Any) -> float:
    from beatneat.application.hard_track_runtime import threshold_of

    return routing_cutoff(
        threshold_of(settings), str(getattr(settings, "research_confidence_routing", "score"))
    )


def select_tracks(
    session_factory: sessionmaker[Session],
    settings: Any,
    *,
    paths: Sequence[str] | None = None,
    limit: int | None = None,
) -> list[TrackRow]:
    """The named tracks (in the Library), or the hard tracks still unresolved after research.

    A hard track was researched (it has a current research run that did not fail), is not
    settled in Review (neither approved nor kept as it is), and waits in Review with a lead
    scored under ``research_hard_track_threshold`` (compared as
    ``research_confidence_routing`` says); with ``ai_evidence_tracks`` =
    ``in_review_and_unresolved`` also every track research proposed nothing for. In the
    Library's scope (the saved roots, available, not hidden); the lowest scores first, then
    the tracks without a proposal, oldest row first."""

    from beatneat.application.cover_facts import library_scope
    from beatneat.db.inventory_scope import normalize_path
    from beatneat.db.models import InventoryRecordModel

    with session_factory() as session:
        scope = library_scope(session)
        query = session.query(InventoryRecordModel.id).filter(*scope)
        if paths is not None:
            keys = [normalize_path(Path(path)) for path in paths]
            found: list[TrackRow] = []
            for start in range(0, len(keys), 500):
                chunk = keys[start : start + 500]
                ids = [
                    int(row[0])
                    for row in query.filter(InventoryRecordModel.normalized_path.in_(chunk))
                ]
                found.extend(_rows_by_id(session, ids))
            order = {key: index for index, key in enumerate(keys)}
            found.sort(key=lambda row: order.get(normalize_path(Path(row.path)), 0))
            return found[:limit] if limit is not None else found
        cutoff = hard_track_cutoff(settings)
        in_review = (InventoryRecordModel.review_state == "required") & (
            InventoryRecordModel.confidence_score.is_(None)
            | (InventoryRecordModel.confidence_score < cutoff)
        )
        wanted = (
            in_review | (InventoryRecordModel.identification_state == "unresolved")
            if str(getattr(settings, "ai_evidence_tracks", "in_review"))
            == "in_review_and_unresolved"
            else in_review
        )
        ids = [
            int(row[0])
            for row in query.filter(
                InventoryRecordModel.current_identification_run_id.is_not(None),
                InventoryRecordModel.review_state.not_in(("approved", "rejected")),
                InventoryRecordModel.identification_state.not_in(("failed", "blocked")),
                wanted,
            ).order_by(
                InventoryRecordModel.confidence_score.is_(None),
                InventoryRecordModel.confidence_score,
                InventoryRecordModel.id,
            )
        ]
        if limit is not None:
            ids = ids[:limit]
        position = {record_id: index for index, record_id in enumerate(ids)}
        return sorted(_rows_by_id(session, ids), key=lambda row: position[row.inventory_record_id])


def _rows_by_id(session: Session, ids: Sequence[int]) -> list[TrackRow]:
    rows: list[TrackRow] = []
    for start in range(0, len(ids), 500):
        chunk = list(ids[start : start + 500])
        if not chunk:
            continue
        marks = ", ".join(str(int(value)) for value in chunk)
        rows.extend(
            _track_row(row)
            for row in session.execute(
                text(
                    # Fixed columns and integer ids only.
                    f"SELECT {_ROW_COLUMNS} FROM inventory_records AS r "  # nosec B608
                    f"WHERE r.id IN ({marks}) ORDER BY r.id"
                )
            )
        )
    return rows


# ---- the dossier -------------------------------------------------------------------------------


def _safe_evidence(source: object, summary: object, supports: object) -> str | None:
    text_value = " ".join(str(summary or "").split())
    if not text_value or PATH_LIKE.search(text_value):
        return None
    verdict = "supports" if supports else "contradicts"
    return f"{str(source or 'A source')[:64]} ({verdict}): {text_value[:200]}"


def dossier_for(
    session_factory: sessionmaker[Session], row: TrackRow, sends: ReportSends
) -> DossierTrack:
    """What the research report may say about ``row``: its tags, its length, research's three
    best proposals and the lead's evidence summaries (a summary that names a path is left out),
    and with ``tags_and_names`` the file name and its two parent folder names."""

    proposals: list[DossierProposal] = []
    evidence: list[str] = []
    if row.current_identification_run_id is not None:
        with session_factory() as session:
            candidates = session.execute(
                text(
                    "SELECT id, artist, title, album, original_release_date, release_date, "
                    "confidence_score FROM identification_candidates WHERE "
                    "identification_run_id = :run AND inventory_record_id = :record "
                    "ORDER BY rank, confidence_score DESC LIMIT 3"
                ),
                {"run": row.current_identification_run_id, "record": row.inventory_record_id},
            ).all()
            for candidate in candidates:
                proposals.append(
                    DossierProposal(
                        artist=str(candidate[1] or ""),
                        title=str(candidate[2] or ""),
                        album=str(candidate[3] or ""),
                        date=str(candidate[4] or candidate[5] or ""),
                        confidence=None if candidate[6] is None else float(candidate[6]),
                    )
                )
            if candidates:
                for item in session.execute(
                    text(
                        "SELECT source, summary, supports FROM candidate_evidence WHERE "
                        "candidate_id = :candidate AND kind NOT IN (:report, :cover) "
                        "ORDER BY weight DESC, id LIMIT 20"
                    ),
                    {"candidate": candidates[0][0], "report": REPORT_KIND, "cover": COVER_KIND},
                ):
                    line = _safe_evidence(item[0], item[1], item[2])
                    if line is not None and line not in evidence:
                        evidence.append(line)
                    if len(evidence) >= _EVIDENCE_LINES:
                        break
    return replace(identity_of(row, sends), proposals=tuple(proposals), evidence=tuple(evidence))


def identity_of(row: TrackRow, sends: ReportSends) -> DossierTrack:
    """The track's own facts the report may send (its tags, length and, with
    ``tags_and_names``, its names), without research's findings: what the track key reads."""

    path = PureWindowsPath(row.path)
    folders = tuple(part for part in (path.parent.name, path.parent.parent.name) if part)
    shareable = shareable_folders(path)
    return DossierTrack(
        artist=row.artist or "",
        title=row.title or "",
        album=row.album or "",
        album_artist=row.album_artist or "",
        year=str(row.year or (row.date or "")[:4] or ""),
        duration_seconds=row.duration_seconds,
        track_number=row.track_number,
        file_name=path.stem if sends == "tags_and_names" else "",
        folders=folders if sends == "tags_and_names" else (),
        withheld=tuple(name for name in folders if name not in shareable),
    )


def track_keys_of(row: TrackRow) -> tuple[str, ...]:
    """The keys a stored report of ``row`` may be under (either privacy choice)."""

    choices: tuple[ReportSends, ...] = ("tags", "tags_and_names")
    return tuple(track_key(identity_of(row, sends), sends) for sends in choices)


# ---- the read side -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TrackAiEvidence:
    """A track's newest stored answers (either may be missing)."""

    report: ParsedReport | None = None
    report_record: StoredReport | None = None
    reading: CoverReading | None = None
    reading_record: StoredReading | None = None

    @property
    def empty(self) -> bool:
        return self.report is None and self.reading is None


def picture_digest(data: bytes) -> str:
    return hashlib.sha256(bytes(data)).hexdigest()


def track_evidence(
    session_factory: sessionmaker[Session],
    *,
    inventory_record_id: int | None = None,
    track_keys: Sequence[str] = (),
    image_sha256: str | None = None,
) -> TrackAiEvidence:
    """The newest answered report and reading of one track (any provider and model)."""

    store = AiEvidenceStore(session_factory)
    report_record = next(
        (
            report
            for report in store.reports_for(
                inventory_record_ids=() if inventory_record_id is None else (inventory_record_id,),
                track_keys=track_keys,
            )
            if report.status == "answered" and report.prompt_version == REPORT_PROMPT_VERSION
        ),
        None,
    )
    reading_record = (
        next(
            (
                reading
                for reading in store.readings_for((image_sha256,))
                if reading.status == "answered" and reading.prompt_version == COVER_PROMPT_VERSION
            ),
            None,
        )
        if image_sha256
        else None
    )
    return TrackAiEvidence(
        report=None if report_record is None else report_from_dict(report_record.document),
        report_record=report_record,
        reading=None if reading_record is None else cover_from_dict(reading_record.document),
        reading_record=reading_record,
    )


def _candidate_line(candidate: Any) -> str:
    line = f'"{candidate.artist} - {candidate.title}"'
    if candidate.album:
        line += f' on "{candidate.album}"'
    if candidate.date:
        line += f" ({candidate.date[:4]})"
    return line


def report_sentence(report: ParsedReport, record: StoredReport | None) -> str:
    """The report in one or two plain sentences, with who answered and its sources."""

    who = ""
    if record is not None:
        mode = ", with web search" if record.provider in {"claude", "openai", "xai"} else ""
        who = f" ({record.model}{mode})"
    if not report.candidates:
        return f"The AI research report{who} found no recording that fits." + (
            f" {report.summary}" if report.summary else ""
        )
    lead = report.candidates[0]
    evidence_sources = lead.evidence_sources
    cited = (
        f" Sources: {', '.join(evidence_sources[:3])}."
        if evidence_sources
        else " It cites no source, so it is a hint only."
    )
    return (
        f"The AI research report{who} names {_candidate_line(lead)}, "
        f"{round(lead.confidence * 100)} % sure.{cited}"
    )[:600]


def reading_sentence(reading: CoverReading, record: StoredReading | None) -> str:
    who = f" ({record.model})" if record is not None else ""
    if reading.is_generic_sleeve or not reading.is_cover_art:
        return f"The cover reading{who} found a generic sleeve or no cover art."
    parts = []
    if reading.album_title:
        parts.append(f'the album "{reading.album_title}"')
    if reading.artist:
        parts.append(f'the artist "{reading.artist}"')
    if reading.catalogue_marks:
        parts.append(f"the marks {', '.join(reading.catalogue_marks[:3])}")
    if reading.disc_labels:
        parts.append(f"the label {', '.join(reading.disc_labels[:2])}")
    if not parts:
        return f"The cover reading{who} found no album or artist printed on the cover."
    return f"The embedded cover{who} reads {', '.join(parts)}."[:600]


def why_sources(evidence: TrackAiEvidence, values: Mapping[str, Any]) -> tuple[WhySource, ...]:
    """The stored answers as rows of Review's Why area, judged against ``values`` (the shown
    candidate's title, artist, album and album artist)."""

    sources: list[WhySource] = []
    if evidence.report is not None:
        # An uncited answer (a local model's) only informs: measured on a production-size
        # library, a local model without web access repeated research's own proposal for 13
        # of 15 hard tracks research got wrong, so its agreement is no evidence.
        lead = evidence.report.candidates[0] if evidence.report.candidates else None
        verdict = report_verdict(lead, values) if lead is not None and lead.cited else None
        detail = report_sentence(evidence.report, evidence.report_record)
        if lead is not None and lead.excluded_sources:
            detail += " " + " ".join(
                f"{url} · not used ({reason})." for url, reason in lead.excluded_sources
            )
        if verdict is not None and verdict.supports is False:
            detail += " It differs in " + ", ".join(verdict.differing) + "."
        sources.append(
            WhySource(
                id=REPORT_KIND,
                name=REPORT_SOURCE,
                detail=detail,
                verdict=(
                    "agrees"
                    if verdict is not None and verdict.supports
                    else "disagrees"
                    if verdict is not None and verdict.supports is False
                    else "none"
                ),
            )
        )
    if evidence.reading is not None:
        verdict = cover_verdict(evidence.reading, values)
        detail = reading_sentence(evidence.reading, evidence.reading_record)
        if verdict.supports is False:
            detail += " The proposal differs in " + ", ".join(verdict.differing) + "."
        sources.append(
            WhySource(
                id=COVER_KIND,
                name=COVER_SOURCE,
                detail=detail,
                verdict=(
                    "agrees"
                    if verdict.supports
                    else "disagrees"
                    if verdict.supports is False
                    else "none"
                ),
            )
        )
    return tuple(sources)


def suggestions(evidence: TrackAiEvidence) -> list[Any]:
    """The stored answers as hard-track evidence suggestions (``hard_track_evidence``).

    The report's lead candidate counts only when it cites a source the provider's own search
    returned (a release suggestion); an uncited one (a local model's, which mostly repeats
    research's own proposal) is shown in Review and never counted. The cover reading
    suggests the album and the artist printed on it (never a title)."""

    from beatneat.application.hard_track_evidence import Suggestion

    found: list[Suggestion] = []
    if (
        evidence.report is not None
        and evidence.report.candidates
        and evidence.report.candidates[0].cited
    ):
        lead = evidence.report.candidates[0]
        found.append(
            Suggestion(
                source=REPORT_SOURCE,
                kind=REPORT_KIND,
                title=lead.title,
                artist=lead.artist,
                album=lead.album or None,
                date=lead.date or None,
                summary=report_sentence(evidence.report, evidence.report_record),
                url=lead.evidence_sources[0],
                scope="release",
            )
        )
    reading = evidence.reading
    if (
        reading is not None
        and reading.readable
        and reading.is_cover_art
        and not reading.is_generic_sleeve
        and (reading.album_title or reading.artist)
    ):
        found.append(
            Suggestion(
                source=COVER_SOURCE,
                kind=COVER_KIND,
                artist=reading.artist or None,
                album=reading.album_title or None,
                summary=reading_sentence(reading, evidence.reading_record),
                scope="release",
            )
        )
    return found


def stored_answers_exist(session_factory: sessionmaker[Session]) -> bool:
    """Whether any answered report or reading is stored (one indexed probe each)."""

    with session_factory() as session:
        for table in ("ai_research_reports", "ai_cover_readings"):
            if session.execute(
                # One of the two fixed table names above.
                text(f"SELECT 1 FROM {table} WHERE status = 'answered' LIMIT 1")  # nosec B608
            ).first():
                return True
    return False


class StoredAnswers:
    """A track's stored AI answers as hard-track suggestions, by its path (research's step).

    The report is found by the record that asked or by the track's identity (so a copy of an
    answered track finds it too), the reading by the picture the cover facts name for the
    file's current bytes. Reads the database only; nothing is sent."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def suggestions(self, path: str) -> list[Any]:
        from beatneat.db.inventory_scope import normalize_path

        with self._session_factory() as session:
            found = session.execute(
                text("SELECT id FROM inventory_records WHERE normalized_path = :key"),
                {"key": normalize_path(Path(path))},
            ).first()
            if found is None:
                return []
            rows = _rows_by_id(session, (int(found[0]),))
            picture = session.execute(
                text(
                    "SELECT sha256, size_bytes, modified_time_ns FROM cover_facts WHERE "
                    "inventory_record_id = :record AND stale_at IS NULL AND sha256 IS NOT NULL"
                ),
                {"record": int(found[0])},
            ).first()
        if not rows:
            return []
        row = rows[0]
        sha = (
            str(picture[0])
            if picture is not None
            and (int(picture[1]), int(picture[2])) == (row.size_bytes, row.modified_time_ns)
            else None
        )
        evidence = track_evidence(
            self._session_factory,
            inventory_record_id=row.inventory_record_id,
            track_keys=track_keys_of(row),
            image_sha256=sha,
        )
        return [] if evidence.empty else suggestions(evidence)


def evidence_for_path(
    session_factory: sessionmaker[Session], path: str, picture: bytes | None = None
) -> TrackAiEvidence:
    """Review's read (on its worker): the newest stored answers of the track at ``path`` and of
    the embedded ``picture`` Review already read. Empty at once while no answer is stored."""

    from beatneat.db.inventory_scope import normalize_path

    try:
        if not stored_answers_exist(session_factory):
            return TrackAiEvidence()
    except Exception:  # a database before migration 0099: nothing stored
        return TrackAiEvidence()
    with session_factory() as session:
        found = session.execute(
            text("SELECT id FROM inventory_records WHERE normalized_path = :key"),
            {"key": normalize_path(Path(path))},
        ).first()
        rows = _rows_by_id(session, (int(found[0]),)) if found is not None else []
    return track_evidence(
        session_factory,
        inventory_record_id=rows[0].inventory_record_id if rows else None,
        track_keys=track_keys_of(rows[0]) if rows else (),
        image_sha256=picture_digest(picture) if picture else None,
    )


def research_source(session_factory: sessionmaker[Session], settings: Any) -> StoredAnswers | None:
    """What research's hard-track step reads, or None: ``ai_evidence_in_research`` is off, or
    no answer is stored yet (research then runs exactly as before)."""

    if str(getattr(settings, "ai_evidence_in_research", "on")) != "on":
        return None
    try:
        if not stored_answers_exist(session_factory):
            return None
    except Exception:  # a database before migration 0099 has no answers
        return None
    return StoredAnswers(session_factory)


__all__ = [
    "COVER_KIND",
    "COVER_SOURCE",
    "REPORT_KIND",
    "REPORT_SOURCE",
    "AiEvidenceUnavailable",
    "FeatureSettings",
    "TrackAiEvidence",
    "TrackRow",
    "configuration_problem",
    "cover_settings",
    "dossier_for",
    "picture_digest",
    "report_sentence",
    "report_settings",
    "research_source",
    "routing_cutoff",
    "select_tracks",
    "suggestions",
    "track_evidence",
    "track_keys_of",
    "why_sources",
]
