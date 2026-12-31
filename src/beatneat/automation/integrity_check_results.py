"""What the Integrity check page reads from the library (0.9.10).

The check itself is an operation run (``automation/integrity_recheck_runs``), which saves today's
verdicts. The page shows, without a second place for them:

* ``integrity_coverage``: how much of the Library was checked, for its first line and its cards;
* ``verdicts_before``: the saved verdicts of the files a check takes, read before it starts, so
  the results can say what was known earlier;
* ``checked_files``: the files checked since then, the ones that need a look first.

Everything here only reads. The list holds at most ``MAX_LISTED`` files; the counts cover all.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from operator import itemgetter
from pathlib import Path
from typing import Any, Final

from sqlalchemy import Select, and_, case, func, select
from sqlalchemy.orm import Session, sessionmaker

from beatneat.automation.integrity_recheck_runs import Which, check_scope, count_out_of_reach
from beatneat.db.audit_currency_sql import outdated_audit_expression
from beatneat.db.inventory_scope import library_files, normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.source_damage import SourceDamage, classify_source_integrity

MAX_LISTED: Final = 10_000
_NAMES_AT_ONCE: Final = 500
_ROWS_AT_ONCE: Final = 500

type _Query = Select[*tuple[Any, ...]]
# The verdicts that need a look, the worst first.
NEEDS_A_LOOK: Final = ("damaged", "repairable", "fail", "attention")


@dataclass(frozen=True, slots=True)
class IntegrityCoverage:
    """The Library's tracks, those a check looked at, and which of these an older version of it
    looked at. ``away``: the files that the last scan could not reach, which are none of these."""

    tracks: int
    checked: int
    outdated: int
    away: int = 0

    @property
    def never_checked(self) -> int:
        return self.tracks - self.checked


@dataclass(frozen=True, slots=True)
class Verdict:
    """A saved verdict: its class (``source_damage.SourceIntegrityClass``) and its findings.
    ``older`` says that an older version of the check gave it."""

    state: str
    findings: str = ""
    older: bool = False

    def read(self) -> SourceDamage:
        return classify_source_integrity(self.state, self.findings)


@dataclass(frozen=True, slots=True)
class CheckedFile:
    record_id: int
    path: str
    kind: str
    today: Verdict


@dataclass(frozen=True, slots=True)
class CheckedFiles:
    """The files one check looked at: the listed ones, and how many there are of each kind."""

    files: tuple[CheckedFile, ...] = ()
    counts: Mapping[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def integrity_coverage(factory: sessionmaker[Session]) -> IntegrityCoverage:
    record = InventoryRecordModel
    with factory() as session:
        row = session.execute(
            select(
                func.count(record.id),
                func.sum(case((record.audio_integrity_state != "not_checked", 1), else_=0)),
                func.sum(case((outdated_audit_expression(), 1), else_=0)),
            ).where(*library_files(session))
        ).one()
        away = count_out_of_reach(session, "all")
    tracks, checked, outdated = (int(value or 0) for value in row)
    return IntegrityCoverage(tracks, checked, outdated, away)


def _parts(query: _Query, paths: Collection[Path] | None) -> Iterator[_Query]:
    """``query`` for all its files, or once for each ``_NAMES_AT_ONCE`` of the named ones."""

    if paths is None:
        yield query
        return
    names = sorted({normalize_path(path) for path in paths})
    for start in range(0, len(names), _NAMES_AT_ONCE):
        some = names[start : start + _NAMES_AT_ONCE]
        yield query.where(InventoryRecordModel.normalized_path.in_(some))


def _rows(session: Session, query: _Query, paths: Collection[Path] | None) -> Iterator[Any]:
    """The rows a few at a time: a long list never holds the window up."""

    for part in _parts(query, paths):
        yield from session.execute(part.execution_options(yield_per=_ROWS_AT_ONCE))


def verdicts_before(
    factory: sessionmaker[Session],
    which: Which,
    *,
    folder: Path | None = None,
    paths: Collection[Path] | None = None,
) -> dict[int, Verdict]:
    """The saved verdicts of the files a check takes. Nothing is known of the ones never
    checked, and the findings of a file that passed say nothing: both stay out."""

    if which == "never_checked":
        return {}
    record = InventoryRecordModel
    state = record.audio_integrity_state
    shared: dict[tuple[str, str, bool], Verdict] = {}
    known: dict[int, Verdict] = {}
    with factory() as session:
        query = select(
            record.id,
            state,
            case((state == "pass", ""), else_=record.audio_integrity_findings),
            outdated_audit_expression(),
        ).where(check_scope(session, which, folder=folder), state != "not_checked")
        for record_id, saved, findings, older in _rows(session, query, paths):
            key = (str(saved), findings or "", bool(older))
            verdict = shared.get(key)
            if verdict is None:
                verdict = shared[key] = Verdict(*key)
            known[int(record_id)] = verdict
    return known


def checked_files(
    factory: sessionmaker[Session],
    since: datetime,
    *,
    folder: Path | None = None,
    paths: Collection[Path] | None = None,
    limit: int = MAX_LISTED,
) -> CheckedFiles:
    """The files with a verdict saved since ``since``: the worst first, then by path. The
    database counts them; only the listed ones are read."""

    record = InventoryRecordModel
    state = record.audio_integrity_state
    counts: Counter[str] = Counter()
    listed: list[CheckedFile] = []
    with factory() as session:
        scope = and_(
            check_scope(session, "all", folder=folder),
            record.audio_integrity_checked_at >= since,
        )
        by_state = select(state, func.count(record.id)).where(scope).group_by(state)
        for part in _parts(by_state, paths):
            for saved, number in session.execute(part):
                counts[str(saved)] += int(number)
        columns = select(
            record.id, record.path, record.normalized_path, record.audio_integrity_findings
        )
        # Named files are found by their names. SQLite took the index on the verdicts instead and
        # went through every file that passed: a computed value has no index (0.9.10).
        verdict_is = state if paths is None else state.concat("")
        # Only a failed check needs its findings to say what it means.
        failed: dict[str, list[tuple[str, CheckedFile]]] = {}
        if counts.pop("fail", 0):
            query = columns.where(scope, verdict_is == "fail")
            for record_id, path, name, findings in _rows(session, query, paths):
                verdict = Verdict("fail", findings or "")
                kind = verdict.read().classification
                counts[kind] += 1
                item = CheckedFile(int(record_id), str(path), kind, verdict)
                failed.setdefault(kind, []).append((str(name), item))
        for kind in (*NEEDS_A_LOOK, "pass"):
            room = limit - len(listed)
            if room <= 0:
                break
            found = failed.get(kind)
            if found is None and counts[kind]:
                query = columns.where(scope, verdict_is == kind)
                query = query.order_by(record.normalized_path).limit(room)
                found = [
                    (
                        str(name),
                        CheckedFile(
                            int(record_id),
                            str(path),
                            kind,
                            Verdict(kind, "" if kind == "pass" else findings or ""),
                        ),
                    )
                    for record_id, path, name, findings in _rows(session, query, paths)
                ]
            listed += [item for _name, item in sorted(found or (), key=itemgetter(0))[:room]]
    return CheckedFiles(tuple(listed), {kind: n for kind, n in counts.items() if n})


def record_ids(factory: sessionmaker[Session], paths: Collection[str]) -> dict[str, int]:
    """The library's id of each of ``paths`` it knows (the files a check left out, at most
    ``MAX_LISTED_NOT_CHECKED``)."""

    record = InventoryRecordModel
    keys = {normalize_path(Path(path)): path for path in paths}
    names = list(keys)
    found: dict[str, int] = {}
    with factory() as session:
        for start in range(0, len(names), _NAMES_AT_ONCE):
            rows = session.execute(
                select(record.normalized_path, record.id).where(
                    record.normalized_path.in_(names[start : start + _NAMES_AT_ONCE])
                )
            )
            found.update((keys[name], int(record_id)) for name, record_id in rows)
    return found


__all__ = [
    "MAX_LISTED",
    "NEEDS_A_LOOK",
    "CheckedFile",
    "CheckedFiles",
    "IntegrityCoverage",
    "Verdict",
    "checked_files",
    "integrity_coverage",
    "record_ids",
    "verdicts_before",
]
