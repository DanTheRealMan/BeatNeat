"""The refit preview: compare the confidence model before and after, then apply or undo it.

Opened from Analytics > Accuracy or from the Tools check-up's finding when the accuracy report
suggests a refit. The preview (``library.evidence_confidence.refit.preview``) runs as an
operation run with Pause, Continue and Cancel and shows, per field, how well each model ranks
right above wrong, its calibration error and how often the proposals it calls confident were
right, with 95 % intervals: the active model on your decided proposals, the new one held out.
**Apply refit…** asks for an explicit confirmation and then works the stored confidence out
again with the new model (``library.evidence_confidence.refresh``); **Undo refit…** brings the
previous model back the same way. A read-only window runs all of it through the automation
server. No file is ever changed, so both confirmations are of the ``change`` kind: the normal
accent, never the amber of a file write.

A model is named by what a person can check (``model_text``): when it was fitted and on how many
decisions, or that it came with BeatNeat. Its internal name is never shown.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any, Final

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.messages import display_date, display_number, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.accuracy_report_panel import interval_text, percent
from beatneat.ui.action_availability import set_action_blocker
from beatneat.ui.activity_jobs import job_progress
from beatneat.ui.charts import prepare_table
from beatneat.ui.operation_run_job import OperationCall, OperationRunJob
from beatneat.ui.table_widgets import fit_table_contents, remember_table_layout
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

EXECUTE: Final = "library.evidence_confidence.refit.execute"
UNDO: Final = "library.evidence_confidence.refit.undo"
_FIELDS: Final = {
    "song": words.REFIT_SONG,
    "album": words.ANALYTICS_LABEL_ALBUM,
    "date": words.REFIT_DATE,
}
FIELD_NAMES: Final = {key: label.text for key, label in _FIELDS.items()}
EYEBROW: Final = words.REFIT_EYEBROW.text
_COLUMNS: Final = (words.ACCURACY_FIELD, words.REFIT_MEASURE, words.REFIT_NOW, words.REFIT_AFTER)
_NOTICES: Final = {
    notice.text: notice
    for notice in (words.REFIT_READING, words.REFIT_CHECKPOINT, words.REFIT_CHANGED)
}


def _job_line(job: OperationRunJob) -> str:
    """Localize known refit progress without altering the job or its recorded message."""
    if not viewing_draft() or job.error:
        return job.line()
    unit = {"fits": words.REFIT_FITS, "candidates": words.REFIT_CANDIDATES}.get(job.job.unit)
    if unit is None:
        return job.line()
    line = (
        job_progress(job.job.progress, unit(), job.job.shown_state(), None)
        or words.REFIT_STARTING()
    )
    progress = job.run.get("progress") or {}
    detail = progress.get("message")
    if not detail:
        return line
    done, total = progress.get("done"), progress.get("total")
    notice = _NOTICES.get(str(detail))
    display = notice() if notice is not None else detail
    if type(total) is int and total >= 0:
        if detail == f"Working out the evidence confidence of {total:,} candidates":
            display = words.REFIT_BEGIN_REFRESH(total=total)
        elif type(done) is int and 0 <= done <= total:
            if detail == f"Worked out {done:,} of {total:,} candidates":
                display = words.REFIT_REFRESH_PROGRESS(done=done, total=total)
            # The preview's first step reads decisions. The rest are model fits.
            elif done and detail == f"Fitted {done - 1:,} of {total - 1:,} models":
                display = words.REFIT_FITTED_PROGRESS(done=done - 1, total=total - 1)
    return f"{display} · {line}"


def _date(value: object) -> str:
    try:
        moment = datetime.fromisoformat(str(value)).astimezone()
    except (TypeError, ValueError):
        return ""
    if viewing_draft():
        return display_date(moment.date())
    return f"{moment.day} {moment:%b %Y}"


def model_text(facts: object, fallback: str | None = None) -> str:
    """A model in plain words, from a result's ``model_facts``: "the model fitted on 3 Dec 2026
    from 2,500 decisions", or "the model that came with BeatNeat". ``fallback`` when the
    result has no facts (an older server); never the model's internal name."""

    default = words.REFIT_MODEL() if fallback is None else fallback
    data = facts if isinstance(facts, Mapping) else {}
    decisions = int(data.get("decisions") or 0)
    if data.get("shipped"):
        return words.REFIT_SHIPPED_COUNT(n=decisions) if decisions else words.REFIT_SHIPPED()
    when = _date(data.get("fitted_at"))
    if when and decisions:
        return words.REFIT_FITTED(when=when, n=decisions)
    if when:
        return words.REFIT_FITTED_DATE(when=when)
    return words.REFIT_FITTED_COUNT(n=decisions) if decisions else default


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


def _confident(measure: Mapping[str, Any]) -> Mapping[str, Any]:
    return measure.get("confident") or {}


def comparison_rows(preview: Mapping[str, Any]) -> list[tuple[str, str, str, str]]:
    """(field, measure, before, after) rows of a preview's comparison."""

    before, after = preview.get("before") or {}, preview.get("after") or {}
    rows: list[tuple[str, str, str, str]] = []
    for name, field in _FIELDS.items():
        label = field()
        old, new = before.get(name) or {}, after.get(name) or {}
        rows.append(
            (
                label,
                words.REFIT_PRECISION(),
                f"{percent(_confident(old).get('precision'))} ({interval_text(_confident(old))})",
                f"{percent(_confident(new).get('precision'))} ({interval_text(_confident(new))})",
            )
        )
        rows.append((label, words.REFIT_CONFIDENT(), _called(old), _called(new)))
        rows.append((label, words.REFIT_RANK(), _number(old.get("auc")), _number(new.get("auc"))))
        rows.append(
            (
                label,
                words.REFIT_CALIBRATION(),
                _number(old.get("calibration_error")),
                _number(new.get("calibration_error")),
            )
        )
    return rows


def _called(measure: Mapping[str, Any]) -> str:
    confident = _confident(measure)
    count = display_number(int(confident.get("count") or 0))
    return f"{count} · {percent(confident.get('share'))}"


def _number(value: object) -> str:
    if value is None:
        return words.ANALYTICS_CHART_NO_VALUE()
    number = float(str(value))
    return display_number(number, decimals=3) if viewing_draft() else f"{number:.3f}"


def apply_spec(preview: Mapping[str, Any]) -> WriteConfirmationSpec:
    """The confirmation of an apply: what changes, before and after, and how to undo it."""

    before, after = preview.get("before") or {}, preview.get("after") or {}
    rows = tuple(
        ChangeRow(
            field(),
            words.REFIT_PRECISION(),
            percent(_confident(before.get(name) or {}).get("precision")),
            percent(_confident(after.get(name) or {}).get("precision")),
        )
        for name, field in _FIELDS.items()
    )
    return WriteConfirmationSpec(
        title=words.REFIT_APPLY_TITLE(),
        summary=words.REFIT_APPLY_SUMMARY(n=int(preview.get("examples") or 0)),
        rows=rows,
        steps=(
            words.REFIT_APPLY_STEP(),
            words.REFIT_RECALCULATE(),
        ),
        confirm_label=words.REFIT_APPLY(),
        unchanged=(words.REFIT_MUSIC(), words.REFIT_TAGS(), words.REFIT_DECISIONS()),
        reversibility=words.REFIT_REVERSIBLE(),
        eyebrow=words.REFIT_EYEBROW(),
        kind="change",
    )


def undo_spec(model: str) -> WriteConfirmationSpec:
    """The confirmation of an Undo; ``model`` is the refitted model in plain words
    (:func:`model_text`)."""

    return WriteConfirmationSpec(
        title=words.ACCURACY_UNDO_ACCESS(),
        summary=words.REFIT_UNDO_SUMMARY(),
        rows=(),
        steps=(
            words.REFIT_UNDO_STEP(),
            words.REFIT_RECALCULATE(),
        ),
        confirm_label=words.REFIT_UNDO(),
        unchanged=(words.REFIT_MUSIC(), words.REFIT_TAGS(), words.REFIT_DECISIONS()),
        reversibility=words.REFIT_UNDO_REVERSIBLE(),
        eyebrow=words.REFIT_EYEBROW(),
        kind="change",
        scope=_sentence(model) if model else "",
    )


class RefitDialog(QDialog):
    """Preview, apply and undo the refit (see the module)."""

    def __init__(
        self,
        parent: QWidget | None,
        *,
        preview_job: OperationRunJob,
        refresh_job: OperationRunJob,
        call: OperationCall,
        confirm: Callable[[QWidget, WriteConfirmationSpec], bool] = confirm_write,
        changed: Callable[[], None] = lambda: None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("refitDialog")
        self.setWindowTitle(words.REFIT_TITLE())
        self.setMinimumWidth(620)
        self._preview_job = preview_job
        self._refresh_job = refresh_job
        self._call = call
        self._confirm = confirm
        self._changed = changed
        self.preview: dict[str, Any] | None = None
        self.applied: dict[str, Any] | None = None
        self._undo_operation: str | None = None
        self._undo_model = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(10)
        title = QLabel(words.REFIT_HEADING())
        title.setObjectName("chartCardTitle")
        title.setWordWrap(viewing_draft())
        layout.addWidget(title)
        self.intro = QLabel(words.REFIT_INTRO())
        self.intro.setObjectName("chartCardSubtitle")
        self.intro.setWordWrap(True)
        layout.addWidget(self.intro)
        self.status = QLabel("")
        self.status.setObjectName("chartCardNote")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.status)

        controls = QHBoxLayout()
        self._job_buttons: list[tuple[QPushButton, str]] = []
        # 0.8.61: Pause, Continue and Cancel (it asks first); no Stop.
        for text, spoken, control, callback in (
            (words.ACCURACY_PAUSE, words.REFIT_PAUSE_NAME, "pause", preview_job.pause),
            (words.ACCURACY_RESUME, words.REFIT_CONTINUE_NAME, "resume", preview_job.resume),
            (words.ACCURACY_CANCEL, words.REFIT_CANCEL_NAME, "cancel", self._cancel_preview),
        ):
            button = QPushButton(text())
            button.setProperty("actionIcon", "none")
            button.setAccessibleName(spoken())
            button.clicked.connect(callback)
            button.hide()
            controls.addWidget(button)
            self._job_buttons.append((button, control))
        controls.addStretch(1)
        layout.addLayout(controls)

        self.table = QTableWidget(0, 4)
        self.table.setObjectName("chartTable")
        self.table.setAccessibleName(words.REFIT_COMPARISON())
        self.table.setHorizontalHeaderLabels([heading() for heading in _COLUMNS])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        prepare_table(self.table)
        factory = getattr(parent.window(), "_session_factory", None) if parent else None
        remember_table_layout(
            self.table,
            factory,
            "confidence-refit-results",
            column_ids=tuple(heading.text for heading in _COLUMNS),
        )
        self.table.hide()
        layout.addWidget(self.table, 1)
        self.verdict = QLabel("")
        self.verdict.setObjectName("chartCardNote")
        self.verdict.setWordWrap(True)
        layout.addWidget(self.verdict)

        buttons = QHBoxLayout()
        self.preview_button = QPushButton(words.REFIT_PREVIEW())
        self.preview_button.setObjectName("refitPreviewButton")
        self.preview_button.setProperty("actionIcon", "none")
        self.preview_button.clicked.connect(self.start_preview)
        buttons.addWidget(self.preview_button)
        buttons.addStretch(1)
        self.undo_button = QPushButton(words.ACCURACY_UNDO())
        self.undo_button.setObjectName("refitUndoButton")
        self.undo_button.setProperty("actionIcon", "none")
        self.undo_button.clicked.connect(self.undo)
        self.undo_button.hide()
        buttons.addWidget(self.undo_button)
        self.apply_button = QPushButton(words.REFIT_APPLY_BUTTON())
        self.apply_button.setObjectName("refitApplyButton")
        self.apply_button.setProperty("kind", "primary")
        self.apply_button.setProperty("actionIcon", "none")
        self.apply_button.clicked.connect(self.apply)
        self.apply_button.setEnabled(False)
        buttons.addWidget(self.apply_button)
        close = QPushButton(words.CLOSE())
        close.setProperty("actionIcon", "none")
        close.clicked.connect(self.close)
        buttons.addWidget(close)
        layout.addLayout(buttons)

        preview_job.changed.connect(self._show_job)
        preview_job.finished.connect(self._preview_finished)
        refresh_job.changed.connect(self._show_refresh)
        call.succeeded.connect(self._call_done)
        call.failed.connect(self._call_failed)
        call.busy_changed.connect(lambda _busy: self._update_buttons())
        self._show_job()

    # -- the preview ---------------------------------------------------------------------------

    def _preview_blocker(self) -> str:
        if self._preview_job.active:
            return words.REFIT_PREVIEW_WAIT()
        if self._call.busy:
            return words.REFIT_JOB_WAIT()
        return ""

    def start_preview(self) -> None:
        if self._preview_job.active:
            self.status.setText(self._preview_blocker())
            return
        self.preview = None
        self.table.hide()
        self.verdict.setText("")
        # 0.8.61: on a paused preview this asks Continue or Start over.
        self._preview_job.start_or_continue(self, {})
        self._show_job()

    def _cancel_preview(self) -> None:
        """0.8.61: Cancel asks first, then discards the preview's saved position."""

        from beatneat.ui.job_choices import confirm_job_cancel

        if confirm_job_cancel(self, self._preview_job.job):
            self._preview_job.cancel()

    @Slot()
    def _show_job(self) -> None:
        job = self._preview_job
        busy = job.active or job.can_continue
        if busy or job.error:
            self.status.setText(_job_line(job))
        controls = job.run.get("controls") or {}
        for button, control in self._job_buttons:
            button.setVisible(busy and bool(controls.get(control)))
            button.setEnabled(not job.command_pending)
        self._update_buttons()

    @Slot(object)
    def _preview_finished(self, run: object) -> None:
        document = run if isinstance(run, Mapping) else {}
        result = document.get("result")
        if document.get("status") != "completed" or not isinstance(result, Mapping):
            return
        if not result.get("stored"):
            self.status.setText(words.REFIT_PAUSED())
            return
        self.show_preview(result)

    def show_preview(self, preview: Mapping[str, Any]) -> None:
        self.preview = dict(preview)
        rows = comparison_rows(preview)
        self.table.setRowCount(len(rows))
        for index, cells in enumerate(rows):
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if column >= 2:
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                self.table.setItem(index, column, item)
        fit_table_contents(self.table)
        self.table.show()
        examples = int(preview.get("examples") or 0)
        now = model_text(preview.get("current_model_facts"), words.REFIT_CURRENT_MODEL())
        after = model_text(preview.get("model_facts"), words.REFIT_NEXT_MODEL())
        self.status.setText(
            words.REFIT_SUMMARY(
                n=examples, folds=str(int(preview.get("folds") or 0)), current=now, after=after
            )
        )
        self.verdict.setText(
            words.REFIT_BETTER() if preview.get("improves") else words.REFIT_SAFER()
        )
        self._update_buttons()

    # -- apply and undo -------------------------------------------------------------------------

    def apply(self) -> None:
        preview = self.preview
        if self._call.busy:
            self.status.setText(words.REFIT_JOB_WAIT())
            return
        if preview is None:
            self.status.setText(words.REFIT_PREVIEW_FIRST())
            return
        if not self._confirm(self, apply_spec(preview)):
            return
        self._call.call(EXECUTE, {"confirmation_id": str(preview["confirmation_id"])})
        self.status.setText(words.REFIT_APPLYING())

    def offer_undo(self, operation_id: str, model: str) -> None:
        """Show Undo for an applied refit (opened from Analytics' Undo refit…); ``model`` is
        the refitted model in plain words (:func:`model_text`)."""

        self._undo_operation = operation_id
        self._undo_model = model
        self.intro.setText(words.REFIT_UNDO_INTRO())
        self._update_buttons()

    def undo(self) -> None:
        operation = self._undo_operation
        if self._call.busy:
            self.status.setText(words.REFIT_JOB_WAIT())
            return
        if operation is None:
            self.status.setText(words.REFIT_NOTHING_TO_UNDO())
            return
        if not self._confirm(self, undo_spec(self._undo_model)):
            return
        self._call.call(UNDO, {"operation_id": operation})
        self.status.setText(words.REFIT_UNDOING())

    @Slot(str, object)
    def _call_done(self, phase: str, result: object) -> None:
        document = result if isinstance(result, Mapping) else {}
        selected = int((document.get("refresh") or {}).get("selected") or 0)
        if phase == EXECUTE:
            self.applied = dict(document)
            self.preview = None
            self._undo_operation = str(document.get("operation_id") or "") or None
            self._undo_model = model_text(document.get("model_facts"), "")
            used = model_text(document.get("model_facts"), words.REFIT_NEXT_MODEL())
            self.status.setText(words.REFIT_APPLIED(model=used, n=selected))
        else:
            self._undo_operation = None
            used = model_text(document.get("model_facts"), words.REFIT_PREVIOUS_MODEL())
            self.status.setText(words.REFIT_UNDONE(model=used, n=selected))
        if selected and not self._refresh_job.active:
            self._refresh_job.start({})
        self._changed()
        self._update_buttons()

    @Slot(str, str)
    def _call_failed(self, _phase: str, message: str) -> None:
        self.status.setText(message[:300] or words.REFIT_FAILED())
        self._update_buttons()

    @Slot()
    def _show_refresh(self) -> None:
        job = self._refresh_job
        if job.active or job.error:
            self.verdict.setText(_job_line(job))
        elif job.run.get("status") == "completed":
            self.verdict.setText(words.REFIT_REFRESHED())

    def _update_buttons(self) -> None:
        busy = self._preview_job.active or self._preview_job.can_continue or self._call.busy
        # 0.8.61: Preview refit on a paused preview asks Continue or Start over.
        set_action_blocker(self.preview_button, self._preview_blocker())
        self.apply_button.setEnabled(self.preview is not None and not busy)
        self.undo_button.setVisible(self._undo_operation is not None)
        self.undo_button.setEnabled(self._undo_operation is not None and not busy)


__all__ = ["RefitDialog", "apply_spec", "comparison_rows", "model_text", "undo_spec"]
