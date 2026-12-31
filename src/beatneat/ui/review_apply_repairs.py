"""The desktop side of repairing an approved damaged file before Apply (0.8.61, repair-on-apply).

Review's own Apply (one track, Bulk Apply and the Apply bar's batch) plans the repairs in its
preflight and runs them in its write's worker, through the same module the automation interfaces
use (``automation/apply_repairs.py``). This module holds what the window needs around it:

* :func:`plan_repairs`: one batched database read finds the approved files whose stored audit
  found damage; only for those is an automation service made and the file read to plan the
  repairs, so an undamaged Apply reads nothing more than before.
* The confirmation's words: one "Repair first" row per repair step before the tag changes
  (:func:`repair_rows`), the steps under "How this is done" (:func:`repair_steps`) and the
  summary's sentence (:func:`repair_sentence`).
* :func:`repair_job`: the batch's repair phase as a job of the activity strip, with progress,
  Pause, Continue and Cancel. Pause holds at the next file boundary; Continue goes on with the
  files already confirmed and never confirms anything new. Cancel (it asks first) ends the
  repairs at the next file boundary and writes no tags: a file whose repair was under way is
  put back, and the files repaired before it stay repaired, each with its Undo.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from beatneat.automation.apply_repairs import (
    DamagePlan,
    DoneRepair,
    RepairStep,
    stored_damage,
)
from beatneat.db.inventory_scope import normalize_path
from beatneat.domain.apply_damage import CONVERT_FIRST, REPAIR_ORDER, STEP_LABELS
from beatneat.ui.window_jobs import JobControls, WindowJob
from beatneat.ui.write_confirmation import ChangeRow

if TYPE_CHECKING:
    from PySide6.QtCore import QObject

REPAIR_FIELD: Final = "Repair first"
STEP_REPAIRING: Final = "Repairing damaged files first…"


def plan_repairs(
    session_factory: Any, service_factory: Callable[[], Any], paths: Sequence[Path]
) -> dict[str, DamagePlan]:
    """Each approved file's repair plan or skip, by normalized path (undamaged files are left
    out; the service is made only when the stored audit found damage, or (0.8.63) when When an
    approved file is MPEG Layer II under .mp3 is set to Convert it first and an .mp3 file is
    among them, so it can be read for Layer II audio)."""

    if not stored_damage(session_factory, paths) and not _layer_ii_wanted(session_factory, paths):
        return {}
    from beatneat.automation.apply_repairs import plan_paths

    service = service_factory()
    try:
        return plan_paths(service, list(paths))
    finally:
        close = getattr(service, "close", None)
        if callable(close):
            close()


def _layer_ii_wanted(session_factory: Any, paths: Sequence[Path]) -> bool:
    """0.8.63: Convert it first is saved and an .mp3 file is approved (one settings read)."""

    if not any(Path(path).suffix.casefold() == ".mp3" for path in paths):
        return False
    from beatneat.db.settings_repository import UserSettingsRepository

    with session_factory() as session:
        settings = UserSettingsRepository(session).load()
    return str(getattr(settings, "approved_layer_ii_handling", "leave_out")) == CONVERT_FIRST


def plan_for(plans: dict[str, DamagePlan], path: Path) -> DamagePlan | None:
    return plans.get(normalize_path(path))


def plans_from_preview(preview: Mapping[str, Any]) -> tuple[DamagePlan, ...]:
    """The repair steps of an automation server's Apply preview (``repairs``: one document for
    one track, a list for a batch), for the same confirmation rows (read-only, for display)."""

    raw = preview.get("repairs")
    documents = [raw] if isinstance(raw, Mapping) else raw if isinstance(raw, list) else []
    plans: list[DamagePlan] = []
    for document in documents:
        if not isinstance(document, Mapping) or not document.get("steps"):
            continue
        steps = tuple(
            RepairStep(kind, str(step.get("text")), dict(step.get("plan") or {}))
            for step in document["steps"]
            if isinstance(step, Mapping)
            for kind in REPAIR_ORDER
            if step.get("kind") == kind
        )
        plans.append(
            DamagePlan(
                path=Path(str(document.get("path"))),
                findings=tuple(str(text) for text in document.get("findings") or ()),
                codes=(),
                steps=steps,
            )
        )
    return tuple(plans)


def repair_rows(
    plans: Iterable[DamagePlan | None], *, named: bool = False
) -> tuple[ChangeRow, ...]:
    """One row per repair step, before the tag changes: the damage now, the repair after."""

    rows: list[ChangeRow] = []
    for plan in plans:
        if plan is None:
            continue
        damage = " ".join(plan.findings) or "Damaged"
        for step in plan.steps:
            # 0.8.63: a Layer II conversion is "Convert first (lossy)", no repair.
            field = STEP_LABELS.get(step.kind, REPAIR_FIELD)
            rows.append(
                ChangeRow(
                    plan.path.name if named else "",
                    field,
                    damage,
                    step.text,
                    # The row's complete text (the plain text and screen readers read it).
                    tooltip=f"{field}: {step.text}. Now: {damage} ({plan.path})",
                    file=str(plan.path),
                )
            )
    return tuple(rows)


def _split(plans: Iterable[DamagePlan | None]) -> tuple[list[DamagePlan], list[DamagePlan]]:
    """The planned files: those repaired first, and (0.8.63) those converted first."""

    planned = [plan for plan in plans if plan is not None and plan.steps]
    converted = [plan for plan in planned if _converts(plan)]
    return [plan for plan in planned if not _converts(plan)], converted


def _converts(plan: DamagePlan) -> bool:
    return any(step.kind == "mp2_conversion" for step in plan.steps)


def repair_steps(plans: Iterable[DamagePlan | None]) -> tuple[str, ...]:
    """The repair part of "How this is done", before the write's own steps."""

    repaired, converted = _split(plans)
    lines: list[str] = []
    if repaired:
        count = len(repaired)
        files = "the file" if count == 1 else f"each of the {count:,} damaged files"
        lines += [
            f"Repair {files} first, one repair at a time, each through its own verified backup, "
            "check and Undo in Activity.",
            "Audit each repaired file again; write its tags only when the audit passes. A repair "
            "that fails, or an audit that still finds damage, puts the file back as it was and "
            "leaves it out.",
        ]
    if converted:
        count = len(converted)
        files = (
            "the MPEG Layer II file" if count == 1 else f"each of the {count:,} MPEG Layer II files"
        )
        lines += [
            f"Convert {files} to a real MP3 first. This is a lossy re-encode; the tags and "
            "cover are copied, the original goes to the recovery folder, and the conversion has "
            "its own Undo in Activity.",
            "Audit each converted file again; write its tags only when the audit passes. A "
            "conversion that fails leaves the file as it was and leaves it out.",
        ]
    return tuple(lines)


def repair_sentence(plans: Iterable[DamagePlan | None]) -> str:
    repaired, converted = _split(plans)
    parts: list[str] = []
    if repaired:
        steps = sum(len(plan.steps) for plan in repaired)
        parts.append(
            f"{steps} repair of the damaged file"
            if len(repaired) == 1
            else f"{steps:,} repairs of {len(repaired):,} damaged files"
        )
    if converted:
        parts.append(
            "the conversion of the MPEG Layer II file"
            if len(converted) == 1
            else f"the conversion of {len(converted):,} MPEG Layer II files"
        )
    if not parts:
        return ""
    single = len(repaired) + len(converted) == 1
    return f" First, {' and '.join(parts)}, then {'its' if single else 'the'} tags."


def done_note(repairs: Sequence[DoneRepair]) -> str:
    """The completion status's words for the repairs an Apply ran first."""

    if not repairs:
        return ""
    files = len({normalize_path(repair.path) for repair in repairs})
    return (
        " · repaired the damaged file first"
        if files == 1
        else f" · repaired {files:,} damaged files first"
    )


def repair_job(parent: QObject) -> WindowJob[QObject]:
    """The repair phase of a batch Apply, on the activity strip (see the module)."""

    del parent
    return WindowJob(
        "apply_repairs",
        label="Repairing damaged files before Apply",
        controls=JobControls(
            pause=True,
            stop=True,
            pause_note="Pause at the next file boundary; the repairs done so far stay.",
            stop_note=(
                "Cancel at the next file boundary: no tags are written, a file whose repair was "
                "under way is put back, and the files repaired so far stay repaired, each with "
                "its Undo."
            ),
            continue_note=(
                "Go on with the next file you confirmed. Continue never confirms anything new; "
                "after a Cancel, Apply again for a new preview."
            ),
        ),
    )


__all__ = [
    "REPAIR_FIELD",
    "STEP_REPAIRING",
    "done_note",
    "plan_for",
    "plan_repairs",
    "plans_from_preview",
    "repair_job",
    "repair_rows",
    "repair_sentence",
    "repair_steps",
]
