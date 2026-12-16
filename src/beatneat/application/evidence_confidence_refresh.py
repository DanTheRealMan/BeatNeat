"""``research.confidence.refresh``: the evidence confidence of stored candidates (0.8.37 part AC2).

Research stores a candidate's evidence confidence when it proposes it
(``application/evidence_confidence``). Candidates stored before 0.8.37 have none, and a refitted
model (``scripts/accuracy_eval.py fit-evidence``) changes every value. This operation works it
out for the current candidates of every track (the candidates of each track's current research
run): from each candidate's stored evidence, its research run's other candidates and the file's
tags now, exactly as research would have.

* The scope is counted first; progress is the share of it done, so the operation run's
  percentage and time left read true. It stores 500 candidates a transaction and stops between
  them; a Continue selects the candidates still missing (or still from another model).
* ``all_current`` works out every current candidate again (after a refit); otherwise only those
  without a value or with another model's.
* Read-only for media and for every other column: only ``evidence_confidence`` and
  ``evidence_confidence_json`` are written.
"""

from __future__ import annotations

import time
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from typing import Any, Final

from sqlalchemy import text

from beatneat.application.evidence_confidence import (
    UNSCORED_PROVIDERS,
    EvidenceFact,
    EvidenceModel,
    FileFacts,
    ProposalFacts,
    default_model,
    evidence_confidence,
)

BATCH: Final = 500
_SCOPE: Final = """
    FROM identification_candidates AS c
    JOIN inventory_records AS i
      ON i.id = c.inventory_record_id AND i.current_identification_run_id = c.identification_run_id
    WHERE c.provider NOT IN ({unscored})
"""


def _unscored() -> str:
    return ",".join(f"'{name}'" for name in sorted(UNSCORED_PROVIDERS))


def _selection(all_current: bool) -> str:
    scope = _SCOPE.format(unscored=_unscored())
    if all_current:
        return scope
    return (
        scope + " AND (c.evidence_confidence_json IS NULL"
        " OR json_extract(c.evidence_confidence_json, '$.model') IS NOT :model)"
    )


def count(session: Any, *, all_current: bool = False, model: EvidenceModel | None = None) -> int:
    chosen = model or default_model()
    return int(
        session.execute(
            text("SELECT COUNT(*) " + _selection(all_current)), {"model": chosen.name}
        ).scalar_one()
    )


def refresh(
    session_factory: Any,
    *,
    all_current: bool = False,
    limit: int | None = None,
    model: EvidenceModel | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    """Work out and store the evidence confidence of the selected candidates (see the module)."""

    chosen = model or default_model()
    started = time.perf_counter()
    with session_factory() as session:
        selected = count(session, all_current=all_current, model=chosen)
    total = selected if limit is None else min(selected, max(0, int(limit)))
    done = 0
    confident: Counter[str] = Counter()
    bands: Counter[str] = Counter()
    last_id = ""
    stopped = False
    if progress is not None:
        progress(0, total, f"Working out the evidence confidence of {total:,} candidates")
    while done < total:
        if is_cancelled is not None and is_cancelled():
            stopped = True
            break
        size = min(BATCH, total - done)
        with session_factory.begin() as session:
            rows = session.execute(
                text(
                    "SELECT c.id, c.identification_run_id, c.provider, c.title, c.artist, c.album, "
                    "c.album_artist, c.release_date, c.original_release_date, c.confidence_score, "
                    "c.recording_confidence_score, c.release_confidence_score, c.rank, "
                    "i.title AS file_title, i.artist AS file_artist, i.album AS file_album, "
                    "i.date AS file_date " + _selection(all_current) + " AND c.id > :after "
                    "ORDER BY c.id LIMIT :size"
                ),
                {"model": chosen.name, "after": last_id, "size": size},
            ).all()
            if not rows:
                break
            facts = _facts(session, rows)
            for row, item in zip(rows, facts, strict=True):
                result = evidence_confidence(item, chosen)
                session.execute(
                    text(
                        "UPDATE identification_candidates SET evidence_confidence = :value, "
                        "evidence_confidence_json = :document WHERE id = :id"
                    ),
                    {"value": round(result.overall, 4), "document": result.json(), "id": row.id},
                )
                bands[_band(result.overall)] += 1
                for name in ("song", "album", "date"):
                    confident[name] += int(result.is_confident(name))
            last_id = str(rows[-1].id)
            done += len(rows)
        if progress is not None:
            progress(done, total, f"Worked out {done:,} of {total:,} candidates")
    with session_factory() as session:
        remaining = count(session, all_current=False, model=chosen)
    return {
        "model": chosen.name,
        "selected": selected,
        "refreshed": done,
        "remaining": remaining,
        "stopped": stopped,
        "bands": dict(bands),
        "confident": dict(confident),
        "seconds": round(time.perf_counter() - started, 3),
    }


_CANDIDATE_COLUMNS: Final = (
    "c.id, c.identification_run_id, c.provider, c.title, c.artist, c.album, "
    "c.album_artist, c.release_date, c.original_release_date, c.confidence_score, "
    "c.recording_confidence_score, c.release_confidence_score, c.rank, "
    "i.title AS file_title, i.artist AS file_artist, i.album AS file_album, "
    "i.date AS file_date"
)


def facts_of_candidates(session: Any, candidate_ids: Sequence[str]) -> dict[str, ProposalFacts]:
    """The facts of named candidates, exactly as the refresh reads them (the accuracy report
    works out the confidence of a decided proposal stored without one)."""

    found: dict[str, ProposalFacts] = {}
    ids = list(dict.fromkeys(str(value) for value in candidate_ids))
    for start in range(0, len(ids), 400):
        chunk = ids[start : start + 400]
        marks = ",".join(f":c{index}" for index in range(len(chunk)))
        rows = session.execute(
            text(
                # Generated bind names only; every value is bound.
                f"SELECT {_CANDIDATE_COLUMNS} FROM identification_candidates AS c "  # nosec B608
                "JOIN inventory_records AS i ON i.id = c.inventory_record_id "
                f"WHERE c.id IN ({marks}) ORDER BY c.id"
            ),
            {f"c{index}": value for index, value in enumerate(chunk)},
        ).all()
        for row, facts in zip(rows, _facts(session, rows), strict=True):
            found[str(row.id)] = facts
    return found


def _band(value: float) -> str:
    for name, low in (("95+", 0.95), ("85-95", 0.85), ("70-85", 0.70), ("50-70", 0.50)):
        if value >= low:
            return name
    return "<50"


def _facts(session: Any, rows: Sequence[Any]) -> list[ProposalFacts]:
    ids = [str(row.id) for row in rows]
    runs = sorted({str(row.identification_run_id) for row in rows})
    evidence: dict[str, list[EvidenceFact]] = defaultdict(list)
    for start in range(0, len(ids), 400):
        chunk = ids[start : start + 400]
        marks = ",".join(f":e{index}" for index in range(len(chunk)))
        for candidate_id, kind, supports, source, source_url in session.execute(
            text(
                # Generated bind names only; every value is bound.
                "SELECT candidate_id, kind, supports, source, source_url FROM candidate_evidence "
                f"WHERE candidate_id IN ({marks})"  # nosec B608
            ),
            {f"e{index}": value for index, value in enumerate(chunk)},
        ):
            evidence[str(candidate_id)].append(
                EvidenceFact.from_candidate_evidence(
                    str(kind), bool(supports), str(source or ""), source_url
                )
            )
    ranks: dict[str, list[int]] = defaultdict(list)
    for start in range(0, len(runs), 400):
        chunk = runs[start : start + 400]
        marks = ",".join(f":r{index}" for index in range(len(chunk)))
        for run_id, rank in session.execute(
            text(
                # Generated bind names and the fixed provider names; every value is bound.
                "SELECT identification_run_id, rank FROM identification_candidates "
                f"WHERE identification_run_id IN ({marks}) "  # nosec B608
                f"AND provider NOT IN ({_unscored()})"
            ),
            {f"r{index}": value for index, value in enumerate(chunk)},
        ):
            ranks[str(run_id)].append(int(rank))
    out: list[ProposalFacts] = []
    for row in rows:
        run_ranks = ranks.get(str(row.identification_run_id), [])
        out.append(
            ProposalFacts(
                provider=str(row.provider),
                score=float(row.confidence_score),
                title=str(row.title),
                artist=str(row.artist),
                album=row.album,
                album_artist=row.album_artist,
                date=row.original_release_date or row.release_date,
                recording_score=row.recording_confidence_score,
                release_score=row.release_confidence_score,
                candidates=max(1, len(run_ranks)),
                alternatives=max(
                    0, sum(1 for rank in run_ranks if rank <= 3) - int(int(row.rank) <= 3)
                ),
                evidence=tuple(evidence.get(str(row.id), ())),
                file=FileFacts(
                    title=row.file_title,
                    artist=row.file_artist,
                    album=row.file_album,
                    date=row.file_date,
                ),
            )
        )
    return out
