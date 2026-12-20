"""The monthly accuracy report: how often confident proposals were right (owner-approved roadmap).

Over the decisions people made in a window (``accuracy_report_window_days``, the last 30 days by
default), the report measures how often the research proposals the app called **confident**
were accepted as right, and how often a person kept the file's tags as they were or corrected
them. It reads the decisions exactly as the evaluation harness does
(``application/accuracy_truth``): each decision is matched to the research proposal current when
it was made, and Full Auto's own approvals are not counted.

* **Confident** is what Review shows as confident: the stored evidence confidence
  (``application/evidence_confidence``) at the current confidence threshold, a field at the
  threshold or above **and** backed by two independent kinds of evidence. A proposal stored
  without an evidence confidence is worked out by the active model, as
  ``library.evidence_confidence.refresh`` would.
* **By field**: title, artist, album, date and genre. Title and artist take the song's
  confidence, the album and the date their own, the genre the whole proposal's. A field is judged
  only when the decision names it (a date only when the answer has a year, a genre only when both
  name one). Covers are not measured: a decision does not record whether the proposed cover was
  kept.
* **By evidence kind**: every kind that supported a proposal (the fingerprint, MusicBrainz,
  Discogs, the sung words and so on), the whole proposal right or not.
* **Error bars**: a 95 % Wilson score interval for each share, with its count. A band of fewer
  than :data:`MINIMUM_SAMPLE` decisions is "too few to judge": it draws no conclusion and never
  suggests a refit.
* **Falls behind** (``accuracy_report_refit_rule``): by default when the whole interval of the
  confident band (its upper bound) is below the target precision, which is the confidence
  threshold (95 % by default, ``evidence_confidence.CONFIDENT``). The report then records a refit
  suggestion; the refit itself (``application/evidence_confidence_refit``) waits for the owner's
  confirmed apply and is never automatic.

The report reads the database and stores one compact row (``accuracy_reports``); it never reads
or writes a media file. The automation server makes one each month on ``accuracy_report_day``
(the 1st by default) at ``accuracy_report_time`` (04:00 local time by default) under
``accuracy_report_schedule``, as an operation run with Pause, Stop and Continue.

**Continue** (0.8.59) goes on where the run stopped: after each batch of
:data:`CHUNK` decisions the run saves its counts and its position in the window (the run's
checkpoint, kept in the run's own record). Continue after Pause, Stop or an interruption reads
the window's decisions again (one short read that starts over, with the same end, so decisions
made since are not counted) and goes on after the last batch counted, with the window and
settings it started with. When the confidence model changed in between, or the window's
decisions did, it counts again from the first decision and its progress says why.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final
from uuid import uuid4

from beatneat.application.accuracy_truth import (
    Proposal,
    SessionRows,
    decided_proposals,
    decision_bound,
    fold,
    judged,
    same_album,
    same_artist,
    same_title,
    stored_moment,
    year_of,
)
from beatneat.application.evidence_confidence import (
    CONFIDENT,
    KINDS,
    EvidenceConfidence,
    EvidenceModel,
    Field,
    confidence_threshold_of,
    evidence_confidence,
)
from beatneat.application.manifest_schedule import (
    GRACE,
    START_DELAY,
    Decision,
    ScheduleSettings,
)
from beatneat.db.accuracy_report_repository import (
    REPORTS_TABLE,
    AccuracyReportRepository,
    EvidenceModelRepository,
    table_exists,
)

if TYPE_CHECKING:
    from beatneat.config import UserSettings
    from beatneat.db.engine import SessionFactory

REPORT_VERSION: Final = 1
# 0.8.59: the version of the position a report run saves after each batch (Continue).
CHECKPOINT_VERSION: Final = 1
# The two-sided 95 % normal quantile of the Wilson score interval.
Z_95: Final = 1.959963984540054
# Fewer decisions than this in a band are "too few to judge".
MINIMUM_SAMPLE: Final = 30
# The largest decision minimum the setting allows (accuracy_report_min_decisions).
MINIMUM_SAMPLE_MAX: Final = 10_000
CHUNK: Final = 500
SCHEDULES: Final = ("monthly", "off")
RULES: Final = ("interval_below", "estimate_below", "never")
# The settings' defaults: the scheduled report runs on this day of each month at this local
# time (``accuracy_report_day``, ``accuracy_report_time``).
RUN_DAY: Final = 1
RUN_TIME: Final = "04:00"
STATE_FILE_NAME: Final = "accuracy-report-state.json"
OPERATION: Final = "library.accuracy_report.run"
REFIT_OPERATION: Final = "library.evidence_confidence.refit.preview"

FIELDS: Final[tuple[str, ...]] = ("title", "artist", "album", "date", "genre")
FIELD_LABELS: Final[dict[str, str]] = {
    "title": "Title",
    "artist": "Artist",
    "album": "Album",
    "date": "Date",
    "genre": "Genre",
}
# The evidence confidence field that decides whether a report field was confident.
FIELD_CONFIDENCE: Final[dict[str, Field]] = {
    "title": "song",
    "artist": "song",
    "album": "album",
    "date": "date",
    "genre": "date",
}
NOT_MEASURED: Final[tuple[dict[str, str], ...]] = (
    {
        "field": "cover",
        "label": "Cover",
        "reason": "A decision does not record whether the proposed cover was kept, so covers "
        "are not measured.",
    },
)
STATUS_WORDS: Final[dict[str, str]] = {
    "too_few": "Too few to judge",
    "behind": "Behind the target",
    "near": "Below the target, within the error bars",
    "on_target": "On target",
}
RULE_WORDS: Final[dict[str, str]] = {
    "interval_below": "the whole 95 % interval is below the target",
    "estimate_below": "the measured share is below the target",
    "never": "never",
}
# How a decision counts: accepted as proposed, kept as it was, corrected, or not judged.
_OUTCOMES: Final[dict[str, str]] = {
    "approved": "accepted",
    "approved_other": "corrected",
    "corrected": "corrected",
    "kept": "kept",
    "kept_unresolved": "held",
    "held": "held",
}
_GENRE_SPLIT: Final = re.compile(r"\s*[;/,|]\s*")


# -- the measures ---------------------------------------------------------------------------------


def wilson_interval(right: int, count: int, z: float = Z_95) -> tuple[float, float] | None:
    """The Wilson score interval of ``right`` out of ``count`` (None without a count)."""

    if count <= 0:
        return None
    if not 0 <= right <= count:
        raise ValueError("right must be between 0 and the count")
    share = right / count
    squared = z * z
    denominator = 1 + squared / count
    centre = (share + squared / (2 * count)) / denominator
    half = z * math.sqrt(share * (1 - share) / count + squared / (4 * count * count)) / denominator
    return max(0.0, centre - half), min(1.0, centre + half)


def status_of(right: int, count: int, *, target: float, minimum: int = MINIMUM_SAMPLE) -> str:
    """``too_few`` (under ``minimum``), ``behind`` (the whole interval below the target),
    ``near`` (the share below it, the interval reaching it) or ``on_target``."""

    interval = wilson_interval(right, count)
    if interval is None or count < minimum:
        return "too_few"
    if interval[1] < target:
        return "behind"
    if right / count < target:
        return "near"
    return "on_target"


def falls_behind(
    right: int, count: int, *, target: float, rule: str, minimum: int = MINIMUM_SAMPLE
) -> bool:
    """Whether a confident band falls behind under ``rule`` (``accuracy_report_refit_rule``):
    never with too few decisions to judge."""

    if rule not in RULES:
        raise ValueError("rule must be one of: " + ", ".join(RULES) + ".")
    if rule == "never" or count < minimum or count <= 0:
        return False
    if rule == "estimate_below":
        return right / count < target
    interval = wilson_interval(right, count)
    return interval is not None and interval[1] < target


@dataclass(slots=True)
class Tally:
    """Decisions of one band: how many, right, kept as they were, corrected."""

    count: int = 0
    right: int = 0
    kept: int = 0
    corrected: int = 0

    def add(self, right: bool, outcome: str) -> None:
        self.count += 1
        if right:
            self.right += 1
        elif outcome == "kept":
            self.kept += 1
        else:
            self.corrected += 1

    def document(self, *, target: float, minimum: int = MINIMUM_SAMPLE) -> dict[str, Any]:
        interval = wilson_interval(self.right, self.count)
        status = status_of(self.right, self.count, target=target, minimum=minimum)
        return {
            "count": self.count,
            "right": self.right,
            "kept": self.kept,
            "corrected": self.corrected,
            "accuracy": None if not self.count else round(self.right / self.count, 4),
            "low": None if interval is None else round(interval[0], 4),
            "high": None if interval is None else round(interval[1], 4),
            "status": status,
            "status_text": STATUS_WORDS[status],
        }


@dataclass(slots=True)
class _Bands:
    confident: Tally = field(default_factory=Tally)
    other: Tally = field(default_factory=Tally)

    def add(self, confident: bool, right: bool, outcome: str) -> None:
        (self.confident if confident else self.other).add(right, outcome)


# -- the report ---------------------------------------------------------------------------------


def stored_time(moment: datetime) -> str:
    """A moment as the decision tables store it (UTC, ``YYYY-MM-DD HH:MM:SS``)."""

    return moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")


def _genres(value: object) -> frozenset[str]:
    return frozenset(
        folded for part in _GENRE_SPLIT.split(str(value or "")) if (folded := fold(part))
    )


def field_rights(
    lead: Proposal, event: Mapping[str, Any], truth: Mapping[str, Any]
) -> dict[str, bool]:
    """Each report field the decision judges, right or not (a field it says nothing about is
    left out)."""

    if event["decision"] == "approved":
        rights = {name: True for name in ("title", "artist")}
        if lead.album:
            rights["album"] = True
        if year_of(lead.date):
            rights["date"] = True
        if _genres(lead.genre):
            rights["genre"] = True
        return rights
    rights = {
        "title": same_title(lead.title, truth.get("title")),
        "artist": same_artist(lead.artist, truth.get("artist")),
    }
    if truth.get("album"):
        rights["album"] = same_album(lead.album, truth.get("album"))
    if year := year_of(truth.get("date")):
        rights["date"] = year_of(lead.date) == year
    decided, proposed = _genres(event.get("genre")), _genres(lead.genre)
    if decided and proposed:
        rights["genre"] = decided == proposed
    return rights


@dataclass(slots=True)
class _Item:
    record_id: int
    lead: Proposal | None
    event: Mapping[str, Any]
    # The order the report counts in, and a checkpoint's position: (track, proposal).
    key: tuple[int, str]


def report_settings(settings: UserSettings) -> tuple[int, int, str]:
    """The window (days), the confidence threshold (percent) and the refit rule."""

    return (
        int(getattr(settings, "accuracy_report_window_days", 30)),
        confidence_threshold_of(settings),
        str(getattr(settings, "accuracy_report_refit_rule", "interval_below")),
    )


# -- the counts so far, and the checkpoint that keeps them between batches -----------------------


def _tally_list(tally: Tally) -> list[int]:
    return [tally.count, tally.right, tally.kept, tally.corrected]


def _tally_of(value: object) -> Tally:
    if not isinstance(value, list | tuple) or len(value) != 4:
        raise ValueError("A saved tally is four counts.")
    count, right, kept, corrected = (int(part) for part in value)
    if min(count, right, kept, corrected) < 0 or right + kept + corrected != count:
        raise ValueError("A saved tally's counts do not add up.")
    return Tally(count, right, kept, corrected)


def _bands_document(bands: _Bands) -> dict[str, list[int]]:
    return {"confident": _tally_list(bands.confident), "other": _tally_list(bands.other)}


def _bands_of(value: object) -> _Bands:
    if not isinstance(value, Mapping):
        raise ValueError("Saved bands are a JSON object.")
    return _Bands(_tally_of(value.get("confident")), _tally_of(value.get("other")))


def _new_fields() -> dict[str, _Bands]:
    return {name: _Bands() for name in FIELDS}


def _new_kinds() -> defaultdict[str, _Bands]:
    return defaultdict(_Bands)


def _new_counts() -> defaultdict[str, int]:
    return defaultdict(int)


@dataclass(slots=True)
class _Tallies:
    """What the report has counted so far: what a checkpoint keeps between batches."""

    whole: _Bands = field(default_factory=_Bands)
    by_field: dict[str, _Bands] = field(default_factory=_new_fields)
    kinds: defaultdict[str, _Bands] = field(default_factory=_new_kinds)
    counts: defaultdict[str, int] = field(default_factory=_new_counts)
    worked_out: int = 0

    def document(self) -> dict[str, Any]:
        return {
            "whole": _bands_document(self.whole),
            "fields": {name: _bands_document(self.by_field[name]) for name in FIELDS},
            "kinds": {kind: _bands_document(bands) for kind, bands in sorted(self.kinds.items())},
            "counts": dict(sorted(self.counts.items())),
            "worked_out": self.worked_out,
        }

    @classmethod
    def from_document(cls, value: object) -> _Tallies:
        if not isinstance(value, Mapping):
            raise ValueError("The saved counts are a JSON object.")
        by_field, kinds, counts = value.get("fields"), value.get("kinds"), value.get("counts")
        if (
            not isinstance(by_field, Mapping)
            or set(by_field) != set(FIELDS)
            or not isinstance(kinds, Mapping)
            or not isinstance(counts, Mapping)
        ):
            raise ValueError("The saved counts are incomplete.")
        tallies = cls(
            whole=_bands_of(value.get("whole")),
            by_field={name: _bands_of(by_field[name]) for name in FIELDS},
        )
        for kind, bands in kinds.items():
            tallies.kinds[str(kind)] = _bands_of(bands)
        for name, count in counts.items():
            if int(count) < 0:
                raise ValueError("A saved count is negative.")
            tallies.counts[str(name)] = int(count)
        tallies.worked_out = int(value.get("worked_out") or 0)
        return tallies


@dataclass(slots=True)
class Continuation:
    """Where a stopped report goes on: its window and settings, its position and its counts."""

    until: datetime
    # The newest decision time it reads (``decision_bound``): Continue reads the same decisions.
    bound: str
    window_days: int
    threshold_percent: int
    rule: str
    done: int
    total: int
    last: tuple[int, str] | None
    tallies: _Tallies
    # The decision minimum it started with (0.8.59, accuracy_report_min_decisions); None for a
    # checkpoint saved before the minimum was a setting.
    minimum_sample: int | None = None


# Why Continue counts the decisions again from the first one (shown in the run's progress).
UNREADABLE_CHECKPOINT: Final = (
    "The saved position could not be read, so Continue counts the decisions again from the "
    "first one."
)
MODEL_CHANGED: Final = (
    "The confidence model changed while the report was stopped, so Continue counts the "
    "decisions again from the first one, with the model now in use."
)
DECISIONS_CHANGED: Final = (
    "Decisions in the report's window changed while it was stopped, so Continue counts them "
    "again from the first one."
)


def continuation_of(
    checkpoint: Mapping[str, Any] | None, *, model: EvidenceModel
) -> tuple[Continuation | None, str | None]:
    """The position a run saved (``checkpoint``), or None and why it cannot be used: a
    checkpoint of another model is not continued, since its counts measured that model."""

    if checkpoint is None:
        return None, None
    try:
        if checkpoint.get("v") != CHECKPOINT_VERSION or checkpoint.get("operation") != OPERATION:
            raise ValueError("Another kind of checkpoint.")
        until = datetime.fromisoformat(str(checkpoint["until"]))
        bound = str(checkpoint["bound"])
        if until.tzinfo is None or not 19 <= len(bound) <= 40:
            raise ValueError("The window's end is not named.")
        window_days = int(checkpoint["window_days"])
        threshold_percent = int(checkpoint["threshold_percent"])
        rule = str(checkpoint["rule"])
        done, total = int(checkpoint["done"]), int(checkpoint["total"])
        if not 1 <= window_days <= 3650 or rule not in RULES or not 0 <= done <= total:
            raise ValueError("The saved settings are out of range.")
        saved_minimum = checkpoint.get("minimum_sample")
        minimum_sample = None if saved_minimum is None else int(saved_minimum)
        if minimum_sample is not None and not 1 <= minimum_sample <= MINIMUM_SAMPLE_MAX:
            raise ValueError("The saved decision minimum is out of range.")
        last_value = checkpoint.get("last")
        last = None if last_value is None else (int(last_value[0]), str(last_value[1]))
        if (last is None) != (done == 0):
            raise ValueError("The saved position does not match its count.")
        tallies = _Tallies.from_document(checkpoint["tallies"])
    except (KeyError, IndexError, TypeError, ValueError):
        return None, UNREADABLE_CHECKPOINT
    if checkpoint.get("model") != model.name:
        return None, MODEL_CHANGED
    return (
        Continuation(
            until=until.astimezone(UTC),
            bound=bound,
            window_days=window_days,
            threshold_percent=threshold_percent,
            rule=rule,
            done=done,
            total=total,
            last=last,
            tallies=tallies,
            minimum_sample=minimum_sample,
        ),
        None,
    )


def _checkpoint(
    *,
    moment: datetime,
    bound: str,
    window_days: int,
    threshold_percent: int,
    rule: str,
    model: EvidenceModel,
    done: int,
    total: int,
    last: tuple[int, str] | None,
    tallies: _Tallies,
    minimum_sample: int,
) -> dict[str, Any]:
    return {
        "v": CHECKPOINT_VERSION,
        "operation": OPERATION,
        "until": moment.isoformat(),
        "bound": bound,
        "window_days": window_days,
        "threshold_percent": threshold_percent,
        "rule": rule,
        "minimum_sample": minimum_sample,
        "model": model.name,
        "done": done,
        "total": total,
        "last": None if last is None else [last[0], last[1]],
        "tallies": tallies.document(),
    }


def _tally_chunk(
    session_factory: SessionFactory,
    chunk: Sequence[_Item],
    tallies: _Tallies,
    *,
    model: EvidenceModel,
    threshold_percent: int,
) -> None:
    """Count one batch of decisions into ``tallies`` (a checkpoint follows each batch)."""

    from beatneat.application.evidence_confidence_refresh import facts_of_candidates

    missing = [
        item.lead.candidate_id
        for item in chunk
        if item.lead is not None and EvidenceConfidence.from_json(item.lead.evidence_json) is None
    ]
    computed: dict[str, EvidenceConfidence] = {}
    if missing:
        with session_factory() as session:
            for candidate_id, facts in facts_of_candidates(session, missing).items():
                computed[candidate_id] = evidence_confidence(facts, model)
        tallies.worked_out += len(computed)
    counts = tallies.counts
    for item in chunk:
        counts["decisions"] += 1
        lead = item.lead
        if lead is None:
            counts["without_proposal"] += 1
            continue
        outcome = _OUTCOMES.get(str(item.event["decision"]), "held")
        verdict, truth = judged(lead, item.event)
        if outcome == "held" or verdict == "uncertain" or truth is None:
            counts["held"] += 1
            continue
        confidence = EvidenceConfidence.from_json(lead.evidence_json) or computed.get(
            lead.candidate_id
        )
        if confidence is None:
            counts["without_confidence"] += 1
            continue
        shown = confidence.with_threshold(threshold_percent)
        counts["judged"] += 1
        counts[outcome] += 1
        whole_right = verdict == "right"
        whole_confident = shown.is_confident("date")
        tallies.whole.add(whole_confident, whole_right, outcome)
        for name, right in field_rights(lead, item.event, truth).items():
            tallies.by_field[name].add(shown.is_confident(FIELD_CONFIDENCE[name]), right, outcome)
        for kind in sorted({kind for kinds_of in shown.supports.values() for kind in kinds_of}):
            tallies.kinds[kind].add(whole_confident, whole_right, outcome)


def _read_items(
    session_factory: SessionFactory, since: datetime, moment: datetime, bound: str | None
) -> tuple[list[_Item], str]:
    """The decisions of the window, in the report's order, and the newest decision time read
    (``bound``: the one a stopped run read up to). The step Continue does again."""

    with session_factory() as session:
        rows = SessionRows(session)
        upper = decision_bound(rows, moment) if bound is None else bound
        decided = decided_proposals(
            rows, since=stored_time(since), until=upper, report_columns=True
        )
    items = sorted(
        (
            _Item(
                record_id,
                None if event.get("run_id") is None else decided.leads.get(str(event["run_id"])),
                event,
                (int(record_id), str(candidate)),
            )
            for (record_id, candidate), event in decided.events.items()
        ),
        key=lambda item: item.key,
    )
    return items, upper


@dataclass(slots=True)
class _Measured:
    """A report run's end: the document (None: asked to stop first), where it stood, and why
    it counted again from the first decision (None: it did not)."""

    report: dict[str, Any] | None
    done: int
    total: int
    started_at: int = 0
    note: str | None = None


def build_report(
    session_factory: SessionFactory,
    *,
    window_days: int,
    threshold_percent: int,
    rule: str,
    model: EvidenceModel,
    minimum_sample: int = MINIMUM_SAMPLE,
    now: datetime | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    continuation: Continuation | None = None,
    save_checkpoint: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any] | None:
    """The report document over the window ending ``now`` (see the module); None when asked to
    stop before it finished (nothing is stored then). ``continuation`` goes on after the
    batches a stopped run counted; ``save_checkpoint`` hears the position after each batch."""

    return _measure(
        session_factory,
        window_days=window_days,
        threshold_percent=threshold_percent,
        rule=rule,
        model=model,
        minimum_sample=minimum_sample,
        now=now,
        is_cancelled=is_cancelled,
        progress=progress,
        continuation=continuation,
        save_checkpoint=save_checkpoint,
    ).report


def _measure(
    session_factory: SessionFactory,
    *,
    window_days: int,
    threshold_percent: int,
    rule: str,
    model: EvidenceModel,
    minimum_sample: int,
    now: datetime | None,
    is_cancelled: Callable[[], bool] | None,
    progress: Callable[[int, int, str], None] | None,
    continuation: Continuation | None,
    save_checkpoint: Callable[[dict[str, Any]], None] | None,
    note: str | None = None,
    restart_count: Callable[[], None] | None = None,
) -> _Measured:
    if not 1 <= window_days <= 3650:
        raise ValueError("The decision window must be 1 to 3,650 days.")
    if rule not in RULES:
        raise ValueError("rule must be one of: " + ", ".join(RULES) + ".")
    if not 1 <= minimum_sample <= MINIMUM_SAMPLE_MAX:
        raise ValueError("The accuracy report needs a decision minimum of 1 to 10,000.")
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    since = moment - timedelta(days=window_days)
    target = threshold_percent / 100
    if progress is not None:
        if continuation is not None and continuation.done:
            progress(
                continuation.done,
                continuation.total,
                "Reading the decisions again (this short step starts over), then going on "
                f"from decision {continuation.done + 1:,} of {continuation.total:,}",
            )
        elif note is not None:
            progress(0, 0, note)
    items, bound = _read_items(
        session_factory, since, moment, None if continuation is None else continuation.bound
    )
    total = len(items)
    tallies = _Tallies()
    start = 0
    if continuation is not None and continuation.done:
        last = continuation.last
        if (
            total == continuation.total
            and continuation.done <= total
            and items[continuation.done - 1].key == last
        ):
            tallies, start = continuation.tallies, continuation.done
        else:
            note = DECISIONS_CHANGED
            if restart_count is not None:
                restart_count()
    if progress is not None:
        if start:
            progress(start, total, f"Going on from decision {start + 1:,} of {total:,}")
        elif note is not None:
            progress(0, total, note)
        else:
            progress(0, total, f"Reading {total:,} decisions of the last {window_days:,} days")

    def saved(done: int, last: tuple[int, str] | None) -> None:
        if save_checkpoint is not None:
            save_checkpoint(
                _checkpoint(
                    moment=moment,
                    bound=bound,
                    window_days=window_days,
                    threshold_percent=threshold_percent,
                    rule=rule,
                    model=model,
                    done=done,
                    total=total,
                    last=last,
                    tallies=tallies,
                    minimum_sample=minimum_sample,
                )
            )

    position = start
    if not start:
        # 0.8.59: the window's end and the settings it started with (the decision minimum
        # among them) are saved before the first batch, so a Continue keeps them.
        saved(0, None)
    while position < total:
        if is_cancelled is not None and is_cancelled():
            return _Measured(None, position, total, start, note)
        chunk = items[position : position + CHUNK]
        _tally_chunk(
            session_factory, chunk, tallies, model=model, threshold_percent=threshold_percent
        )
        position += len(chunk)
        saved(position, chunk[-1].key)
        if progress is not None:
            progress(position, total, f"Read {position:,} of {total:,} decisions")
    report = _document(
        tallies,
        moment=moment,
        since=since,
        window_days=window_days,
        threshold_percent=threshold_percent,
        target=target,
        rule=rule,
        model=model,
        minimum_sample=minimum_sample,
    )
    return _Measured(report, total, total, start, note)


def _document(
    tallies: _Tallies,
    *,
    moment: datetime,
    since: datetime,
    window_days: int,
    threshold_percent: int,
    target: float,
    rule: str,
    model: EvidenceModel,
    minimum_sample: int,
) -> dict[str, Any]:
    whole, kinds, counts = tallies.whole, tallies.kinds, tallies.counts
    confident = whole.confident.document(target=target, minimum=minimum_sample)
    behind = falls_behind(
        whole.confident.right,
        whole.confident.count,
        target=target,
        rule=rule,
        minimum=minimum_sample,
    )
    refit: dict[str, Any] = {"suggested": behind}
    if behind:
        refit["reason"] = (
            f"Proposals shown as confident were right {_percent(confident['accuracy'])} of the "
            f"time ({_percent(confident['low'])} to {_percent(confident['high'])}, "
            f"{whole.confident.count:,} decisions), below the {_percent(target)} target. "
            "Preview a refit of the confidence model on your decisions."
        )
        refit["operation"] = REFIT_OPERATION
    elif confident["status"] == "too_few":
        refit["reason"] = (
            f"Only {whole.confident.count:,} confident proposals were decided in the last "
            f"{window_days:,} days: too few to judge the model."
        )
    else:
        refit["reason"] = "The confident band keeps up with the target: no refit is suggested."
    return {
        "v": REPORT_VERSION,
        "id": uuid4().hex,
        "created_at": moment.isoformat(),
        "window_days": window_days,
        "since": since.isoformat(),
        "until": moment.isoformat(),
        "model": model.name,
        "model_fitted_on": model.fitted_on,
        "target": round(target, 4),
        "threshold_percent": threshold_percent,
        "minimum_sample": minimum_sample,
        "rule": rule,
        "rule_text": RULE_WORDS[rule],
        "decisions": {
            "total": counts["decisions"],
            "judged": counts["judged"],
            "accepted": counts["accepted"],
            "kept": counts["kept"],
            "corrected": counts["corrected"],
            "held": counts["held"],
            "without_proposal": counts["without_proposal"],
            "without_confidence": counts["without_confidence"],
            "worked_out": tallies.worked_out,
        },
        "confident": confident,
        "not_confident": whole.other.document(target=target, minimum=minimum_sample),
        "fields": [
            {
                "field": name,
                "label": FIELD_LABELS[name],
                "confidence": FIELD_CONFIDENCE[name],
                "confident": tallies.by_field[name].confident.document(
                    target=target, minimum=minimum_sample
                ),
                "not_confident": tallies.by_field[name].other.document(
                    target=target, minimum=minimum_sample
                ),
            }
            for name in FIELDS
        ],
        "kinds": [
            {
                "kind": kind,
                "label": KINDS.get(kind, kind),
                "confident": kinds[kind].confident.document(target=target, minimum=minimum_sample),
                "not_confident": kinds[kind].other.document(target=target, minimum=minimum_sample),
            }
            for kind in sorted(
                kinds, key=lambda name: (-kinds[name].confident.count, KINDS.get(name, name))
            )
        ],
        "not_measured": [dict(item) for item in NOT_MEASURED],
        "falls_behind": behind,
        "refit": refit,
    }


def _percent(value: object) -> str:
    return "unknown" if value is None else f"{float(str(value)) * 100:.0f} %"


def continue_words(done: int, total: int) -> str:
    """What Continue does after a stop at ``done`` of ``total`` decisions, in plain words."""

    if done <= 0:
        return "Stopped before the first batch. Continue reads the decisions and starts there."
    return (
        f"{done:,} of {total:,} decisions counted. Continue reads the decisions again (a short "
        f"step that starts over), then goes on from decision {done + 1:,}."
    )


def run_report(
    session_factory: SessionFactory,
    settings: UserSettings,
    *,
    model: EvidenceModel,
    now: datetime | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    checkpoint: Mapping[str, Any] | None = None,
    save_checkpoint: Callable[[dict[str, Any]], None] | None = None,
    restart_count: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Make the report under the current settings and store it (``library.accuracy_report.run``).

    A stop before it finished stores nothing. In an operation run each batch's counts are saved
    (``save_checkpoint``), and Continue (``checkpoint``) goes on with the same window and
    settings after the last batch counted: only the reading of the decisions is done again."""

    continuation, note = continuation_of(checkpoint, model=model)
    if note is not None and restart_count is not None:
        restart_count()
    if continuation is not None:
        window_days, threshold_percent, rule = (
            continuation.window_days,
            continuation.threshold_percent,
            continuation.rule,
        )
        # The minimum the run started with (0.8.59): a changed setting applies to the next run.
        minimum_sample = (
            settings.accuracy_report_min_decisions
            if continuation.minimum_sample is None
            else continuation.minimum_sample
        )
        moment: datetime | None = continuation.until
    else:
        window_days, threshold_percent, rule = report_settings(settings)
        minimum_sample = settings.accuracy_report_min_decisions
        moment = now
    measured = _measure(
        session_factory,
        window_days=window_days,
        threshold_percent=threshold_percent,
        rule=rule,
        model=model,
        minimum_sample=minimum_sample,
        now=moment,
        is_cancelled=is_cancelled,
        progress=progress,
        continuation=continuation,
        save_checkpoint=save_checkpoint,
        note=note,
        restart_count=restart_count,
    )
    if measured.report is None:
        words = (
            continue_words(measured.done, measured.total)
            if save_checkpoint is not None
            else "Stopped before it finished: nothing was stored."
        )
        if progress is not None:
            progress(measured.done, measured.total, words)
        return {
            "stored": False,
            "stopped": True,
            "cancelled": True,
            "done": measured.done,
            "total": measured.total,
            "continue_note": words,
        }
    with session_factory.begin() as session:
        AccuracyReportRepository(session).save(measured.report)
    return {
        "stored": True,
        "stopped": False,
        "report": measured.report,
        "continued_from": measured.started_at or None,
        "counted_again": measured.note,
    }


# -- reading the reports ----------------------------------------------------------------------


def latest_report(session_factory: SessionFactory) -> dict[str, Any]:
    """The newest report, whether its refit suggestion still stands, and the model now active
    (``library.accuracy_report.latest``)."""

    with session_factory() as session:
        if not table_exists(session, REPORTS_TABLE):
            return {"report": None, "refit": None, "reports": 0}
        repository = AccuracyReportRepository(session)
        report = repository.latest()
        total = repository.count()
        suggestion = pending_refit(session, report)
        applied = EvidenceModelRepository(session).latest_applied()
    return {
        "report": report,
        "reports": total,
        "refit": suggestion,
        "last_refit": None
        if applied is None
        else {
            "model": applied.name,
            "fitted_on": applied.examples,
            "fitted_at": applied.created_at,
            "status": applied.status,
            "applied_at": applied.applied_at,
            "undone_at": applied.undone_at,
            "operation_id": applied.operation_id,
        },
    }


def history(session_factory: SessionFactory, *, limit: int = 24) -> dict[str, Any]:
    """Each report's confident band, newest first, with its interval
    (``library.accuracy_report.history``)."""

    with session_factory() as session:
        if not table_exists(session, REPORTS_TABLE):
            return {"items": [], "count": 0, "limit": limit}
        rows = AccuracyReportRepository(session).history(limit)
    for row in rows:
        interval = wilson_interval(row["right"], row["count"])
        row["accuracy"] = None if not row["count"] else round(row["right"] / row["count"], 4)
        row["low"] = None if interval is None else round(interval[0], 4)
        row["high"] = None if interval is None else round(interval[1], 4)
        minimum = row["minimum_sample"]
        if type(minimum) is not int or minimum < 1:
            minimum = MINIMUM_SAMPLE
        row["minimum_sample"] = minimum
        row["too_few"] = row["count"] < minimum
    return {"items": rows, "count": len(rows), "limit": limit}


def pending_refit(session: Any, report: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The refit a report suggested while it still stands: the model it measured is still the
    active one and no refit was applied after it. None otherwise."""

    if not report or not (report.get("refit") or {}).get("suggested"):
        return None
    from beatneat.application.evidence_confidence_refit import active_model

    if active_model(session).name != report.get("model"):
        return None
    confident = report.get("confident") or {}
    return {
        "report_id": report.get("id"),
        "created_at": report.get("created_at"),
        "model": report.get("model"),
        "reason": (report.get("refit") or {}).get("reason"),
        "accuracy": confident.get("accuracy"),
        "low": confident.get("low"),
        "high": confident.get("high"),
        "count": confident.get("count"),
        "target": report.get("target"),
        "operation": REFIT_OPERATION,
    }


def read_pending_refit(session_factory: SessionFactory) -> dict[str, Any] | None:
    """The standing refit suggestion of the newest report (Tools' check-up finding)."""

    with session_factory() as session:
        if not table_exists(session, REPORTS_TABLE):
            return None
        return pending_refit(session, AccuracyReportRepository(session).latest())


# -- the schedule ---------------------------------------------------------------------------------


def report_schedule(settings: Any) -> ScheduleSettings:
    """The schedule settings as the monitor reads them: ``accuracy_report_schedule``, the day of
    the month (``accuracy_report_day``, kept in ``day``) and ``accuracy_report_time``."""

    value = str(getattr(settings, "accuracy_report_schedule", "monthly"))
    return ScheduleSettings(
        schedule=value if value in SCHEDULES else "off",
        day=str(getattr(settings, "accuracy_report_day", RUN_DAY)),
        time=str(getattr(settings, "accuracy_report_time", RUN_TIME)),
    )


def month_day(settings: ScheduleSettings) -> int:
    """The day of the month a schedule names (1-28; the default for anything else)."""

    try:
        day = int(settings.day)
    except ValueError:
        return RUN_DAY
    return day if 1 <= day <= 28 else RUN_DAY


def latest_month_slot(settings: ScheduleSettings, now: datetime) -> datetime:
    """The newest scheduled time at or before ``now``: the chosen day of a month at the chosen
    time."""

    hour, minute = settings.clock()
    day = month_day(settings)
    slot = now.replace(day=day, hour=hour, minute=minute, second=0, microsecond=0)
    if slot <= now:
        return slot
    previous = now.replace(day=1) - timedelta(days=1)
    return previous.replace(day=day, hour=hour, minute=minute, second=0, microsecond=0)


def next_month_slot(settings: ScheduleSettings, now: datetime) -> datetime:
    latest = latest_month_slot(settings, now)
    return (latest.replace(day=1) + timedelta(days=32)).replace(day=month_day(settings))


def decide_monthly(
    settings: ScheduleSettings,
    last_handled: datetime | None,
    now: datetime,
    *,
    started_at: datetime | None = None,
) -> Decision:
    """Whether the monthly report is due (the schedule's monitor asks once a minute).

    A month's report is due from its time on, until it is handled. A month the server missed
    (it was not running on the first) runs soon after it starts, since the report is read-only
    and cheap; a new install starts with the next month (its current month is the baseline)."""

    if settings.schedule != "monthly":
        return Decision(False, None, None, "off")
    latest = latest_month_slot(settings, now)
    following = next_month_slot(settings, now)
    if last_handled is not None and last_handled.replace(tzinfo=None) >= latest.replace(
        tzinfo=None
    ):
        return Decision(False, None, following, "waiting")
    late = now - latest
    if last_handled is None and late > GRACE:
        return Decision(False, latest, following, "baseline", skip=True)
    if late <= GRACE:
        return Decision(True, latest, following, "scheduled")
    if started_at is not None and now - started_at < START_DELAY:
        return Decision(False, None, started_at + START_DELAY, "after_start_delay")
    return Decision(True, latest, following, "missed_after_start")


def ordinal(day: int) -> str:
    """1st, 2nd, 3rd, 4th, ... 21st, 22nd, 23rd, 28th."""

    suffix = "th" if 10 <= day % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{day}{suffix}"


def describe_schedule(settings: Any) -> str:
    """The schedule in words ("Monthly, on the 1st at 04:00", "Off")."""

    schedule = report_schedule(settings)
    if schedule.schedule == "off":
        return "Off"
    return f"Monthly, on the {ordinal(month_day(schedule))} at {schedule.time}"


def schedule_document(
    settings: Any, last_handled: datetime | None, now: datetime
) -> dict[str, Any]:
    schedule = report_schedule(settings)
    decision = decide_monthly(schedule, last_handled, now)
    return {
        "schedule": schedule.schedule,
        "described": describe_schedule(settings),
        "next_report_at": None if decision.next_at is None else decision.next_at.isoformat(),
        "runs_in": "the API server (beatneat automation api)",
    }


def default_target() -> float:
    """The target precision with the default confidence threshold (the calibration's own)."""

    return CONFIDENT


__all__ = [
    "CHECKPOINT_VERSION",
    "FIELDS",
    "FIELD_LABELS",
    "MINIMUM_SAMPLE",
    "NOT_MEASURED",
    "OPERATION",
    "REFIT_OPERATION",
    "RULES",
    "SCHEDULES",
    "STATE_FILE_NAME",
    "STATUS_WORDS",
    "Continuation",
    "Tally",
    "build_report",
    "continuation_of",
    "continue_words",
    "decide_monthly",
    "describe_schedule",
    "falls_behind",
    "field_rights",
    "history",
    "latest_month_slot",
    "latest_report",
    "month_day",
    "next_month_slot",
    "ordinal",
    "pending_refit",
    "read_pending_refit",
    "report_schedule",
    "report_settings",
    "run_report",
    "schedule_document",
    "status_of",
    "stored_moment",
    "wilson_interval",
]
