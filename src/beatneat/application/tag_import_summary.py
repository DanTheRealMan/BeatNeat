"""The end of a spreadsheet tag import: what imported, what did not, and why (0.8.58).

Every spreadsheet row ends in exactly one of four counts:

* **imported**: its changes were written (before Apply, the preview counts them as ready);
* **unchanged**: it matched a track but had nothing to change (blank cells kept, or the values
  were already there);
* **skipped**: it was not a usable track row (a malformed row, an identity that is not a valid
  path or ID, no matching or an unavailable track, or a second row naming the same track);
* **refused**: it matched a track but its change was refused (a value too long for its tag, a
  field policy, a tag the file format cannot hold, a file that changed, or a write that failed).

Each skipped or refused row is a **problem** with its spreadsheet row number, the column it is
about (none for a whole row) and the reason. Problems are logged as they are found; the summary
comes back from the preview and from Apply, Activity records it, and the desktop can save it as
a CSV report or a text log.
"""

from __future__ import annotations

import csv
import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path
from typing import Any, Final, Literal

from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.tag_import import TagImportOutcome, TagImportProblem
from beatneat.application.tool_run_activity import record_summary

type ImportStatus = Literal["ready", "imported", "nothing_imported", "not_imported"]

TOOL: Final = "Spreadsheet tag import"
PROBLEM_LABELS: Final[dict[str, str]] = {
    "malformed_row": "Malformed row",
    "invalid_value": "Invalid value",
    "unmatched": "Unmatched",
    "unavailable": "Unavailable",
    "duplicate": "Duplicate",
    "refused": "Refused",
    "not_written": "Not written",
}
OUTCOME_LABELS: Final[dict[str, str]] = {"skipped": "Skipped", "refused": "Refused"}
_TITLES: Final[dict[str, str]] = {
    "imported": "Imported tags from a spreadsheet",
    "nothing_imported": "A spreadsheet tag import found nothing to write",
    "not_imported": "A spreadsheet tag import was not written",
    "ready": "A spreadsheet tag import is ready to review",
}
_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ImportProblem:
    """One spreadsheet row that did not import."""

    row: int
    column: str | None
    problem: TagImportProblem
    outcome: TagImportOutcome
    reason: str

    def document(self) -> dict[str, Any]:
        return {
            "row": self.row,
            "column": self.column,
            "problem": self.problem,
            "problem_label": PROBLEM_LABELS.get(self.problem, self.problem),
            "outcome": self.outcome,
            "reason": self.reason,
        }


def log_problem(problem: ImportProblem, *, source: str | None = None) -> None:
    """Log one problem row the moment it is found."""

    _LOGGER.warning(
        "%s%s: row %d%s: %s: %s",
        TOOL,
        f" ({source})" if source else "",
        problem.row,
        f", column {problem.column}" if problem.column else "",
        PROBLEM_LABELS.get(problem.problem, problem.problem),
        problem.reason,
    )


def build_summary(
    *,
    rows: int,
    ready: Iterable[int],
    unchanged: Iterable[int],
    problems: Iterable[ImportProblem],
    source: str | None = None,
    status: ImportStatus | None = None,
) -> dict[str, Any]:
    """The summary document every interface returns (see the module)."""

    ready_rows = sorted(set(ready))
    unchanged_rows = sorted(set(unchanged))
    listed = sorted(problems, key=lambda item: (item.row, item.column or ""))
    skipped = len({item.row for item in listed if item.outcome == "skipped"})
    refused = len({item.row for item in listed if item.outcome == "refused"})
    chosen: ImportStatus = status or ("ready" if ready_rows else "nothing_imported")
    return {
        "status": chosen,
        "source": source,
        "rows": rows,
        "ready": len(ready_rows),
        "imported": len(ready_rows) if chosen == "imported" else 0,
        "unchanged": len(unchanged_rows),
        "skipped": skipped,
        "refused": refused,
        "ready_rows": ready_rows,
        "unchanged_rows": unchanged_rows,
        "problems": [item.document() for item in listed],
        "finished_at": datetime.now(UTC).isoformat(),
    }


def finish_summary(
    summary: Mapping[str, Any], *, written: bool, reason: str | None = None, log: bool = True
) -> dict[str, Any]:
    """The preview's summary once Apply ended: imported, or every ready row not written."""

    problems = [_problem(item) for item in summary.get("problems", ())]
    ready = [int(row) for row in summary.get("ready_rows", ())]
    if not written:
        failure = reason or "The write did not finish."
        for row in ready:
            problem = ImportProblem(row, None, "not_written", "refused", failure)
            if log:
                log_problem(problem, source=summary.get("source"))
            problems.append(problem)
        ready = []
    return build_summary(
        rows=int(summary.get("rows") or 0),
        ready=ready,
        unchanged=[int(row) for row in summary.get("unchanged_rows", ())],
        problems=problems,
        source=summary.get("source"),
        status="imported" if written else "not_imported",
    )


def counts_text(summary: Mapping[str, Any]) -> str:
    """'12 imported, 3 unchanged, 2 skipped, 1 refused' (ready instead of imported before
    Apply)."""

    first = (
        f"{int(summary.get('ready') or 0):,} ready"
        if summary.get("status") == "ready"
        else f"{int(summary.get('imported') or 0):,} imported"
    )
    rest = ", ".join(
        f"{int(summary.get(name) or 0):,} {name}" for name in ("unchanged", "skipped", "refused")
    )
    return f"{first}, {rest}"


def record_import_activity(
    session_factory: sessionmaker[Session], summary: Mapping[str, Any]
) -> str | None:
    """Activity's row of the finished import, with every problem row (best effort)."""

    status = str(summary.get("status") or "nothing_imported")
    title = _TITLES.get(status, _TITLES["nothing_imported"])
    source = summary.get("source")
    line = f"{TOOL}{f' of {source}' if source else ''} · {counts_text(summary)}"
    return record_summary(
        session_factory,
        tool=TOOL,
        title=title,
        summary=line,
        entries=[
            (
                _row_label(item),
                f"{item.get('problem_label') or item.get('problem')}. {item.get('reason')}",
            )
            for item in summary.get("problems", ())
        ],
    )


def summary_csv(summary: Mapping[str, Any]) -> str:
    """The summary as a CSV report: the counts, then one line per problem row."""

    stream = StringIO(newline="")
    writer = csv.writer(stream)
    if summary.get("source"):
        writer.writerow(["Spreadsheet", summary["source"]])
    writer.writerow(["Rows", int(summary.get("rows") or 0)])
    for name in ("imported", "ready", "unchanged", "skipped", "refused"):
        if name == "ready" and summary.get("status") != "ready":
            continue
        writer.writerow([name.capitalize(), int(summary.get(name) or 0)])
    writer.writerow([])
    writer.writerow(["Row", "Column", "Problem", "Outcome", "Reason"])
    for item in summary.get("problems", ()):
        writer.writerow(
            [
                item.get("row"),
                item.get("column") or "",
                item.get("problem_label") or item.get("problem"),
                OUTCOME_LABELS.get(str(item.get("outcome")), item.get("outcome")),
                item.get("reason"),
            ]
        )
    return stream.getvalue()


def summary_text(summary: Mapping[str, Any]) -> str:
    """The summary as a plain text log."""

    lines = [f"{TOOL}: {_TITLES.get(str(summary.get('status')), '')}".rstrip(": ")]
    if summary.get("source"):
        lines.append(f"Spreadsheet: {summary['source']}")
    if summary.get("finished_at"):
        lines.append(f"Finished: {summary['finished_at']}")
    lines.append(f"Rows: {int(summary.get('rows') or 0):,} · {counts_text(summary)}")
    problems: Sequence[Mapping[str, Any]] = summary.get("problems", ())
    lines.append("")
    if not problems:
        lines.append("No problem rows.")
    else:
        lines.append(f"Problem rows ({len(problems):,}):")
        for item in problems:
            outcome = OUTCOME_LABELS.get(str(item.get("outcome")), str(item.get("outcome")))
            lines.append(
                f"{_row_label(item)} · {item.get('problem_label') or item.get('problem')} "
                f"({outcome.lower()}): {item.get('reason')}"
            )
    return "\n".join(lines) + "\n"


def save_summary(path: Path, summary: Mapping[str, Any]) -> Path:
    """Save the summary as a CSV report (``.csv``) or a text log (any other name)."""

    target = path.absolute()
    if target.is_symlink():
        raise ValueError("Choose a file that is not a symbolic link.")
    if target.suffix.casefold() == ".csv":
        target.write_text(summary_csv(summary), encoding="utf-8-sig", newline="")
    else:
        target.write_text(summary_text(summary), encoding="utf-8")
    return target


def _row_label(item: Mapping[str, Any]) -> str:
    column = item.get("column")
    return f"Row {item.get('row')}" + (f" · {column}" if column else "")


def _problem(item: Mapping[str, Any]) -> ImportProblem:
    return ImportProblem(
        row=int(item["row"]),
        column=item.get("column"),
        problem=item["problem"],
        outcome=item["outcome"],
        reason=str(item.get("reason") or ""),
    )


__all__ = [
    "OUTCOME_LABELS",
    "PROBLEM_LABELS",
    "TOOL",
    "ImportProblem",
    "build_summary",
    "counts_text",
    "finish_summary",
    "log_problem",
    "record_import_activity",
    "save_summary",
    "summary_csv",
    "summary_text",
]
