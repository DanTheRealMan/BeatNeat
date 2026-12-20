"""Reviewers' decisions as ground truth, shared by the evaluation harness and the app.

``scripts/accuracy_eval.py`` (0.8.37 part AC) builds its ground truth from the proposals people
decided, and fits the evidence confidence on them. The monthly accuracy report
(``application/accuracy_report``) and the model refit (``application/evidence_confidence_refit``)
need the same reading of the same decisions, so it lives here and the script imports it:

* **Matching** (:func:`matches`): whether a proposal gives a decided answer, at the level of the
  recording (title and artist), the release (also the album) or the whole proposal (also the
  year), with credit forms, edition words and punctuation aside.
* **Decided proposals** (:func:`decided_proposals`): a *proposal* is the lead candidate (lowest
  rank) of a research run; each person's decision about a track (Review's own decisions and the
  reviewer decisions: keep, hold, other values) is matched to the research run current when it
  was made. Full Auto's approvals are not ground truth. Each (track, proposal) keeps its latest
  decision. ``since`` keeps only the decisions made from that moment on.
* **Verdicts** (:func:`judged`): approved as proposed is right; approved with another candidate,
  other values or kept tags is right only when they give the proposal's own answer; kept
  unresolved and held are uncertain.
* **Fitting** (:func:`evidence_examples`, :func:`fit_evidence`): the decided proposals with a
  known answer as examples of the evidence confidence, a cross-validated evaluation and the
  model fitted on every example.

Everything reads a database through a :class:`Rows` connection: ``sqlite3`` with
``sqlite3.Row`` (the script, read-only) or :class:`SessionRows` over a SQLAlchemy session (the
app). Nothing here writes.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final, Protocol

from beatneat.application.evidence_confidence import FIELDS, Field

BANDS: Final[tuple[tuple[str, float, float], ...]] = (
    ("<50", 0.0, 0.50),
    ("50-70", 0.50, 0.70),
    ("70-85", 0.70, 0.85),
    ("85-95", 0.85, 0.95),
    ("95+", 0.95, 1.000001),
)
HARD_THRESHOLD: Final = 0.85
LEVELS: Final[tuple[str, ...]] = ("identity", "release", "full")

_BRACKETED: Final = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")
_FEAT: Final = re.compile(r"\s+(feat\.?|featuring|ft\.?|with|&|and|x|vs\.?)\s+.*$", re.IGNORECASE)
_LEADING_THE: Final = re.compile(r"^the\s+", re.IGNORECASE)
EDITION_WORDS: Final = re.compile(
    r"\s*[\(\[][^\)\]]*(edition|remaster|deluxe|expanded|anniversary|version|reissue|bonus|mono|"
    r"stereo|special|legacy|collector)[^\)\]]*[\)\]]",
    re.IGNORECASE,
)


# -- matching ------------------------------------------------------------------------------------


def fold(value: object) -> str:
    """Case, accent, punctuation and "&"/"and" insensitive form of a value."""

    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "", text.casefold().replace("&", " and "))


def _title_key(value: object) -> str:
    return fold(_BRACKETED.sub("", str(value or ""))) or fold(value)


def _artist_key(value: object) -> str:
    text = _LEADING_THE.sub("", str(value or "").strip())
    return fold(_FEAT.sub("", text)) or fold(text)


def album_key(value: object) -> str:
    return fold(EDITION_WORDS.sub("", str(value or ""))) or fold(value)


def year_of(value: object) -> str | None:
    match = re.match(r"\s*(\d{4})", str(value or ""))
    return match.group(1) if match else None


def same_title(left: object, right: object) -> bool:
    return bool(fold(left)) and _title_key(left) == _title_key(right)


_CREDIT_SPLIT: Final = re.compile(
    r"\s*(?:,|;|/|&|\+|\band\b|\bfeat\.?|\bfeaturing\b|\bft\.?|\bwith\b|\bx\b|\bvs\.?)\s*",
    re.IGNORECASE,
)


def _credit_names(value: object) -> set[str]:
    names = {
        fold(_LEADING_THE.sub("", part.strip())) for part in _CREDIT_SPLIT.split(str(value or ""))
    }
    return {name for name in names if len(name) >= 2}


def same_artist(left: object, right: object) -> bool:
    """The same act: equal, one credit inside the other, or a shared credited name."""

    a, b = _artist_key(left), _artist_key(right)
    if not a or not b:
        return False
    if a == b or a in b or b in a:
        return True
    full_a, full_b = fold(left), fold(right)
    if full_a and full_b and (full_a in full_b or full_b in full_a):
        return True
    return bool(_credit_names(left) & _credit_names(right))


def title_similarity(left: object, right: object) -> float:
    from difflib import SequenceMatcher

    a, b = _title_key(left), _title_key(right)
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def same_album(left: object, right: object) -> bool:
    return bool(fold(left)) and album_key(left) == album_key(right)


def matches(proposal: Mapping[str, Any], truth: Mapping[str, Any], level: str = "full") -> bool:
    """Whether ``proposal`` gives ``truth``'s answer at ``level``.

    ``identity``: the same title and artist (a credit form or "feat." tail aside); ``release``:
    also the same album (an edition qualifier aside), when the truth names one; ``full``: also
    the same year, when the truth names one.
    """

    if level not in LEVELS:
        raise ValueError(f"unknown level {level!r}")
    if not (
        same_title(proposal.get("title"), truth.get("title"))
        and same_artist(proposal.get("artist"), truth.get("artist"))
    ):
        return False
    if level == "identity":
        return True
    if truth.get("album") and not same_album(proposal.get("album"), truth.get("album")):
        return False
    if level == "release":
        return True
    truth_year = year_of(truth.get("date"))
    return truth_year is None or year_of(proposal.get("date")) == truth_year


def band_of(score: float | None) -> str:
    if score is None:
        return "none"
    for name, low, high in BANDS:
        if low <= score < high:
            return name
    return BANDS[-1][0] if score >= 1.0 else BANDS[0][0]


# -- the decided proposals -------------------------------------------------------------------


class Rows(Protocol):
    """What the readers need of a connection: ``execute`` with ``?`` parameters, rows read by
    column name."""

    def execute(self, sql: str, parameters: Sequence[Any] = ..., /) -> Any: ...


class SessionRows:
    """A :class:`Rows` connection over a SQLAlchemy session (rows as mappings)."""

    def __init__(self, session: Any) -> None:
        self._session = session

    def execute(self, sql: str, parameters: Sequence[Any] = ()) -> _MappedResult:
        result = self._session.connection().exec_driver_sql(sql, tuple(parameters))
        return _MappedResult(result)


class _MappedResult:
    def __init__(self, result: Any) -> None:
        self._result = result

    def __iter__(self) -> Iterator[Mapping[str, Any]]:
        for row in self._result:
            yield row._mapping

    def fetchall(self) -> list[Mapping[str, Any]]:
        return list(self)


RESEARCH_PROVIDERS_EXCLUDED: Final[frozenset[str]] = frozenset(
    {
        "manual-values",
        "written-twin",
        "kept-release",
        "artist-names",
        "comment-frames",
        "credits",
        "duplicate-copies",
        "genre-repair",
        "release-ids",
    }
)


@dataclass(slots=True)
class Proposal:
    candidate_id: str
    run_id: str | None
    provider: str
    title: str
    artist: str
    album: str | None
    date: str | None
    score: float
    rank: int
    release_id: str | None = None
    album_artist: str | None = None
    # Read for the accuracy report; never part of the values a truth row stores.
    genre: str | None = None
    evidence_json: str | None = None

    def values(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "artist": self.artist,
            "album": self.album,
            "date": self.date,
            "album_artist": self.album_artist,
        }


def excluded_provider(provider: str) -> bool:
    return provider in RESEARCH_PROVIDERS_EXCLUDED


_KEEP_REASON: Final = re.compile(r"reviewer decision ([0-9a-f]{8})", re.IGNORECASE)


def kept_values(kept: Mapping[str, Any]) -> dict[str, Any] | None:
    if not kept or not kept.get("title"):
        return None
    return {
        "title": kept.get("title"),
        "artist": kept.get("artist"),
        "album": kept.get("album"),
        "date": kept.get("date") or kept.get("year"),
    }


@dataclass(slots=True)
class DecidedProposals:
    """The lead proposal of every research run read, each track's runs in time order, and the
    latest decision of each (track, proposal)."""

    leads: dict[str, Proposal] = field(default_factory=dict)
    runs_by_record: dict[int, list[tuple[str, str]]] = field(default_factory=dict)
    events: dict[tuple[int, str | None], dict[str, Any]] = field(default_factory=dict)


_LEADS: Final = """
    SELECT c.id, c.identification_run_id, c.provider, c.title, c.artist, c.album,
           c.release_date, c.original_release_date, c.confidence_score, c.rank,
           c.provider_release_id, c.album_artist{extra},
           r.inventory_record_id, r.created_at
    FROM (
        SELECT *, row_number() OVER (
            PARTITION BY identification_run_id ORDER BY rank, confidence_score DESC
        ) AS position
        FROM identification_candidates
        WHERE provider NOT IN ({marks}) AND identification_run_id IS NOT NULL{records}
    ) AS c JOIN identification_runs AS r ON r.id = c.identification_run_id
    WHERE c.position = 1
"""
_CHUNK: Final = 400
# 0.8.59: the upper bound of a decision read without ``until`` (after every stored time).
LATEST: Final = "9999-12-31 23:59:59.999999"


def stored_moment(moment: datetime) -> str:
    """A moment to the microsecond as the decision tables store it (UTC)."""

    return moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")


def latest_decision_time(connection: Rows) -> str | None:
    """The newest decision's stored time in either decision table (None: no decision)."""

    newest: str | None = None
    for table in ("review_decisions", "reviewer_decisions"):
        # A fixed table name; nothing from outside reaches the statement.
        for row in connection.execute(f"SELECT max(decided_at) AS newest FROM {table}"):  # nosec B608
            value = row["newest"]
            if value is not None and (newest is None or str(value) > newest):
                newest = str(value)
    return newest


def decision_bound(connection: Rows, moment: datetime) -> str:
    """0.8.59: the stored time a long read takes decisions up to, so its Continue reads the same
    ones: ``moment``, or a newer stored decision (a clock set back), so a first read leaves out
    nothing it read before 0.8.59."""

    floor = stored_moment(moment)
    newest = latest_decision_time(connection)
    return floor if newest is None or newest <= floor else newest


def _lead_rows(
    connection: Rows, records: Sequence[int] | None, *, report_columns: bool
) -> Iterator[Mapping[str, Any]]:
    excluded = tuple(sorted(RESEARCH_PROVIDERS_EXCLUDED))
    marks = ",".join("?" for _ in excluded)
    extra = ", c.genre, c.evidence_confidence_json" if report_columns else ""
    if records is None:
        # Generated placeholders only; every value is bound.
        yield from connection.execute(_LEADS.format(marks=marks, records="", extra=extra), excluded)  # nosec B608
        return
    for start in range(0, len(records), _CHUNK):
        chunk = list(records[start : start + _CHUNK])
        restrict = f" AND inventory_record_id IN ({','.join('?' for _ in chunk)})"
        yield from connection.execute(
            _LEADS.format(marks=marks, records=restrict, extra=extra),  # nosec B608
            (*excluded, *chunk),
        )


def _decided_records(connection: Rows, since: str, until: str = LATEST) -> list[int]:
    excluded = tuple(sorted(RESEARCH_PROVIDERS_EXCLUDED))
    marks = ",".join("?" for _ in excluded)
    found: set[int] = set()
    for row in connection.execute(
        # Generated placeholders only; every value is bound.
        "SELECT DISTINCT inventory_record_id FROM review_decisions "  # nosec B608
        f"WHERE origin = 'manual' AND (provider NOT IN ({marks}) OR provider = 'manual-values') "
        "AND decided_at >= ? AND decided_at <= ?",
        (*excluded, since, until),
    ):
        found.add(int(row["inventory_record_id"]))
    for row in connection.execute(
        "SELECT DISTINCT inventory_record_id FROM reviewer_decisions "
        "WHERE kind IN ('keep', 'hold', 'values') AND decided_at >= ? AND decided_at <= ?",
        (since, until),
    ):
        found.add(int(row["inventory_record_id"]))
    return sorted(found)


def decided_proposals(
    connection: Rows,
    *,
    since: str | None = None,
    until: str | None = None,
    report_columns: bool = False,
) -> DecidedProposals:
    """Every decided research proposal of a database (see the module): the leads, each track's
    runs and the latest decision per (track, proposal). ``since`` (a stored time, ``YYYY-MM-DD
    HH:MM:SS``) keeps the decisions made from then on, and reads only their tracks' runs;
    ``report_columns`` also reads each lead's genre and stored evidence confidence and each
    decision's genre (the accuracy report's; a database before 0.8.37 has no such column).
    ``until`` (0.8.59, a stored time) leaves out the decisions made after it, so a report or a
    refit that continues after a pause reads the same decisions as before it."""

    excluded = tuple(sorted(RESEARCH_PROVIDERS_EXCLUDED))
    marks = ",".join("?" for _ in excluded)
    found = DecidedProposals()
    leads, runs_by_record, events = found.leads, found.runs_by_record, found.events
    upper = LATEST if until is None else until
    records = None if since is None else _decided_records(connection, since, upper)
    collected: dict[int, list[tuple[str, str]]] = defaultdict(list)
    for row in _lead_rows(connection, records, report_columns=report_columns):
        proposal = Proposal(
            candidate_id=row["id"],
            run_id=row["identification_run_id"],
            provider=row["provider"],
            title=row["title"],
            artist=row["artist"],
            album=row["album"],
            # The date Review proposes and a write takes: the original release date when
            # research found one, else the release's own.
            date=row["original_release_date"] or row["release_date"],
            score=float(row["confidence_score"]),
            rank=int(row["rank"]),
            release_id=row["provider_release_id"],
            album_artist=row["album_artist"],
            genre=row["genre"] if report_columns else None,
            evidence_json=row["evidence_confidence_json"] if report_columns else None,
        )
        leads[str(row["identification_run_id"])] = proposal
        collected[int(row["inventory_record_id"])].append(
            (str(row["created_at"]), str(row["identification_run_id"]))
        )
    for record_id, runs in collected.items():
        runs.sort()
        runs_by_record[record_id] = runs

    def run_at(record_id: int, decided_at: str) -> str | None:
        chosen = None
        for created_at, run_id in runs_by_record.get(record_id, ()):
            if created_at <= decided_at:
                chosen = run_id
        return chosen

    def offer(record_id: int, run_id: str | None, event: dict[str, Any]) -> None:
        key = (record_id, None if run_id is None else leads[run_id].candidate_id)
        previous = events.get(key)
        if previous is None or str(previous["decided_at"]) <= str(event["decided_at"]):
            event["run_id"] = run_id
            events[key] = event

    lower = "" if since is None else since
    genre_column = "d.proposed_genre," if report_columns else ""
    keeps: dict[str, dict[str, Any]] = {}
    reviewer_rows = connection.execute(
        """
        SELECT d.id, d.inventory_record_id, d.kind, d.document, d.note, d.decided_at,
               (SELECT group_concat(e.event) FROM reviewer_decision_events e
                WHERE e.decision_id = d.id) AS events
        FROM reviewer_decisions AS d WHERE d.kind IN ('keep', 'hold', 'values')
        AND d.decided_at >= ? AND d.decided_at <= ?
        """,
        (lower, upper),
    ).fetchall()
    keep_rows = (
        reviewer_rows
        if since is None
        else connection.execute(
            "SELECT id, kind, document FROM reviewer_decisions WHERE kind = 'keep'"
        ).fetchall()
    )
    for row in keep_rows:
        if row["kind"] == "keep":
            keeps[str(row["id"])[:8]] = json.loads(row["document"] or "{}").get("kept") or {}
    for row in connection.execute(
        # Generated placeholders only; every value is bound.
        f"""
        SELECT d.inventory_record_id, d.candidate_id, d.decision, d.reason, d.provider,
               d.proposed_title, d.proposed_artist, d.proposed_album, d.proposed_date,
               {genre_column} d.confidence_score, d.decided_at, c.identification_run_id
        FROM review_decisions AS d
        LEFT JOIN identification_candidates AS c ON c.id = d.candidate_id
        WHERE (d.origin = 'manual' AND d.provider NOT IN ({marks})
           OR (d.origin = 'manual' AND d.provider = 'manual-values'))
          AND d.decided_at >= ? AND d.decided_at <= ?
        """,  # nosec B608
        (*excluded, lower, upper),
    ):
        record_id = int(row["inventory_record_id"])
        decided_at = str(row["decided_at"])
        values = {
            "title": row["proposed_title"],
            "artist": row["proposed_artist"],
            "album": row["proposed_album"],
            "date": row["proposed_date"],
        }
        genre = row["proposed_genre"] if report_columns else None
        if row["provider"] == "manual-values":
            run_id = run_at(record_id, decided_at)
            offer(
                record_id,
                run_id,
                {
                    "decision": "corrected",
                    "truth": values,
                    "genre": genre,
                    "decided_at": decided_at,
                    "note": "",
                },
            )
            continue
        run_id = None if row["identification_run_id"] is None else str(row["identification_run_id"])
        if run_id is None or run_id not in leads:
            run_id = run_at(record_id, decided_at)
        if row["decision"] == "approved":
            lead = None if run_id is None else leads.get(run_id)
            same = lead is not None and lead.candidate_id == row["candidate_id"]
            offer(
                record_id,
                run_id,
                {
                    "decision": "approved" if same else "approved_other",
                    "truth": values,
                    "genre": genre,
                    "decided_at": decided_at,
                    "note": "",
                },
            )
        else:
            reason = str(row["reason"] or "")
            keep = _KEEP_REASON.search(reason)
            kept = keeps.get(keep.group(1).lower()) if keep else None
            offer(
                record_id,
                run_id,
                {
                    "decision": "kept" if kept else "kept_unresolved",
                    "truth": kept_values(kept) if kept else None,
                    "genre": (kept or {}).get("genre"),
                    "decided_at": decided_at,
                    "note": reason,
                },
            )
    for row in reviewer_rows:
        record_id = int(row["inventory_record_id"])
        decided_at = str(row["decided_at"])
        document = json.loads(row["document"] or "{}")
        approved = "approved" in str(row["events"] or "")
        run_id = run_at(record_id, decided_at)
        if row["kind"] == "keep":
            kept = document.get("kept") or {}
            offer(
                record_id,
                run_id,
                {
                    "decision": "kept",
                    "truth": kept_values(kept),
                    "genre": kept.get("genre"),
                    "decided_at": decided_at,
                    "note": row["note"] or "",
                },
            )
        elif row["kind"] == "hold":
            offer(
                record_id,
                run_id,
                {
                    "decision": "held",
                    "truth": None,
                    "decided_at": decided_at,
                    "note": row["note"] or "",
                },
            )
        elif row["kind"] == "values" and not approved:
            values = document.get("values") or {}
            if values.get("title"):
                offer(
                    record_id,
                    run_id,
                    {
                        "decision": "corrected",
                        "truth": {
                            key: values.get(key) for key in ("title", "artist", "album", "date")
                        },
                        "genre": values.get("genre"),
                        "decided_at": decided_at,
                        "note": row["note"] or "",
                    },
                )
    return found


def judged(lead: Proposal, event: Mapping[str, Any]) -> tuple[str, Mapping[str, Any] | None]:
    """A decision's verdict on its proposal (``right``, ``wrong`` or ``uncertain``) and the
    answer it gives (approved as proposed: the proposal itself)."""

    truth = event.get("truth")
    decision = event["decision"]
    if decision == "approved":
        return "right", lead.values()
    if decision in {"approved_other", "corrected", "kept"} and truth and truth.get("title"):
        return ("right" if matches(lead.values(), truth, "full") else "wrong"), truth
    return "uncertain", truth


# -- the evidence confidence's examples and its fit (0.8.37 part AC2) ------------------------

EVIDENCE_FIELDS: Final[tuple[Field, ...]] = FIELDS
FIELD_LEVEL: Final[dict[Field, str]] = {"song": "identity", "album": "release", "date": "full"}


@dataclass(slots=True)
class EvidenceExample:
    """One decided proposal: its facts, its labels per field and its score."""

    facts: Any
    labels: dict[Field, int]
    score: float

    @property
    def hard(self) -> bool:
        return self.score < HARD_THRESHOLD


def file_snapshot(why_json: str | None) -> Any:
    """The file's tags when the candidate was proposed (the why record's snapshot), or None:
    today's tags may already hold the decided answer, so they are never read."""

    from beatneat.application.evidence_confidence import FileFacts

    if not why_json:
        return None
    try:
        snapshot = json.loads(why_json).get("file")
    except (TypeError, ValueError, AttributeError):
        return None
    if not isinstance(snapshot, dict):
        return None
    return FileFacts(
        title=snapshot.get("title"),
        artist=snapshot.get("artist"),
        album=snapshot.get("album"),
        date=snapshot.get("date"),
    )


def evidence_examples(connection: Rows, rows: Sequence[Mapping[str, Any]]) -> list[EvidenceExample]:
    """The decided proposals with a judged verdict and a known answer, with their facts read
    from the database."""

    from beatneat.application.evidence_confidence import EvidenceFact, ProposalFacts

    wanted = [
        row
        for row in rows
        if row.get("candidate_id")
        and row.get("verdict") in {"right", "wrong"}
        and isinstance(row.get("truth"), Mapping)
        and (row.get("truth") or {}).get("title")
        and row.get("baseline")
    ]
    examples: list[EvidenceExample] = []
    for start in range(0, len(wanted), _CHUNK):
        chunk = wanted[start : start + _CHUNK]
        ids = [str(row["candidate_id"]) for row in chunk]
        marks = ",".join("?" for _ in ids)
        candidates = {
            str(row["id"]): row
            for row in connection.execute(
                # Generated placeholders only; every value is bound.
                "SELECT id, identification_run_id, provider, title, artist, album, album_artist, "
                "release_date, original_release_date, confidence_score, "
                "recording_confidence_score, release_confidence_score, rank, why_json "
                f"FROM identification_candidates WHERE id IN ({marks})",  # nosec B608
                ids,
            )
        }
        evidence: dict[str, list[Any]] = defaultdict(list)
        for row in connection.execute(
            "SELECT candidate_id, kind, supports, source, source_url FROM candidate_evidence "
            f"WHERE candidate_id IN ({marks})",  # nosec B608
            ids,
        ):
            evidence[str(row["candidate_id"])].append(
                EvidenceFact.from_candidate_evidence(
                    str(row["kind"]),
                    bool(row["supports"]),
                    str(row["source"] or ""),
                    row["source_url"],
                )
            )
        runs = sorted({str(row["identification_run_id"]) for row in candidates.values()})
        run_marks = ",".join("?" for _ in runs)
        ranks: dict[str, list[int]] = defaultdict(list)
        for row in connection.execute(
            "SELECT identification_run_id, rank, provider FROM identification_candidates "
            f"WHERE identification_run_id IN ({run_marks})",  # nosec B608
            runs,
        ):
            if not excluded_provider(str(row["provider"])):
                ranks[str(row["identification_run_id"])].append(int(row["rank"]))
        for row in chunk:
            candidate = candidates.get(str(row["candidate_id"]))
            if candidate is None:
                continue
            run_ranks = ranks.get(str(candidate["identification_run_id"]), [])
            facts = ProposalFacts(
                provider=str(candidate["provider"]),
                score=float(candidate["confidence_score"]),
                title=str(candidate["title"]),
                artist=str(candidate["artist"]),
                album=candidate["album"],
                album_artist=candidate["album_artist"],
                date=candidate["original_release_date"] or candidate["release_date"],
                recording_score=candidate["recording_confidence_score"],
                release_score=candidate["release_confidence_score"],
                candidates=max(1, len(run_ranks)),
                alternatives=max(
                    0, sum(1 for rank in run_ranks if rank <= 3) - int(candidate["rank"] <= 3)
                ),
                evidence=tuple(evidence.get(str(row["candidate_id"]), ())),
                file=file_snapshot(candidate["why_json"]),
            )
            labels = {
                name: int(matches(row["baseline"], row["truth"], level))
                for name, level in FIELD_LEVEL.items()
            }
            examples.append(EvidenceExample(facts, labels, float(candidate["confidence_score"])))
    return examples


def certified(
    values: Mapping[Field, float], supports: Mapping[Field, int], *, threshold: float
) -> dict[Field, bool]:
    """Per field: confident under the corroboration rule (nested: song, album, date)."""

    from beatneat.application.evidence_confidence import MINIMUM_KINDS

    out: dict[Field, bool] = {}
    previous = True
    for name in EVIDENCE_FIELDS:
        ok = previous and values[name] >= threshold and supports[name] >= MINIMUM_KINDS
        out[name] = ok
        previous = ok
    return out


class FitStopped(Exception):
    """A fit asked to stop between its steps (a run's Pause or Stop)."""


def fit_key(fold: int | None, name: str) -> str:
    """One logistic fit's name: ``2:album`` (a fold's), ``all:date`` (the exported model's)."""

    return f"{'all' if fold is None else fold}:{name}"


def fit_steps(folds: int) -> int:
    """How many logistic fits :func:`fit_evidence` makes: one per field per fold, then one per
    field on every example (the progress a run counts)."""

    return (folds + 1) * len(EVIDENCE_FIELDS)


def fit_evidence(
    examples: Sequence[EvidenceExample],
    *,
    folds: int = 5,
    l2: float = 1.0,
    baseline_model: Any | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    fitted: Mapping[str, tuple[Mapping[str, float], Sequence[Sequence[float]]]] | None = None,
    on_fit: Callable[[str, dict[str, float], list[tuple[float, float, float]]], None] | None = None,
) -> tuple[dict[str, Any], Any]:
    """Cross-validated evaluation and the model fitted on every example.

    ``baseline_model``: the model the report compares with (the shipped one by default).
    ``progress`` hears each logistic fit; ``is_cancelled`` is asked before each, and a True
    raises :class:`FitStopped`. 0.8.59: each fit has a key (:func:`fit_key`); ``on_fit`` hears
    every fit made (its weights and calibration), and ``fitted`` holds fits an earlier, stopped
    run made on the same examples, which are used as they are instead of being fitted again."""

    from beatneat.application import evidence_confidence_fit as fit
    from beatneat.application.evidence_confidence import (
        CONFIDENT,
        EvidenceModel,
        default_model,
        evidence_confidence,
        features,
        kinds_by_field,
    )

    if min(len(examples), folds) < 2:
        raise ValueError("evidence fitting needs at least two decided proposals and two folds")
    folds = min(len(examples), folds)
    rows = [features(example.facts) for example in examples]
    support_counts = [
        {name: len(kinds) for name, kinds in kinds_by_field(example.facts)[0].items()}
        for example in examples
    ]
    names = sorted({name for row in rows for name in row})
    assignment = fit.folds_of(len(rows), folds)
    baseline_model = baseline_model or default_model()
    baseline = [evidence_confidence(example.facts, baseline_model) for example in examples]
    total_steps = fit_steps(folds)
    done_steps = 0
    kept = dict(fitted or {})

    def fit_field(
        name: Field, indices: Sequence[int], key: str
    ) -> tuple[dict[str, float], list[tuple[float, float, float]]]:
        nonlocal done_steps
        known = kept.get(key)
        if known is not None:
            weights = {str(feature): float(value) for feature, value in known[0].items()}
            blocks = [(float(low), float(high), float(value)) for low, high, value in known[1]]
        else:
            if is_cancelled is not None and is_cancelled():
                raise FitStopped
            training_rows = [rows[index] for index in indices]
            labels = [examples[index].labels[name] for index in indices]
            weights = fit.fit_logistic(training_rows, labels, features=names, l2=l2)
            blocks = fit.isotonic_fit(
                [
                    (fit.predict(weights, row), label)
                    for row, label in zip(training_rows, labels, strict=True)
                ]
            )
            if on_fit is not None:
                on_fit(key, weights, blocks)
        done_steps += 1
        if progress is not None:
            progress(done_steps, total_steps, f"Fitted {done_steps:,} of {total_steps:,} models")
        return weights, blocks

    # Each holdout is scored by weights and calibration fitted only on its training rows,
    # using the same procedure as the exported model.
    calibrated: dict[Field, list[float]] = {name: [0.0] * len(rows) for name in EVIDENCE_FIELDS}
    for fold in range(folds):
        train = [index for index in range(len(rows)) if assignment[index] != fold]
        test = [index for index in range(len(rows)) if assignment[index] == fold]
        for name in EVIDENCE_FIELDS:
            fold_weights, fold_blocks = fit_field(name, train, fit_key(fold, name))
            for index in test:
                calibrated[name][index] = fit.isotonic_value(
                    fit.predict(fold_weights, rows[index]), fold_blocks
                )
    for index in range(len(rows)):  # nested fields
        ceiling = 1.0
        for name in EVIDENCE_FIELDS:
            calibrated[name][index] = min(ceiling, calibrated[name][index])
            ceiling = calibrated[name][index]

    def confident_summary(labels: Sequence[int], size: int) -> dict[str, Any]:
        return {
            "share": round(len(labels) / size, 4),
            "count": len(labels),
            "precision": round(sum(labels) / len(labels), 4) if labels else None,
        }

    def baseline_summary(subset: Sequence[int]) -> dict[str, Any]:
        out: dict[str, Any] = {"examples": len(subset)}
        if subset:
            for name in EVIDENCE_FIELDS:
                chosen = [
                    examples[index].labels[name]
                    for index in subset
                    if baseline[index].confident[name]
                ]
                out[name] = confident_summary(chosen, len(subset))
        return out

    def summary(subset: Sequence[int]) -> dict[str, Any]:
        out: dict[str, Any] = {"examples": len(subset)}
        if not subset:
            return out
        full = [examples[index].labels["date"] for index in subset]
        out["right_as_proposed"] = round(sum(full) / len(full), 4)
        for name in EVIDENCE_FIELDS:
            pairs = [(calibrated[name][index], examples[index].labels[name]) for index in subset]
            score_pairs = [
                (examples[index].score, examples[index].labels[name]) for index in subset
            ]
            out[name] = {
                "auc": fit.auc(pairs),
                "auc_score": fit.auc(score_pairs),
                "ece": fit.expected_calibration_error(pairs),
                "right": round(sum(label for _value, label in pairs) / len(pairs), 4),
            }
        flags = [
            certified(
                {name: calibrated[name][index] for name in EVIDENCE_FIELDS},
                support_counts[index],
                threshold=CONFIDENT,
            )
            for index in subset
        ]
        for name in EVIDENCE_FIELDS:
            chosen = [
                examples[index].labels[name]
                for index, flag in zip(subset, flags, strict=True)
                if flag[name]
            ]
            uncapped = [
                examples[index].labels[name]
                for index in subset
                if calibrated[name][index] >= CONFIDENT
            ]
            out[name]["confident"] = {
                **confident_summary(chosen, len(subset)),
                "without_kind_rule_share": round(len(uncapped) / len(subset), 4),
                "without_kind_rule_precision": (
                    round(sum(uncapped) / len(uncapped), 4) if uncapped else None
                ),
            }
        best = [examples[index].labels["date"] for index in subset if examples[index].score >= 0.99]
        out["score_099"] = {
            "share": round(len(best) / len(subset), 4),
            "precision": round(sum(best) / len(best), 4) if best else None,
        }
        # The whole proposal (the date field) by threshold, with the kind rule, and by band.
        thresholds: dict[str, Any] = {}
        for threshold in (0.80, 0.85, 0.90, 0.95, 0.98):
            accepted = [
                examples[index].labels["date"]
                for index in subset
                if certified(
                    {name: calibrated[name][index] for name in EVIDENCE_FIELDS},
                    support_counts[index],
                    threshold=threshold,
                )["date"]
            ]
            thresholds[f"{threshold:.2f}"] = {
                "share": round(len(accepted) / len(subset), 4),
                "precision": round(sum(accepted) / len(accepted), 4) if accepted else None,
            }
        out["date_thresholds"] = thresholds
        bands: dict[str, list[int]] = defaultdict(list)
        for index in subset:
            bands[band_of(calibrated["date"][index])].append(examples[index].labels["date"])
        out["date_bands"] = {
            name: {"count": len(labels), "right": round(sum(labels) / len(labels), 4)}
            for name, labels in sorted(bands.items())
        }
        return out

    everything = list(range(len(rows)))
    hard = [index for index in everything if examples[index].hard]
    final = {name: fit_field(name, everything, fit_key(None, name)) for name in EVIDENCE_FIELDS}
    weights: dict[str, dict[str, float]] = {name: final[name][0] for name in EVIDENCE_FIELDS}
    calibration: dict[str, Sequence[tuple[float, float, float]]] = {
        name: final[name][1] for name in EVIDENCE_FIELDS
    }
    model = EvidenceModel(
        # The name changes with the numbers, so a refit makes every stored value stale for
        # ``library.evidence_confidence.refresh``.
        name=f"evidence-v1-{len(examples)}-{model_digest(weights, calibration)}",
        weights=weights,
        calibration=calibration,
        fitted_on=len(examples),
    )
    report = {
        "examples": len(examples),
        "features": names,
        "validation_folds": folds,
        "baseline": {
            "model": baseline_model.name,
            "all": baseline_summary(everything),
            "hard": baseline_summary(hard),
        },
        "evaluation": {"all": summary(everything), "hard": summary(hard)},
        "model": model.document(),
    }
    return report, model


def model_digest(weights: Mapping[str, Any], calibration: Mapping[str, Any]) -> str:
    import hashlib

    text = json.dumps({"weights": weights, "calibration": calibration}, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]


__all__ = [
    "BANDS",
    "EDITION_WORDS",
    "EVIDENCE_FIELDS",
    "FIELD_LEVEL",
    "HARD_THRESHOLD",
    "LEVELS",
    "RESEARCH_PROVIDERS_EXCLUDED",
    "DecidedProposals",
    "EvidenceExample",
    "FitStopped",
    "Proposal",
    "Rows",
    "SessionRows",
    "album_key",
    "band_of",
    "certified",
    "decided_proposals",
    "decision_bound",
    "evidence_examples",
    "excluded_provider",
    "file_snapshot",
    "fit_evidence",
    "fit_key",
    "fit_steps",
    "fold",
    "judged",
    "kept_values",
    "latest_decision_time",
    "matches",
    "model_digest",
    "same_album",
    "same_artist",
    "same_title",
    "stored_moment",
    "title_similarity",
    "year_of",
]
