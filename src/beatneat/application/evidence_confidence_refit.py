"""Refit the evidence confidence on review decisions: preview, confirmed apply and Undo.

The accuracy report (``application/accuracy_report``) suggests a refit when the confident band
falls behind its target; it never refits by itself. This module is the refit, built from the
existing tools: the decided proposals and the fit of the evaluation harness
(``application/accuracy_truth``: ``evidence_examples`` and ``fit_evidence``, the same procedure
that made the shipped model) and the stored values' refresh
(``application/evidence_confidence_refresh``).

* **Preview** (``library.evidence_confidence.refit.preview``): every decided proposal with a
  known answer becomes an example (at least :data:`MINIMUM_EXAMPLES`); a new model is fitted on
  them, and the preview shows held-out measures before and after: the active model on the
  decided proposals, and the new model cross-validated (each proposal scored by a model fitted
  without it), per field (song, album, date): how well it ranks right above wrong (AUC), its
  calibration error, the share it calls confident and how often those were right, with a 95 %
  interval. The fitted model waits in ``evidence_confidence_models`` (one preview at a time,
  for :data:`PREVIEW_LIFETIME`). Long: an operation run with Pause, Stop and Continue.
  **Continue** (0.8.59) goes on after the last finished fit: every fit (its weights and
  calibration) is saved in the run's checkpoint as it is made. Continue reads the decided
  proposals again (the one short step that starts over; only the decisions made by the time
  the preview first started), checks they are the same as before, and fits only the models
  not fitted yet, so the preview is the same as one that never stopped. When the decided
  proposals changed in between, it fits every model again and its progress says why.
* **Apply** (``.refit.execute``): needs the preview's ``confirmation_id`` and refuses when the
  active model changed since the preview. The new model becomes the one research uses for new
  proposals; the stored values follow with ``library.evidence_confidence.refresh`` (the result
  says how many candidates it selects).
* **Undo** (``.refit.undo``): the model active before the apply (the shipped model when there
  was none) is active again; the refresh brings the stored values back.

Each result also describes its models in facts a person can read (``model_facts``,
``current_model_facts``): how many decisions a model was fitted on, when, and whether it is the
shipped one. No client shows a model's internal name.

Nothing here reads or writes a media file: the models and the stored confidence live in the
database. Applying changes what Full Auto may write under ``research_confidence_routing`` =
``calibrated`` (confident fields), which is why it needs an explicit confirmation.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final
from uuid import uuid4

from beatneat.application.accuracy_report import wilson_interval
from beatneat.application.accuracy_truth import (
    EVIDENCE_FIELDS,
    EvidenceExample,
    FitStopped,
    Rows,
    SessionRows,
    decided_proposals,
    decision_bound,
    evidence_examples,
    fit_evidence,
    fit_steps,
    judged,
)
from beatneat.application.evidence_confidence import (
    EvidenceModel,
    default_model,
    evidence_confidence,
)
from beatneat.db.accuracy_report_repository import EvidenceModelRepository

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from beatneat.db.engine import SessionFactory

MINIMUM_EXAMPLES: Final = 500
FOLDS: Final = 5
PREVIEW_LIFETIME: Final = timedelta(days=7)
PREVIEW: Final = "library.evidence_confidence.refit.preview"
EXECUTE: Final = "library.evidence_confidence.refit.execute"
UNDO: Final = "library.evidence_confidence.refit.undo"
REFRESH: Final = "library.evidence_confidence.refresh"
_ID: Final = re.compile(r"^[0-9a-f]{32}$")
# 0.8.59: the version of the fits a preview run saves (Continue), and a saved fit's name.
CHECKPOINT_VERSION: Final = 1
_FIT_KEY: Final = re.compile(r"^(all|\d+):(song|album|date)$")
# The stored models already read, by row id and name (a row's numbers never change).
_MODELS: dict[tuple[str, str], EvidenceModel] = {}


def active_model(session: Session) -> EvidenceModel:
    """The model research uses now: the active refitted one, else the shipped model (also on a
    database from before the refit's tables)."""

    repository = EvidenceModelRepository(session)
    if not repository.available():
        return default_model()
    identity = repository.active_identity()
    if identity is None:
        return default_model()
    model = _MODELS.get(identity)
    if model is None:
        stored = repository.get(identity[0])
        if stored is None:
            return default_model()
        model = EvidenceModel.from_document(stored.document)
        if len(_MODELS) >= 16:
            _MODELS.clear()
        _MODELS[identity] = model
    return model


def model_facts(*, decisions: int, fitted_at: str | None, shipped: bool) -> dict[str, Any]:
    """A model as a person reads it: the decisions it was fitted on, when (None for the shipped
    model, fitted before release) and whether it is the model BeatNeat ships."""

    return {"decisions": int(decisions), "fitted_at": fitted_at, "shipped": shipped}


def active_model_facts(session: Session) -> dict[str, Any]:
    """:func:`model_facts` of the model research uses now."""

    repository = EvidenceModelRepository(session)
    stored = repository.active() if repository.available() else None
    if stored is None:
        return model_facts(decisions=default_model().fitted_on, fitted_at=None, shipped=True)
    return model_facts(decisions=stored.examples, fitted_at=stored.created_at, shipped=False)


def active_model_of(session_factory: SessionFactory) -> EvidenceModel:
    with session_factory() as session:
        return active_model(session)


def decided_rows(connection: Rows, *, until: str | None = None) -> list[dict[str, Any]]:
    """Every decided proposal as the rows :func:`~accuracy_truth.evidence_examples` reads
    (``until``: only the decisions made by then, a stored time)."""

    decided = decided_proposals(connection, until=until)
    rows: list[dict[str, Any]] = []
    for (_record, _candidate), event in sorted(
        decided.events.items(), key=lambda pair: (pair[0][0], str(pair[0][1]))
    ):
        run_id = event.get("run_id")
        lead = None if run_id is None else decided.leads.get(str(run_id))
        if lead is None:
            continue
        verdict, truth = judged(lead, event)
        rows.append(
            {
                "candidate_id": lead.candidate_id,
                "verdict": verdict,
                "truth": truth,
                "baseline": lead.values(),
            }
        )
    return rows


def _confident_measure(count: int, right: int, size: int) -> dict[str, Any]:
    interval = wilson_interval(right, count)
    return {
        "count": count,
        "right": right,
        "share": round(count / size, 4) if size else None,
        "precision": round(right / count, 4) if count else None,
        "low": None if interval is None else round(interval[0], 4),
        "high": None if interval is None else round(interval[1], 4),
    }


def model_measures(examples: Sequence[EvidenceExample], model: EvidenceModel) -> dict[str, Any]:
    """A model's measures on the decided proposals, per field (the preview's "before")."""

    from beatneat.application import evidence_confidence_fit as fit

    results = [evidence_confidence(example.facts, model) for example in examples]
    out: dict[str, Any] = {"model": model.name, "examples": len(examples)}
    for name in EVIDENCE_FIELDS:
        pairs = [
            (result.values[name], example.labels[name])
            for result, example in zip(results, examples, strict=True)
        ]
        chosen = [
            example.labels[name]
            for result, example in zip(results, examples, strict=True)
            if result.confident.get(name)
        ]
        out[name] = {
            "auc": fit.auc(pairs),
            "calibration_error": fit.expected_calibration_error(pairs),
            "confident": _confident_measure(len(chosen), sum(chosen), len(examples)),
        }
    return out


def _after_measures(report: Mapping[str, Any], name: str) -> dict[str, Any]:
    evaluation = (report.get("evaluation") or {}).get("all") or {}
    out: dict[str, Any] = {"model": name, "examples": int(evaluation.get("examples") or 0)}
    size = out["examples"]
    for field_name in EVIDENCE_FIELDS:
        measured = evaluation.get(field_name) or {}
        confident = measured.get("confident") or {}
        count = int(confident.get("count") or 0)
        precision = confident.get("precision")
        right = 0 if precision is None else round(float(precision) * count)
        out[field_name] = {
            "auc": measured.get("auc"),
            "calibration_error": measured.get("ece"),
            "confident": _confident_measure(count, right, size),
        }
    return out


def _now(now: datetime | None) -> datetime:
    return (now or datetime.now(UTC)).astimezone(UTC)


# -- the checkpoint: the fits a stopped preview made (0.8.59) -----------------------------------

type Fits = dict[str, tuple[dict[str, float], list[tuple[float, float, float]]]]

UNREADABLE_CHECKPOINT: Final = (
    "The saved fits could not be read, so Continue fits every model again."
)
DECISIONS_CHANGED: Final = (
    "Your decided proposals changed while the preview was stopped, so Continue fits every "
    "model again on them."
)


def examples_digest(examples: Sequence[EvidenceExample]) -> str:
    """What the fits depend on, as one SHA-256: each example's inputs, labels and score."""

    from beatneat.application.evidence_confidence import features, kinds_by_field

    hasher = hashlib.sha256()
    for example in examples:
        supports = kinds_by_field(example.facts)[0]
        hasher.update(
            json.dumps(
                [
                    sorted(features(example.facts).items()),
                    [example.labels[name] for name in EVIDENCE_FIELDS],
                    {name: len(kinds) for name, kinds in sorted(supports.items())},
                    example.score,
                ],
                separators=(",", ":"),
                sort_keys=True,
            ).encode("utf-8")
        )
        hasher.update(b"\n")
    return hasher.hexdigest()


@dataclass(slots=True)
class SavedFits:
    """A stopped preview's position: the decisions it read (up to the stored time ``bound``,
    see ``decision_bound``) and its fits."""

    bound: str
    folds: int
    examples: int
    digest: str
    fits: Fits = field(default_factory=dict)
    # The minimum number of decided proposals it started with (0.8.59,
    # confidence_refit_min_examples); None for a checkpoint saved before it was a setting.
    minimum: int | None = None


def _fits_of(value: object) -> Fits:
    if not isinstance(value, Mapping):
        raise ValueError("The saved fits are a JSON object.")
    fits: Fits = {}
    for key, fit in value.items():
        if not isinstance(fit, Mapping) or _FIT_KEY.match(str(key)) is None:
            raise ValueError("A saved fit has no valid name.")
        weights = fit.get("weights")
        blocks = fit.get("blocks")
        if not isinstance(weights, Mapping) or not isinstance(blocks, list):
            raise ValueError("A saved fit is incomplete.")
        fits[str(key)] = (
            {str(name): float(number) for name, number in weights.items()},
            [(float(low), float(high), float(level)) for low, high, level in blocks],
        )
    return fits


def saved_fits(
    checkpoint: Mapping[str, Any] | None, *, folds: int
) -> tuple[SavedFits | None, str | None]:
    """The fits a stopped preview saved (``checkpoint``), or None and why they cannot be used."""

    if checkpoint is None:
        return None, None
    try:
        if checkpoint.get("v") != CHECKPOINT_VERSION or checkpoint.get("operation") != PREVIEW:
            raise ValueError("Another kind of checkpoint.")
        bound = str(checkpoint["bound"])
        digest = str(checkpoint["digest"])
        if not 19 <= len(bound) <= 40 or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
            raise ValueError("The saved decisions are not named.")
        saved_minimum = checkpoint.get("minimum")
        saved = SavedFits(
            bound=bound,
            folds=int(checkpoint["folds"]),
            examples=int(checkpoint["examples"]),
            digest=digest,
            fits=_fits_of(checkpoint.get("fits") or {}),
            minimum=None if saved_minimum is None else int(saved_minimum),
        )
        if saved.minimum is not None and saved.minimum < 1:
            raise ValueError("The saved minimum is out of range.")
    except (KeyError, TypeError, ValueError):
        return None, UNREADABLE_CHECKPOINT
    if saved.folds != folds:
        return None, UNREADABLE_CHECKPOINT
    return saved, None


def _checkpoint(saved: SavedFits) -> dict[str, Any]:
    return {
        "v": CHECKPOINT_VERSION,
        "operation": PREVIEW,
        "bound": saved.bound,
        "folds": saved.folds,
        "examples": saved.examples,
        "digest": saved.digest,
        "minimum": saved.minimum,
        "fits": {
            key: {"weights": weights, "blocks": [list(block) for block in blocks]}
            for key, (weights, blocks) in saved.fits.items()
        },
    }


def continue_words(done: int, total: int) -> str:
    """What Continue does after a stop with ``done`` of ``total`` fits made, in plain words."""

    if done <= 0:
        return "Stopped before the first fit. Continue reads your decisions and starts fitting."
    return (
        f"{done:,} of {total:,} fits done. Continue reads your decided proposals again (a short "
        f"step that starts over), then goes on with fit {done + 1:,}."
    )


def preview(
    session_factory: SessionFactory,
    *,
    folds: int = FOLDS,
    minimum: int | None = None,
    now: datetime | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    checkpoint: Mapping[str, Any] | None = None,
    save_checkpoint: Callable[[dict[str, Any]], None] | None = None,
    restart_count: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Fit a new model on every decided proposal and store it as the waiting preview (see the
    module). ``minimum`` is the saved refit minimum (``confidence_refit_min_examples``), or
    :data:`MINIMUM_EXAMPLES` by default.

    In an operation run the decisions it reads and the minimum it started with are saved
    before the first fit, and every fit made after it (``save_checkpoint``); Continue
    (``checkpoint``) reads the same decisions again (those made by the time it first started),
    keeps that minimum and fits only the models not fitted yet."""

    needed = MINIMUM_EXAMPLES if minimum is None else minimum
    fits_total = fit_steps(folds)
    steps = fits_total + 1
    saved, note = saved_fits(checkpoint, folds=folds)
    if note is not None and restart_count is not None:
        restart_count()
    if saved is not None and saved.minimum is not None:
        # 0.8.59: the minimum the run started with; a changed setting applies to the next run.
        needed = saved.minimum
    moment = _now(now)
    already = 0 if saved is None else len(saved.fits)
    if progress is not None:
        if already:
            progress(
                already,
                steps,
                "Reading your decided proposals again (this short step starts over), then "
                f"going on with fit {already + 1:,} of {fits_total:,}",
            )
        else:
            progress(0, steps, note or "Reading the decided proposals")
    with session_factory() as session:
        connection = SessionRows(session)
        bound = decision_bound(connection, moment) if saved is None else saved.bound
        examples = evidence_examples(connection, decided_rows(connection, until=bound))
        current = active_model(session)
        current_facts = active_model_facts(session)
        identity = EvidenceModelRepository(session).active_identity()
    if len(examples) < max(2, needed):
        raise ValueError(
            f"A refit needs at least {max(2, needed):,} decided proposals with a known answer; "
            f"{len(examples):,} are recorded. Keep deciding in Review and preview it later."
        )
    digest = examples_digest(examples)
    if saved is not None and (saved.digest != digest or saved.examples != len(examples)):
        saved, note = None, DECISIONS_CHANGED
        if restart_count is not None:
            restart_count()
    already = 0 if saved is None else len(saved.fits)
    position = saved or SavedFits(
        bound=bound, folds=folds, examples=len(examples), digest=digest, minimum=needed
    )
    if position.minimum is None:
        position.minimum = needed
    if save_checkpoint is not None and not position.fits:
        # The decisions it reads and its minimum, before the first fit (0.8.59).
        save_checkpoint(_checkpoint(position))

    def stopped() -> dict[str, Any]:
        done = len(position.fits)
        words = (
            continue_words(done, fits_total)
            if save_checkpoint is not None
            else "Stopped before it finished: nothing was stored."
        )
        if progress is not None:
            progress(1 + done, steps, words)
        return {
            "stopped": True,
            "cancelled": True,
            "stored": False,
            "fits_done": done,
            "fits_total": fits_total,
            "continue_note": words,
        }

    if is_cancelled is not None and is_cancelled():
        return stopped()
    if progress is not None:
        if position.fits:
            progress(
                1 + len(position.fits),
                steps,
                f"Going on with fit {len(position.fits) + 1:,} of {fits_total:,}",
            )
        else:
            progress(1, steps, note or f"Fitting on {len(examples):,} decided proposals")

    def fitted(done: int, total: int, message: str) -> None:
        if progress is not None:
            progress(1 + done, 1 + total, message)

    def made(key: str, weights: dict[str, float], blocks: list[tuple[float, float, float]]) -> None:
        position.fits[key] = (weights, blocks)
        if save_checkpoint is not None:
            save_checkpoint(_checkpoint(position))

    try:
        report, model = fit_evidence(
            examples,
            folds=folds,
            baseline_model=current,
            progress=fitted,
            is_cancelled=is_cancelled,
            fitted=dict(position.fits),
            on_fit=made,
        )
    except FitStopped:
        return stopped()
    before = model_measures(examples, current)
    after = _after_measures(report, model.name)
    preview_id = uuid4().hex
    metrics = {
        "before": before,
        "after": after,
        "folds": int(report.get("validation_folds") or folds),
        "examples": len(examples),
    }
    with session_factory.begin() as session:
        EvidenceModelRepository(session).save_preview(
            model_id=preview_id,
            name=model.name,
            based_on=current.name,
            previous_id=None if identity is None else identity[0],
            examples=len(examples),
            document=model.document(),
            metrics=metrics,
            created_at=moment.isoformat(),
        )
    return {
        "stored": True,
        "stopped": False,
        "preview_id": preview_id,
        "confirmation_id": preview_id,
        "model": model.name,
        "current_model": current.name,
        "model_facts": model_facts(
            decisions=len(examples), fitted_at=moment.isoformat(), shipped=False
        ),
        "current_model_facts": current_facts,
        "examples": len(examples),
        "folds": metrics["folds"],
        "before": before,
        "after": after,
        "improves": improves(before, after),
        "expires_at": (moment + PREVIEW_LIFETIME).isoformat(),
        "continued_from_fit": already or None,
        "fitted_again": note,
    }


def improves(before: Mapping[str, Any], after: Mapping[str, Any]) -> bool:
    """Whether the new model is at least as good where it matters: the whole proposal's
    confident precision (the date field), or more proposals certified at no lower precision."""

    old = (before.get("date") or {}).get("confident") or {}
    new = (after.get("date") or {}).get("confident") or {}
    old_precision, new_precision = old.get("precision"), new.get("precision")
    if new_precision is None:
        return False
    if old_precision is None:
        return True
    if float(new_precision) > float(old_precision):
        return True
    return float(new_precision) == float(old_precision) and int(new.get("count") or 0) > int(
        old.get("count") or 0
    )


def _checked_id(value: str, label: str) -> str:
    if not isinstance(value, str) or _ID.match(value) is None:
        raise ValueError(f"{label} must be the 32-character id the {label.split()[0]} returned.")
    return value


def _refresh_count(session: Session, model: EvidenceModel) -> int:
    from beatneat.application import evidence_confidence_refresh

    return evidence_confidence_refresh.count(session, all_current=False, model=model)


def execute(
    session_factory: SessionFactory, *, confirmation_id: str, now: datetime | None = None
) -> dict[str, Any]:
    """Make the previewed model the active one (``library.evidence_confidence.refit.execute``)."""

    preview_id = _checked_id(confirmation_id, "confirmation_id")
    moment = _now(now)
    with session_factory.begin() as session:
        repository = EvidenceModelRepository(session)
        if not repository.available():
            raise ValueError("This database has no refit tables yet: start the app once.")
        stored = repository.get(preview_id)
        if stored is None or stored.status != "previewed":
            raise ValueError(
                "That refit preview is no longer waiting to be applied. Preview the refit again."
            )
        created = datetime.fromisoformat(stored.created_at)
        if moment - created > PREVIEW_LIFETIME:
            raise ValueError("That refit preview is more than 7 days old. Preview it again.")
        current = active_model(session)
        identity = repository.active_identity()
        if current.name != stored.based_on or (None if identity is None else identity[0]) != (
            stored.previous_id
        ):
            raise ValueError(
                "The confidence model changed since the preview. Preview the refit again."
            )
        operation_id = uuid4().hex
        repository.activate(stored.id, operation_id=operation_id, applied_at=moment.isoformat())
        model = active_model(session)
        selected = _refresh_count(session, model)
    return {
        "operation_id": operation_id,
        "model": model.name,
        "previous_model": stored.based_on,
        "model_facts": model_facts(
            decisions=stored.examples, fitted_at=stored.created_at, shipped=False
        ),
        "examples": stored.examples,
        "applied_at": moment.isoformat(),
        "refresh": {"operation": REFRESH, "selected": selected},
        "undo": {"operation": UNDO, "operation_id": operation_id},
    }


def undo(
    session_factory: SessionFactory, *, operation_id: str, now: datetime | None = None
) -> dict[str, Any]:
    """Make the model active before an apply the active one again
    (``library.evidence_confidence.refit.undo``)."""

    checked = _checked_id(operation_id, "operation_id")
    moment = _now(now)
    with session_factory.begin() as session:
        repository = EvidenceModelRepository(session)
        if not repository.available():
            raise ValueError("This database has no refit tables yet: start the app once.")
        stored = repository.by_operation(checked)
        if stored is None:
            raise ValueError("No refit was applied with that operation id.")
        if stored.status == "undone":
            raise ValueError("That refit was already undone.")
        if stored.status != "active":
            raise ValueError("A later refit replaced this one: undo the later refit first.")
        repository.undo(stored, undone_at=moment.isoformat())
        model = active_model(session)
        facts = active_model_facts(session)
        selected = _refresh_count(session, model)
    return {
        "operation_id": checked,
        "undone": True,
        "undone_model": stored.name,
        "model": model.name,
        "model_facts": facts,
        "undone_at": moment.isoformat(),
        "refresh": {"operation": REFRESH, "selected": selected},
    }


__all__ = [
    "CHECKPOINT_VERSION",
    "EXECUTE",
    "FOLDS",
    "MINIMUM_EXAMPLES",
    "PREVIEW",
    "PREVIEW_LIFETIME",
    "UNDO",
    "active_model",
    "active_model_facts",
    "active_model_of",
    "continue_words",
    "decided_rows",
    "examples_digest",
    "execute",
    "improves",
    "model_facts",
    "model_measures",
    "preview",
    "saved_fits",
    "undo",
]
