"""Reviewer decisions in the desktop: record them in Review and list them (0.7.71, part C).

Since 0.7.70 a reviewer's decision about a track is durable (``review.decisions.record``): keep
the current tags, hold the track, my values, choose a candidate's MusicBrainz release, reject a
release, or the track's cover. It belongs to the track's inventory record (it follows renames),
survives new research, turns stale when it no longer fits and leads Full Auto. This module is
that feature in the desktop:

* :class:`ReviewerDecisionPanel` sits in Review's Evidence inspector: the selected track's
  decisions and their status (a stale one with its reason), **Record Decision** (keep, hold,
  reject this release, choose this candidate's release, my values, cover; for the selected
  track or tracks), **Revoke…** and **All Decisions**.
* :class:`ReviewerDecisionsView` is Review's **Decisions** queue section: every decision,
  filtered by kind and status (stale first), with its fit, note, events and the track's current
  and former paths; **Revoke…** (with a reason), **Reconcile…** and **Open track**.

Every write is a call of the shared automation service (the operations HTTP, MCP and the CLI
call) on a worker thread (``service_task.TaskRunner``), each confirmed first by a dialog that
says what is recorded and requires the reviewer's note or reason. No media is written here:
Apply and Full Auto write an approval through their own previews and transactions.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, cast

from PySide6.QtCore import QItemSelectionModel, Qt, Signal, Slot
from PySide6.QtGui import QAction, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.home_overview import plural
from beatneat.automation.standing_decision_contract import MAX_STANDING_BATCH
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_path_history import resolve_inventory_path
from beatneat.db.reviewer_decision_repository import (
    ReviewerDecisionRepository,
    normalized_musicbrainz_id,
)
from beatneat.domain.identification import CandidateRecord
from beatneat.ui.action_availability import set_action_blocker, waits_for
from beatneat.ui.approve_values_dialog import ApproveValuesDialog
from beatneat.ui.cover_only_dialog import CoverOnlyTrack, CoverPrefill, CoverSourcePicker
from beatneat.ui.job_controls import tool_job, track_progress
from beatneat.ui.page_controls import PageControls
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.table_widgets import PersistentTableBehavior, attach_empty_state
from beatneat.ui.window_jobs import JobControls

MAXIMUM_TRACKS: Final = MAX_STANDING_BATCH
_NOTE_LIMIT: Final = 500
_PAGE: Final = 100
_PATH_ROLE: Final = int(Qt.ItemDataRole.UserRole)

KIND_LABELS: Final[Mapping[str, str]] = {
    "keep": "Keep current tags",
    "hold": "Hold",
    "values": "My values",
    "candidate": "Chosen release",
    "reject": "Rejected release",
    "cover": "Cover",
}
STATUS_LABELS: Final[Mapping[str, str]] = {
    "active": "Active",
    "stale": "Stale",
    "superseded": "Superseded",
    "revoked": "Revoked",
}
FIT_LABELS: Final[Mapping[str, str]] = {
    "fits": "Fits",
    "pending": "Pending: research is incomplete",
    "written": "Written: the file carries it",
    "stale": "No longer fits",
    "inactive": "Inactive",
}
STALE_REASONS: Final[Mapping[str, str]] = {
    "audio_changed": "the audio changed: another recording or another file",
    "tags_changed": "the tags the reviewer kept changed",
    "written_values_changed": "the written values are gone (an Undo or a later write)",
    "release_not_in_evidence": "research no longer offers the chosen release",
    "research_pending": "the track's research has not finished",
    "provider_retry_pending": "a provider retry is pending",
}
# What recording each kind does, in the confirmation dialog.
KIND_EFFECTS: Final[Mapping[str, str]] = {
    "keep": (
        "The file's current tags are right. Its Review row is closed, new research does not "
        "reopen it while the kept title, album and year still fit, and Full Auto leaves the "
        "track as it is."
    ),
    "hold": (
        "Never write this track automatically. Full Auto leaves it as it is; Review keeps it "
        "for you."
    ),
    "reject": (
        "Never propose or approve automatically a candidate of this MusicBrainz release. A "
        "pending approval of it is withdrawn."
    ),
    "candidate": (
        "This MusicBrainz release is the right one. The decision names the release, not this "
        "research run's candidate, so it stays when research runs again: it becomes the track's "
        "manual approval now and on later research. Apply or Full Auto writes it."
    ),
    "values": (
        "Your values are the right ones. They become the track's manual approval now and on "
        "later research. Apply or Full Auto writes them."
    ),
    "cover": (
        "This is the track's reviewed cover. Full Auto writes it (with Cover decisions on) and "
        "Write a cover can write it now."
    ),
}
# (label, status segments loaded in order): stale decisions are listed first.
STATUS_FILTERS: Final[tuple[tuple[str, tuple[tuple[str, ...], ...]], ...]] = (
    ("Open: stale first, then active", (("stale",), ("active",))),
    ("Stale", (("stale",),)),
    ("Active", (("active",),)),
    ("Superseded", (("superseded",),)),
    ("Revoked", (("revoked",),)),
    ("Every decision: stale first", (("stale",), ("active",), ("superseded", "revoked"))),
)
_COLUMNS: Final = ("File", "Decision", "Status", "Fit", "Decided", "Note", "Moved")


@dataclass(frozen=True, slots=True)
class DecisionCandidate:
    """A Review candidate as a decision names it: its MusicBrainz release and recording."""

    candidate_id: str
    release_id: str | None
    recording_id: str | None
    label: str


@dataclass(frozen=True, slots=True)
class DecisionTrack:
    """One selected Review track: its path, current values and its (selected or top) candidate."""

    path: Path
    current: Mapping[str, str | None] = field(default_factory=dict)
    candidate: DecisionCandidate | None = None
    inventory_id: int | None = None
    approval_id: str | None = None
    candidate_sha256: str | None = None


@dataclass(frozen=True, slots=True)
class DecisionSelection:
    """The Review selection a decision is recorded for."""

    tracks: tuple[DecisionTrack, ...] = ()
    # One selected row: the fields its "Keep current" boxes keep (candidate decisions).
    locks: tuple[str, ...] = ()
    # One selected row: the cover the gallery has selected, to start a cover decision from.
    cover: CoverPrefill | None = None
    date_choice: str | None = None


def _musicbrainz(value: str | None, name: str) -> str | None:
    if not value:
        return None
    try:
        return normalized_musicbrainz_id(value, name)
    except ValueError:
        return None


def decision_candidate(candidate: CandidateRecord | None) -> DecisionCandidate | None:
    """A Review candidate with its MusicBrainz ids (None when they are not MusicBrainz ids)."""

    if candidate is None:
        return None
    label = " · ".join(
        value for value in (candidate.album, candidate.edition, candidate.provider) if value
    )
    return DecisionCandidate(
        candidate_id=candidate.id,
        release_id=_musicbrainz(candidate.provider_release_id, "release_id"),
        recording_id=_musicbrainz(candidate.provider_recording_id, "recording_id"),
        label=label or candidate.title,
    )


def cover_decision_prefill(session_factory: Any, path: Path) -> CoverPrefill | None:
    """The track's active cover decision as a cover to start a cover-only write from."""

    with session_factory() as session:
        resolved = resolve_inventory_path(session, Path(path).expanduser().absolute())
        if resolved is None:
            return None
        cover = ReviewerDecisionRepository(session).track(resolved.inventory_record_id).cover
    if cover is None or cover.status != "active":
        return None
    document = cover.document.get("cover")
    if not isinstance(document, Mapping):
        return None
    note = f"The track's cover decision ({cover.decided_at:%Y-%m-%d}: {cover.note}) is filled in."
    kind = document.get("representative_kind")
    if isinstance(document.get("image_url"), str):
        return CoverPrefill(
            "url",
            image_url=str(document["image_url"]),
            sha256=str(document.get("sha256") or "") or None,
            description=note,
            decision_id=cover.id,
            representative_kind=kind if isinstance(kind, str) else None,
            allow_small=document.get("allow_small") is True,
        )
    if isinstance(document.get("image_path"), str):
        return CoverPrefill(
            "file",
            image_path=str(document["image_path"]),
            sha256=str(document.get("sha256") or "") or None,
            description=note,
            decision_id=cover.id,
            representative_kind=kind if isinstance(kind, str) else None,
            allow_small=document.get("allow_small") is True,
        )
    return None


# -- texts -------------------------------------------------------------------------------------


def _short(value: object, length: int = 8) -> str:
    text = str(value or "")
    return text if len(text) <= length else f"{text[:length]}…"


def decision_title(view: Mapping[str, Any]) -> str:
    """What a decision decided, in one line ("Chosen release 87654321…", "Keep current tags")."""

    kind = str(view.get("kind") or "")
    label = KIND_LABELS.get(kind, kind)
    if kind in {"candidate", "reject"}:
        return f"{label} {view.get('release_id')}"
    if kind == "values":
        values = view.get("values") if isinstance(view.get("values"), Mapping) else {}
        named = ", ".join(f"{key} {value!r}" for key, value in (values or {}).items())
        release = f" (release {view.get('release_id')})" if view.get("release_id") else ""
        return f"{label}: {named}{release}" if named else f"{label}{release}"
    if kind == "cover":
        cover = view.get("cover") if isinstance(view.get("cover"), Mapping) else {}
        if not cover:
            return label
        if cover.get("keep_current"):
            return f"{label}: keep the current cover"
        if cover.get("image_path"):
            return f"{label}: image file {cover.get('image_path')}"
        return f"{label}: {cover.get('image_url')} (SHA-256 {_short(cover.get('sha256'), 12)})"
    return label


def decision_state(view: Mapping[str, Any]) -> str:
    """Its status in words, color-independent ("Stale: research no longer offers …")."""

    status = str(view.get("status") or "")
    label = STATUS_LABELS.get(status, status)
    if status == "stale":
        reason = str(view.get("stale_reason") or "")
        return f"{label}: {STALE_REASONS.get(reason, reason or 'it no longer fits')}"
    if status == "active":
        fit = view.get("fit")
        if fit == "stale":
            reason = str(view.get("fit_reason") or "")
            return f"{label}, no longer fits: {STALE_REASONS.get(reason, reason)} (Reconcile)"
        text = FIT_LABELS.get(str(fit), "") if fit else ""
        if view.get("approved_now"):
            text = (text + ", the current approval") if text else "the current approval"
        return f"{label}" + (f" · {text}" if text else "")
    return label


def decision_details_text(view: Mapping[str, Any]) -> str:
    """Everything about one decision: what, status, note, paths, former paths, events."""

    lines = [
        decision_title(view),
        f"Status: {decision_state(view)}",
    ]
    if view.get("stale_message"):
        lines.append(f"Why it is stale: {view.get('stale_message')}")
    elif view.get("fit_message"):
        lines.append(str(view.get("fit_message")))
    lines.append(f"Note: {view.get('note')}")
    lines.append(f"Decided: {view.get('decided_at')}")
    if view.get("locks"):
        lines.append("Keeps current: " + ", ".join(str(item) for item in view.get("locks") or ()))
    if view.get("recording_id"):
        lines.append(f"Recording: {view.get('recording_id')}")
    kept = view.get("kept")
    if isinstance(kept, Mapping):
        lines.append(
            "Kept tags: "
            + "; ".join(f"{key} {value!r}" for key, value in kept.items() if value is not None)
        )
    lines.append("")
    lines.append(f"Track now: {view.get('path') or 'no longer in the Library'}")
    if view.get("decided_path") and view.get("decided_path") != view.get("path"):
        lines.append(f"Decided at: {view.get('decided_path')}")
    former = [str(item) for item in view.get("former_paths") or ()]
    if former:
        lines.append("Former paths:")
        lines.extend(f"  {item}" for item in former)
    events = [item for item in view.get("events") or () if isinstance(item, Mapping)]
    if events:
        lines.append("")
        lines.append("Events:")
        for event in events:
            message = f" · {event.get('message')}" if event.get("message") else ""
            lines.append(f"  {event.get('occurred_at')} {event.get('event')}{message}")
    lines.append(f"Decision id: {view.get('id')}")
    return "\n".join(lines)


def _ask(parent: QWidget, title: str, text: str) -> bool:
    answer = QMessageBox.question(parent, title, text)
    return answer == QMessageBox.StandardButton.Yes


def _note_status(note: str) -> str:
    if not note:
        return "A note saying why the decision is right is required."
    if len(note) > _NOTE_LIMIT:
        return f"The note must be at most {_NOTE_LIMIT} characters."
    return ""


# -- dialogs -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Planned:
    """One track's decision as the confirmation lists it, or why it is skipped."""

    track: DecisionTrack
    skipped: str | None = None


@dataclass(frozen=True, slots=True)
class _PreparedStandingBatch:
    selection: DecisionSelection
    planned: tuple[_Planned, ...]
    arguments: dict[str, Any]
    factory: Callable[[], Any]


class RecordDecisionDialog(QDialog):
    """Confirm one decision kind for the selected tracks, with the reviewer's required note."""

    def __init__(
        self,
        kind: str,
        planned: Sequence[_Planned],
        *,
        locks: Sequence[str] = (),
        cover: CoverPrefill | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.kind = kind
        self.setObjectName("recordDecisionDialog")
        self.setWindowTitle(f"Record Decision: {KIND_LABELS[kind]}")
        self.setAccessibleName(f"Record the reviewer decision {KIND_LABELS[kind]}")
        self.resize(720, 520)
        recorded = [item for item in planned if item.skipped is None]
        skipped = [item for item in planned if item.skipped is not None]
        layout = QVBoxLayout(self)
        effect = QLabel(KIND_EFFECTS[kind])
        effect.setObjectName("recordDecisionEffect")
        effect.setAccessibleName("What this decision does")
        effect.setWordWrap(True)
        layout.addWidget(effect)
        lines = [f"Recorded for {plural(len(recorded), 'track')}:"]
        for item in recorded:
            release = ""
            if kind in {"candidate", "reject"} and item.track.candidate is not None:
                release = (
                    f" · release {item.track.candidate.release_id} ({item.track.candidate.label})"
                )
            name = item.track.path if len(planned) > 1 else item.track.path.name
            lines.append(f"• {name}{release}")
        if skipped:
            lines.append(f"Not recorded for {plural(len(skipped), 'track')}:")
            lines.extend(f"• {item.track.path}: {item.skipped}" for item in skipped)
        if kind == "candidate" and locks:
            lines.append("Keeps the current " + ", ".join(locks) + ".")
        self.summary = QLabel("\n".join(lines))
        self.summary.setObjectName("recordDecisionSummary")
        self.summary.setAccessibleName("The tracks the decision is recorded for")
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        if len(planned) > 1:
            scope = QScrollArea(self)
            scope.setWidgetResizable(True)
            scope.setAccessibleName("Reviewed decision scope")
            scope.setWidget(self.summary)
            layout.addWidget(scope, 1)
        else:
            layout.addWidget(self.summary)
        self.cover_picker: CoverSourcePicker | None = None
        if kind == "cover":
            track = recorded[0].track if recorded else None
            self.cover_picker = CoverSourcePicker(
                ("keep_current", "file", "url"),
                track=None if track is None else CoverOnlyTrack(path=track.path),
                require_url_sha256=True,
                name="decisionCover",
            )
            if cover is not None:
                self.cover_picker.prefill(cover)
            self.cover_picker.changed.connect(self._refresh)
            layout.addWidget(self.cover_picker)
        form = QFormLayout()
        self.note_edit = QPlainTextEdit()
        self.note_edit.setObjectName("recordDecisionNoteEdit")
        self.note_edit.setAccessibleName("Note: why the decision is right (required)")
        self.note_edit.setPlaceholderText(
            "Required: why this is right (the release, the label, liner notes, your listening)."
        )
        self.note_edit.setTabChangesFocus(True)
        self.note_edit.setFixedHeight(84)
        self.note_edit.textChanged.connect(self._refresh)
        form.addRow("Note", self.note_edit)
        layout.addLayout(form)
        layout.addStretch(1)
        self.status = QLabel("")
        self.status.setObjectName("recordDecisionStatus")
        self.status.setAccessibleName("Record decision status")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.record_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.record_button.setText("Record Decision")
        self.record_button.setObjectName("recordDecisionConfirmButton")
        self.record_button.setAccessibleName("Record the decision for the listed tracks")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self._recordable = bool(recorded)
        self._refresh()

    def note(self) -> str:
        return " ".join(self.note_edit.toPlainText().split())

    def cover(self) -> dict[str, Any] | None:
        return None if self.cover_picker is None else self.cover_picker.decision_cover()

    def _refresh(self) -> None:
        message = "" if self._recordable else "No selected track can take this decision."
        if not message and self.cover_picker is not None:
            message = self.cover_picker.problem() or ""
        if not message:
            message = _note_status(self.note())
        self.status.setText(message)
        self.record_button.setEnabled(not message)


class ValuesDecisionDialog(ApproveValuesDialog):
    """Approve Values' form as a durable "my values" decision (0.7.71)."""

    def __init__(
        self,
        current: Mapping[str, str | None],
        *,
        filename: str,
        release: tuple[str, str] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(current, filename=filename, release_candidate=release, parent=parent)
        self.setObjectName("valuesDecisionDialog")
        self.setWindowTitle("Record Decision: My Values")
        self.setAccessibleName("Record the reviewer decision My values")
        intro = self.findChild(QLabel, "approveValuesIntro")
        if intro is not None:
            intro.setText(
                f"Enter the right values for <b>{_escape(filename)}</b>. Edited fields are your "
                "decision; untouched fields keep the file's values. " + KIND_EFFECTS["values"]
            )
        self.approve_button.setText("Record Decision")
        self.approve_button.setAccessibleName("Record my values as the track's decision")
        self.keep_release_context_checkbox.setText(
            "Name the selected candidate's MusicBrainz release"
            + ("" if release is None else f" ({release[1]})")
        )


def _escape(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class RevokeDecisionDialog(QDialog):
    """Choose one of a track's open decisions and give the reason it is revoked."""

    def __init__(
        self, decisions: Sequence[Mapping[str, Any]], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setObjectName("revokeDecisionDialog")
        self.setWindowTitle("Revoke Decision")
        self.setAccessibleName("Revoke a reviewer decision")
        self.resize(640, 320)
        self._decisions = [dict(item) for item in decisions]
        layout = QVBoxLayout(self)
        intro = QLabel(
            "Revoking withdraws the decision: it no longer governs the track. The track's Review "
            "row and any approval the decision made stay as they are (Keep Unresolved withdraws "
            "an approval). No file is written."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        self.decision_combo = QComboBox()
        self.decision_combo.setObjectName("revokeDecisionCombo")
        self.decision_combo.setAccessibleName("The decision to revoke")
        for item in self._decisions:
            self.decision_combo.addItem(
                f"{decision_title(item)} · {decision_state(item)}", str(item.get("id"))
            )
        form.addRow("Decision", self.decision_combo)
        self.reason_edit = QPlainTextEdit()
        self.reason_edit.setObjectName("revokeDecisionReasonEdit")
        self.reason_edit.setAccessibleName("Reason for revoking the decision (required)")
        self.reason_edit.setPlaceholderText("Required: why the decision no longer holds.")
        self.reason_edit.setTabChangesFocus(True)
        self.reason_edit.setFixedHeight(84)
        self.reason_edit.textChanged.connect(self._refresh)
        form.addRow("Reason", self.reason_edit)
        layout.addLayout(form)
        self.status = QLabel("")
        self.status.setObjectName("revokeDecisionStatus")
        self.status.setAccessibleName("Revoke decision status")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.revoke_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.revoke_button.setText("Revoke Decision")
        self.revoke_button.setObjectName("revokeDecisionConfirmButton")
        self.revoke_button.setAccessibleName("Revoke the chosen decision")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self._refresh()

    def decision_id(self) -> str:
        return str(self.decision_combo.currentData() or "")

    def reason(self) -> str:
        return " ".join(self.reason_edit.toPlainText().split())

    def _refresh(self) -> None:
        reason = self.reason()
        message = (
            "A reason for revoking the decision is required."
            if not reason
            else "The reason must be at most 4,096 characters."
            if len(reason) > 4096
            else ""
        )
        self.status.setText(message)
        self.revoke_button.setEnabled(not message and bool(self._decisions))


# -- the Review inspector panel ----------------------------------------------------------------


class ReviewerDecisionPanel(QFrame):
    """The selected Review track's decisions, and the controls that record and revoke them."""

    decisions_changed = Signal(str)
    show_all_requested = Signal()

    def __init__(
        self,
        service_factory: Callable[[], Any],
        *,
        paths_provider: Callable[[], Sequence[Path]],
        selection_provider: Callable[[], DecisionSelection],
        record_blocker: Callable[[Sequence[Path]], str | None] = lambda _paths: None,
        capture_record_service: Callable[[], Callable[[], Any]] | None = None,
        documentation_button: Callable[[], QWidget] | None = None,
        parent: QWidget | None = None,
        background_reads: Callable[[], bool] = lambda: False,
        decisions_reader: Callable[[Sequence[Path]], Mapping[str, Any]] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("reviewerDecisionPanel")
        # Every write is confirmed by its own dialog (the tracks, the effect, the note).
        self._record_blocker = record_blocker
        self.setAccessibleName("Reviewer decision of the selected track")
        self._service_factory = service_factory
        self._capture_record_service = capture_record_service or (lambda: self._service_factory)
        self._read_service: Any = None
        self._paths_provider = paths_provider
        self._selection_provider = selection_provider
        self._open: list[dict[str, Any]] = []
        self.runner = TaskRunner(self)
        self.runner.succeeded.connect(self._on_succeeded)
        self.runner.failed.connect(self._on_failed)
        self.runner.busy_changed.connect(lambda _busy: self._update_actions())
        # 0.8.33 (part RA): in the desktop application the decisions are read off the GUI
        # thread (``refresh``); a read for an older selection is dropped by generation.
        self._background_reads = background_reads
        self._decisions_reader = decisions_reader
        self._read_runner = TaskRunner(self)
        self._read_runner.succeeded.connect(self._on_read)
        self._read_runner.failed.connect(self._on_read_failed)
        self._read_generation = 0
        self._read_running: tuple[int, Sequence[Path]] | None = None
        self._read_waiting: tuple[int, Sequence[Path]] | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 4)
        layout.setSpacing(4)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.title = QLabel("Reviewer decision")
        self.title.setObjectName("reviewerDecisionTitle")
        self.title.setAccessibleName("Reviewer decision")
        row.addWidget(self.title)
        if documentation_button is not None:
            row.addWidget(documentation_button())
        self.record_button = QToolButton()
        self.record_button.setObjectName("reviewerDecisionMenuButton")
        self.record_button.setText("Record Decision")
        self.record_button.setAccessibleName("Record a reviewer decision for the selected tracks")
        self.record_button.setToolTip(
            "Record a durable decision for the selected track or tracks: it survives new "
            "research and renames and leads Full Auto. Nothing is written to the files."
        )
        self.record_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.record_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.record_button.setProperty("menuButton", True)
        self.record_button.setMinimumSize(24, 28)
        self.menu = QMenu(self.record_button)
        self.menu.setObjectName("reviewerDecisionMenu")
        self.menu.setTitle("Reviewer Decision")
        self.actions_by_kind: dict[str, QAction] = {}
        for kind, text, name, tip in (
            (
                "keep",
                "Keep Current Tags…",
                "recordKeepDecisionAction",
                "The current tags are right: close the Review row; Full Auto leaves the track.",
            ),
            (
                "hold",
                "Hold…",
                "recordHoldDecisionAction",
                "Never write the track automatically.",
            ),
            (
                "reject",
                "Reject This Release…",
                "recordRejectDecisionAction",
                "Never propose or approve automatically the candidate's MusicBrainz release "
                "(one row: the chosen candidate; several: each row's proposal).",
            ),
            (
                "candidate",
                "Choose This Candidate's Release…",
                "recordCandidateDecisionAction",
                "This MusicBrainz release is right, also after research runs again (one row: "
                "the chosen candidate; several: each row's proposal).",
            ),
            (
                "values",
                "My Values…",
                "recordValuesDecisionAction",
                "Your own values for one selected track become its approval, now and later.",
            ),
            (
                "cover",
                "Cover…",
                "recordCoverDecisionAction",
                "The selected tracks' reviewed cover: keep the current one, an image file or an "
                "image URL with its SHA-256.",
            ),
        ):
            action = QAction(text, self.menu)
            action.setObjectName(name)
            action.setToolTip(tip)
            action.setStatusTip(tip)
            action.triggered.connect(lambda _checked=False, value=kind: self.record(value))
            self.menu.addAction(action)
            self.actions_by_kind[kind] = action
        self.menu.setToolTipsVisible(True)
        self.menu.aboutToShow.connect(self._update_actions)
        self.record_button.setMenu(self.menu)
        row.addWidget(self.record_button)
        self.revoke_button = QPushButton("Revoke…")
        self.revoke_button.setObjectName("revokeReviewerDecisionButton")
        self.revoke_button.setAccessibleName("Revoke one of the selected track's decisions")
        self.revoke_button.setToolTip(
            "Withdraw one of this track's open decisions, with a reason. The Review row and any "
            "approval it made stay as they are."
        )
        self.revoke_button.setMinimumSize(24, 28)
        self.revoke_button.clicked.connect(self.revoke)
        row.addWidget(self.revoke_button)
        self.show_all_button = QPushButton("All Decisions")
        self.show_all_button.setObjectName("showAllDecisionsButton")
        self.show_all_button.setAccessibleName("Show every reviewer decision in the Decisions list")
        self.show_all_button.setToolTip(
            "Open Review's Decisions section: every decision, stale first, to revoke, reconcile "
            "or open its track."
        )
        self.show_all_button.setMinimumSize(24, 28)
        self.show_all_button.clicked.connect(self.show_all_requested)
        row.addWidget(self.show_all_button)
        # Left-aligned beside the title: the inspector scrolls sideways when it is narrow.
        row.addStretch(1)
        layout.addLayout(row)
        self.status = QLabel("Select a track to see or record its decision.")
        self.status.setObjectName("reviewerDecisionStatus")
        self.status.setAccessibleName("The selected track's reviewer decision")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.status)
        self._update_actions()

    @property
    def busy(self) -> bool:
        return self.runner.busy

    @property
    def open_decisions(self) -> list[dict[str, Any]]:
        return list(self._open)

    def _service(self) -> Any:
        if self._read_service is None:
            self._read_service = self._service_factory()
        return self._read_service

    # -- the selected track --------------------------------------------------------------------

    @Slot()
    def refresh(self) -> None:
        """Show the selected tracks' open decisions (read-only, from the database).

        0.8.33: with background reads (the desktop application) the decisions are read off
        the GUI thread and shown when they arrive (Revoke waits meanwhile)."""

        paths = self._paths_provider()
        if paths and self._background_reads():
            self._open = []
            self._update_actions()
            self._read_generation += 1
            request = (self._read_generation, paths)
            if self._read_runner.busy:
                self._read_waiting = request
            else:
                self._start_read(request)
            return
        page: Mapping[str, Any] | None = None
        error: str | None = None
        if paths:
            try:
                page = self.read_decisions(paths)
            except Exception as exc:  # a display read; Review keeps working without it
                error = str(exc)
        self.show_read(paths, page, error)

    def read_decisions(self, paths: Sequence[Path]) -> Mapping[str, Any]:
        """The open decisions of the tracks (``review.decisions.list``); a worker may call it
        (0.8.33). With ``decisions_reader`` (Review's) the read needs no automation service."""

        if self._decisions_reader is not None:
            return self._decisions_reader(paths)
        return cast(
            "Mapping[str, Any]",
            self._service().list_reviewer_decisions(
                paths=list(paths[:MAXIMUM_TRACKS]),
                statuses=["active", "stale"],
                limit=1000,
            ),
        )

    def show_read(
        self, paths: Sequence[Path], page: Mapping[str, Any] | None, error: str | None
    ) -> None:
        """Show a read of the tracks' decisions (``page``, or the read's ``error``)."""

        self._read_generation += 1  # a background read still running is no longer wanted
        self._read_waiting = None
        self._open = []
        tone: str | None = None
        if not paths:
            text = "Select a track to see or record its decision."
        elif error is not None:
            text = f"Decisions could not be read: {error}"
            tone = "danger"
        else:
            items = [] if page is None else page.get("items", [])
            self._open = [item for item in items if isinstance(item, dict)]
            text, tone = self._summary(paths)
        self.status.setText(text)
        self.status.setProperty("tone", tone)
        style = self.status.style()
        style.unpolish(self.status)
        style.polish(self.status)
        self._update_actions()

    def _start_read(self, request: tuple[int, Sequence[Path]]) -> None:
        self._read_waiting = None
        self._read_running = request
        _generation, paths = request
        read = self.read_decisions
        self._read_runner.start("decisions", lambda _progress: read(paths))

    @Slot(str, object)
    def _on_read(self, _phase: str, result: object) -> None:
        self._finish_read(cast("Mapping[str, Any]", result), None)

    @Slot(str, str)
    def _on_read_failed(self, _phase: str, message: str) -> None:
        self._finish_read(None, message)

    def _finish_read(self, page: Mapping[str, Any] | None, error: str | None) -> None:
        running, self._read_running = self._read_running, None
        if running is not None:
            generation, paths = running
            if generation == self._read_generation and paths == self._paths_provider():
                self.show_read(paths, page, error)
        waiting = self._read_waiting
        if waiting is not None:
            self._start_read(waiting)

    def _summary(self, paths: Sequence[Path]) -> tuple[str, str | None]:
        stale = [item for item in self._open if _is_stale(item)]
        tone = "accent" if stale else None
        if len(paths) == 1:
            if not self._open:
                return "No decision: Review and Full Auto decide as usual.", None
            lines = [
                f"{decision_title(item)} · {decision_state(item)} · “{item.get('note')}”"
                for item in self._open
            ]
            if stale:
                lines.append(
                    "A stale decision no longer decides the track; Full Auto follows Stale "
                    "decisions (Settings > Automation). Revoke it or record a new one."
                )
            return "\n".join(lines), tone
        tracks = {str(item.get("path")) for item in self._open}
        return (
            f"{len(paths)} tracks selected · {len(tracks)} with an open decision"
            + (f" · {len(stale)} stale" if stale else ""),
            tone,
        )

    def _update_actions(self) -> None:
        paths = self._paths_provider()
        reason = waits_for("the current reviewer decision job") if self.busy else ""
        count = len(paths)
        record_reason = reason or ("" if 1 <= count <= MAXIMUM_TRACKS else "Select tracks first.")
        set_action_blocker(self.record_button, record_reason)
        for kind, action in self.actions_by_kind.items():
            need_one = kind == "values" and count != 1
            set_action_blocker(
                action,
                reason or ("Select one track for your own values." if need_one else record_reason),
            )
        revoke_reason = reason or (
            "" if count == 1 and self._open else "Select one track with a standing decision."
        )
        set_action_blocker(self.revoke_button, revoke_reason)

    # -- record --------------------------------------------------------------------------------

    def record(self, kind: str) -> None:
        """Ask for the decision's note (and its cover or values) and record it."""

        if self.busy:
            self.status.setText(waits_for("the current reviewer decision job"))
            return
        if len(self._paths_provider()) > MAXIMUM_TRACKS:
            self.status.setText(f"Select at most {MAXIMUM_TRACKS} tracks for one decision.")
            return
        selection = self._selection_provider()
        tracks = selection.tracks[:MAXIMUM_TRACKS]
        if not tracks:
            self.status.setText("Select a track first.")
            return
        if kind == "candidate" and selection.date_choice is not None:
            self.status.setText(
                "Approve the date you chose in Review. A standing release decision applies "
                "to future research and has no date choice."
            )
            return
        paths = tuple(track.path for track in tracks)
        blocked = self._record_blocker(paths)
        if blocked is not None:
            self.status.setText(blocked)
            return
        factory = self._capture_record_service()
        if kind == "values":
            if len(tracks) == 1:
                self._record_values(selection, factory)
            else:
                self.status.setText("Select one track to record your own values.")
            return
        planned = tuple(_Planned(track, _skip_reason(kind, track)) for track in tracks)
        if len(tracks) > 1:
            self._preview_standing_batch(kind, selection, planned, factory)
            return
        dialog = RecordDecisionDialog(
            kind,
            planned,
            locks=selection.locks if len(tracks) == 1 else (),
            cover=selection.cover if kind == "cover" else None,
            parent=self.window(),
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        note = dialog.note()
        cover = dialog.cover()
        locks = list(selection.locks) if kind == "candidate" and len(tracks) == 1 else None
        requests: list[tuple[Path, dict[str, Any]]] = []
        for item in planned:
            if item.skipped is not None:
                continue
            arguments: dict[str, Any] = {"kind": kind, "note": note}
            candidate = item.track.candidate
            if kind in {"candidate", "reject"} and candidate is not None:
                arguments["release_id"] = candidate.release_id
                if kind == "candidate" and candidate.recording_id is not None:
                    arguments["recording_id"] = candidate.recording_id
                if locks:
                    arguments["locks"] = locks
            if kind == "cover":
                arguments["cover"] = cover
            requests.append((item.track.path, arguments))
        self._run_records(kind, requests, paths, factory)

    def _preview_standing_batch(
        self,
        kind: str,
        selection: DecisionSelection,
        planned: tuple[_Planned, ...],
        factory: Callable[[], Any],
    ) -> None:
        targets: list[dict[str, Any]] = []
        for item in planned:
            track = item.track
            if item.skipped is not None:
                continue
            if track.inventory_id is None or track.candidate is None or not track.candidate_sha256:
                self.status.setText("The selected Review proposals changed. Refresh the selection.")
                return
            targets.append(
                {
                    "path": str(track.path),
                    "inventory_id": track.inventory_id,
                    "candidate_id": track.candidate.candidate_id,
                    "approval_id": track.approval_id,
                    "candidate_sha256": track.candidate_sha256,
                }
            )
        if not targets:
            self.status.setText("No selected track can take this decision.")
            return
        arguments = {"kind": kind, "tracks": targets}

        def work(_progress: Progress) -> _PreparedStandingBatch:
            preview = factory().invoke("review.decisions.batch.preview", arguments)
            return _PreparedStandingBatch(
                selection,
                planned,
                {**arguments, "selection_id": preview["selection_id"]},
                factory,
            )

        self.status.setText("Checking the reviewed tracks…")
        self.runner.start("preview", work)

    def _confirm_standing_batch(self, prepared: _PreparedStandingBatch) -> None:
        if self._selection_provider() != prepared.selection:
            self.status.setText("The selection changed. Open the decision again.")
            return
        kind = str(prepared.arguments["kind"])
        dialog = RecordDecisionDialog(kind, prepared.planned, parent=self.window())
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self.refresh()
            return
        if self._selection_provider() != prepared.selection:
            self.status.setText("The selection changed. Open the decision again.")
            return
        paths = tuple(track.path for track in prepared.selection.tracks)
        if reason := self._record_blocker(paths):
            self.status.setText(reason)
            return
        arguments = {**prepared.arguments, "note": dialog.note()}
        if kind == "cover":
            arguments["cover"] = dialog.cover()

        def work(_progress: Progress) -> object:
            service = prepared.factory()
            reviewed = service.invoke("review.decisions.batch.preview", arguments)
            return service.invoke(
                "review.decisions.batch.record", {**arguments, "scope_id": reviewed["scope_id"]}
            )

        self.status.setText("Recording the reviewed decisions…")
        self.runner.start("record", work)

    def _record_values(self, selection: DecisionSelection, factory: Callable[[], Any]) -> None:
        track = selection.tracks[0]
        candidate = track.candidate
        release = (
            None
            if candidate is None or candidate.release_id is None
            else (candidate.candidate_id, candidate.label)
        )
        dialog = ValuesDecisionDialog(
            track.current, filename=track.path.name, release=release, parent=self.window()
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        arguments: dict[str, Any] = {
            "kind": "values",
            "note": dialog.evidence_note(),
            "values": dialog.changed_values(),
        }
        if dialog.keep_filename_checkbox.isChecked():
            arguments["locks"] = ["filename"]
        if dialog.release_candidate_id() is not None and candidate is not None:
            arguments["release_id"] = candidate.release_id
        self._run_records("values", [(track.path, arguments)], (track.path,), factory)

    def _run_records(
        self,
        kind: str,
        requests: list[tuple[Path, dict[str, Any]]],
        paths: tuple[Path, ...],
        factory: Callable[[], Any],
    ) -> None:
        if not requests:
            self.status.setText("No selected track can take this decision.")
            return
        if self._paths_provider() != paths:
            self.status.setText("The selection changed. Open the decision again.")
            return
        if reason := self._record_blocker(paths):
            self.status.setText(reason)
            return

        def work(progress: Progress) -> object:
            service = factory()
            results: list[dict[str, Any]] = []
            for index, (path, arguments) in enumerate(requests):
                progress(index, len(requests), path.name)
                try:
                    result = service.record_reviewer_decision(path, **arguments)
                except (OSError, ValueError) as exc:
                    results.append({"path": str(path), "error": str(exc)})
                else:
                    results.append({"path": str(path), "result": result})
            return {"kind": kind, "results": results}

        self.runner.start("record", work)
        self.status.setText(
            f"Recording {KIND_LABELS[kind].lower()} for {plural(len(requests), 'track')}…"
        )

    # -- revoke --------------------------------------------------------------------------------

    def revoke(self) -> None:
        if self.busy:
            self.status.setText(waits_for("the current reviewer decision job"))
            return
        if not self._open:
            self.status.setText("Select one track with a standing decision.")
            return
        paths = self._paths_provider()
        if len(paths) != 1:
            self.status.setText("Select one track to revoke its standing decision.")
            return
        if reason := self._record_blocker(paths):
            self.status.setText(reason)
            return
        factory = self._capture_record_service()
        dialog = RevokeDecisionDialog(self._open, parent=self.window())
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        decision_id, reason = dialog.decision_id(), dialog.reason()
        if self._paths_provider() != paths:
            self.status.setText("The selection changed. Open the decision again.")
            return
        if blocked := self._record_blocker(paths):
            self.status.setText(blocked)
            return

        def work(_progress: Progress) -> object:
            return {"revoked": factory().revoke_reviewer_decision(decision_id, reason=reason)}

        self.runner.start("revoke", work)
        self.status.setText("Revoking the decision…")

    # -- outcomes ------------------------------------------------------------------------------

    @Slot(str, object)
    def _on_succeeded(self, phase: str, result: object) -> None:
        if phase == "preview" and isinstance(result, _PreparedStandingBatch):
            self._confirm_standing_batch(result)
            return
        if not isinstance(result, dict):
            return
        if phase == "record":
            message = record_summary(result)
        else:
            message = "Decision revoked · the Review row and its approval are unchanged"
        self.refresh()
        self.decisions_changed.emit(message)
        if phase == "record":
            failures = [
                item
                for item in result.get("results", [])
                if isinstance(item, dict) and item.get("error")
            ]
            if failures:
                self.status.setText(
                    self.status.text()
                    + "\nNot recorded: "
                    + "; ".join(
                        f"{Path(str(item['path'])).name}: {item['error']}" for item in failures[:6]
                    )
                )

    @Slot(str, str)
    def _on_failed(self, phase: str, message: str) -> None:
        self.status.setText(f"{phase.capitalize()} failed safely · {message}")
        self.status.setProperty("tone", "danger")
        style = self.status.style()
        style.unpolish(self.status)
        style.polish(self.status)


def _is_stale(view: Mapping[str, Any]) -> bool:
    return view.get("status") == "stale" or view.get("fit") == "stale"


def no_longer_fitting_first(items: Sequence[Mapping[str, Any]]) -> list[int]:
    """The order the Decisions list shows ``items`` in (their indexes): every decision that no
    longer fits first (recorded stale, or active with a computed fit of "No longer fits"), then
    the rest, each group in the order loaded (0.8.37, part LE). Before, an active decision that
    no longer fit stayed among the active ones until a reconcile recorded it stale; now it joins
    the stale group as soon as its page is read (``review.decisions.list`` computes each listed
    decision's fit), and a page loaded later puts its own such decisions in that group too."""

    return sorted(range(len(items)), key=lambda index: (not _is_stale(items[index]), index))


def _skip_reason(kind: str, track: DecisionTrack) -> str | None:
    if kind not in {"candidate", "reject"}:
        return None
    if track.candidate is None:
        return "it has no Review candidate"
    if track.candidate.release_id is None:
        return "its candidate names no MusicBrainz release (record My Values instead)"
    return None


def record_summary(result: Mapping[str, Any]) -> str:
    """One status line for a finished record run."""

    kind = str(result.get("kind") or "")
    results = [item for item in result.get("results", []) if isinstance(item, Mapping)]
    recorded = [item for item in results if "result" in item]
    failed = len(results) - len(recorded)
    effects: list[str] = []
    closed = sum(
        1
        for item in recorded
        if isinstance(item.get("result"), Mapping)
        and item["result"].get("review_effect") == "review_closed"
    )
    if closed:
        effects.append(f"{plural(closed, 'Review row')} closed")
    approved = sum(
        1
        for item in recorded
        if isinstance(item.get("result"), Mapping)
        and isinstance(item["result"].get("materialized"), Mapping)
        and item["result"]["materialized"].get("action") == "approved"
    )
    if approved:
        effects.append(f"{approved} approved (Apply writes it)")
    withdrawn = sum(
        1
        for item in recorded
        if isinstance(item.get("result"), Mapping)
        and item["result"].get("review_effect") == "approval_withdrawn"
    )
    if withdrawn:
        effects.append(f"{plural(withdrawn, 'pending approval')} withdrawn")
    text = f"Recorded {KIND_LABELS.get(kind, kind).lower()} for {plural(len(recorded), 'track')}"
    if effects:
        text += " · " + ", ".join(effects)
    if failed:
        text += f" · {failed} not recorded"
    return text + " · no file was written"


# -- the Decisions list ------------------------------------------------------------------------


class ReviewerDecisionsView(QWidget):
    """Every reviewer decision: filter, inspect, revoke, reconcile and open the track."""

    open_track_requested = Signal(str)
    decisions_changed = Signal(str)

    def __init__(
        self,
        service_factory: Callable[[], Any],
        *,
        confirm: Callable[[QWidget, str, str], bool] = _ask,
        documentation_button: Callable[[], QWidget] | None = None,
        parent: QWidget | None = None,
        session_factory: SessionFactory | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("reviewDecisionsPanel")
        self.setAccessibleName("Reviewer decisions")
        self._service_factory = service_factory
        self._confirm = confirm
        self._items: list[dict[str, Any]] = []
        self._segments: tuple[tuple[str, ...], ...] = ()
        self._kinds: list[str] | None = None
        self._page = 0
        self._counts: tuple[int, ...] | None = None
        self._loaded = False
        # 0.8.59: a list read from the start is under way (the empty state waits for it).
        self._reading = False
        self._reload_pending = False
        self.runner = TaskRunner(self)
        self.runner.succeeded.connect(self._on_succeeded)
        self.runner.failed.connect(self._on_failed)
        self.runner.progress.connect(self._on_progress)
        self.runner.busy_changed.connect(self._busy_changed)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.setSpacing(8)
        heading = QHBoxLayout()
        self.heading = QLabel("Reviewer decisions")
        self.heading.setObjectName("reviewDecisionsTitle")
        self.heading.setAccessibleName("Reviewer decisions")
        heading.addWidget(self.heading, 1)
        if documentation_button is not None:
            heading.addWidget(documentation_button())
        layout.addLayout(heading)
        guidance = QLabel(
            "Decisions you recorded for tracks: they follow renames, survive new research and "
            "lead Full Auto. A stale decision no longer fits the track and holds it until you "
            "revoke it or record a new one; a decision that no longer fits is listed with the "
            "stale ones before a reconcile records it. Nothing here writes a file."
        )
        guidance.setObjectName("reviewDecisionsGuidance")
        guidance.setWordWrap(True)
        layout.addWidget(guidance)

        filters = QHBoxLayout()
        self.kind_combo = QComboBox()
        self.kind_combo.setObjectName("decisionsKindFilter")
        self.kind_combo.setAccessibleName("Show decisions of kind")
        self.kind_combo.addItem("Every kind", None)
        for kind, label in KIND_LABELS.items():
            self.kind_combo.addItem(label, kind)
        filters.addWidget(self.kind_combo)
        self.status_combo = QComboBox()
        self.status_combo.setObjectName("decisionsStatusFilter")
        self.status_combo.setAccessibleName("Show decisions with status")
        for index, (label, _segments) in enumerate(STATUS_FILTERS):
            self.status_combo.addItem(label, index)
        filters.addWidget(self.status_combo, 1)
        self.refresh_button = self._button(
            "Refresh", "decisionsRefreshButton", "List the decisions with these filters"
        )
        self.refresh_button.clicked.connect(self.load)
        filters.addWidget(self.refresh_button)
        layout.addLayout(filters)
        self.kind_combo.currentIndexChanged.connect(lambda _index: self.load())
        self.status_combo.currentIndexChanged.connect(lambda _index: self.load())

        self.model = QStandardItemModel(0, len(_COLUMNS), self)
        self.model.setHorizontalHeaderLabels(list(_COLUMNS))
        self.table = QTableView()
        self.table.setObjectName("decisionsTable")
        self.table.setAccessibleName("Reviewer decisions, stale first")
        self.table.setModel(self.model)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(False)
        header.setToolTip("Click a column heading to sort this page.")
        header.setAccessibleDescription("Column headings sort this page.")
        for column, width in enumerate((200, 240, 90, 220, 150, 260, 70)):
            self.table.setColumnWidth(column, width)
        # Sortable by any column header; no sort until one is clicked (stale first as loaded).
        header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self.table.setSortingEnabled(True)
        self.table.selectionModel().selectionChanged.connect(self._render_selection)
        self.table.activated.connect(lambda _index: self.open_track())
        self._layout_state = (
            PersistentTableBehavior(
                self.table,
                session_factory,
                table_id="reviewer-decisions",
                default_widths=(200, 240, 90, 220, 150, 260, 70),
                default_sort_column=-1,
                remember_order=True,
                default_page_size=_PAGE,
            )
            if session_factory is not None
            else None
        )
        self._page_size = (self._layout_state.page_size if self._layout_state else None) or _PAGE
        layout.addWidget(self.table, 3)
        self.pager = PageControls()
        self.pager.page_requested.connect(self._load_page)
        self.pager.page_size_changed.connect(self._change_page_size)
        layout.addWidget(self.pager)
        # 0.8.59 (design decision 5A): what an empty list says once it was read, by filter.
        self.empty_state = attach_empty_state(
            self.table,
            lambda: self._empty_words()[1],
            title=lambda: self._empty_words()[0],
            action_text=lambda: self._empty_words()[2],
            action=self.show_every_decision,
        )
        self.details = QPlainTextEdit()
        self.details.setObjectName("decisionsDetails")
        self.details.setAccessibleName("Selected decision: status, note, paths and events")
        self.details.setReadOnly(True)
        layout.addWidget(self.details, 2)

        actions = QHBoxLayout()
        self.open_button = self._button(
            "Open track", "decisionsOpenTrackButton", "Show the selected decision's track"
        )
        self.open_button.clicked.connect(self.open_track)
        actions.addWidget(self.open_button)
        self.revoke_button = self._button(
            "Revoke…", "decisionsRevokeButton", "Revoke the selected decision with a reason"
        )
        self.revoke_button.clicked.connect(self.revoke)
        actions.addWidget(self.revoke_button)
        self.reconcile_button = self._button(
            "Reconcile…",
            "decisionsReconcileButton",
            "Record stale decisions and make fitting ones the tracks' approvals",
        )
        self.reconcile_button.clicked.connect(self.reconcile)
        actions.addWidget(self.reconcile_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("decisionsProgressBar")
        self.progress_bar.setAccessibleName("Decisions progress")
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self.progress_bar.setMaximumHeight(10)
        self.progress_bar.setTextVisible(False)
        layout.addWidget(self.progress_bar)
        self.status_label = QLabel("Open this section to list the decisions.")
        self.status_label.setObjectName("decisionsStatusLabel")
        self.status_label.setAccessibleName("Decisions status")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        self._render_selection()

        # 0.8.23: the reconcile on the job base, with the shared controls and the strip.
        self.job = tool_job(
            self,
            "reviewer_reconcile",
            "Reconciling reviewer decisions",
            busy=lambda: self.busy,
            controls=JobControls(
                pause_note=(
                    "Reconciling at most 500 tracks' decisions is one database step: it can't hold "
                    "part-way."
                ),
                stop_note=(
                    "Reconciling the decisions is one database step: it can't be cancelled "
                    "part-way."
                ),
            ),
            unit="tracks",
            anchor=self.status_label,
        )

    def _button(self, text: str, name: str, accessible: str) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName(name)
        button.setAccessibleName(accessible)
        button.setToolTip(accessible)
        button.setMinimumSize(24, 28)
        return button

    @property
    def busy(self) -> bool:
        return self.runner.busy

    @property
    def items(self) -> list[dict[str, Any]]:
        return list(self._items)

    @property
    def loaded(self) -> bool:
        return self._loaded

    @Slot(bool)
    def _busy_changed(self, busy: bool) -> None:
        if not busy:
            self.progress_bar.setRange(0, 1)
            self.progress_bar.setValue(1)
        if not busy and self._reload_pending:
            self._reload_pending = False
            self.load()
            return
        self._update_actions()

    def _update_actions(self) -> None:
        idle = not self.busy
        selected = self.selected_items()
        self.refresh_button.setEnabled(idle)
        self.pager.set_state(
            self._page, self._page_size, sum(self._counts) if self._counts is not None else None
        )
        self.pager.setEnabled(idle and not self._reading and self._loaded)
        self.open_button.setEnabled(idle and len(selected) == 1 and bool(selected[0].get("path")))
        reason = "" if idle else waits_for("the current reviewer decision job")
        can_revoke = len(selected) == 1 and selected[0].get("status") in {"active", "stale"}
        set_action_blocker(
            self.revoke_button,
            reason or ("" if can_revoke else "Select one open decision to revoke."),
        )
        set_action_blocker(self.reconcile_button, reason)

    # -- loading -------------------------------------------------------------------------------

    @Slot()
    def load(self) -> None:
        """List the decisions with the current filters from the start (stale first)."""

        if self.busy:
            # The running call's result is no longer wanted; list again once it has ended.
            if self.runner.phase == "load":
                self.runner.discard()
            self._reload_pending = True
            return
        kind = self.kind_combo.currentData()
        self._kinds = [str(kind)] if isinstance(kind, str) else None
        index = self.status_combo.currentData()
        self._segments = STATUS_FILTERS[int(index) if isinstance(index, int) else 0][1]
        self._counts = None
        self._page = 0
        self._items = []
        self._reading = True
        self._populate()
        self._load_page(0)

    def _change_page_size(self, size: int) -> None:
        self._page_size = size
        if self._layout_state is not None:
            self._layout_state.set_page_size(size)
        self._load_page(0)

    def _load_page(self, number: int) -> None:
        if self.busy:
            return
        segments, kinds, known = self._segments, self._kinds, self._counts
        size = self._page_size

        def work(_progress: Progress) -> object:
            service = self._service_factory()
            items: list[dict[str, Any]] = []
            offset = number * size
            totals = []
            for index, segment in enumerate(segments):
                remaining = size - len(items)
                if known is not None and (offset >= known[index] or not remaining):
                    offset = max(0, offset - known[index])
                    totals.append(known[index])
                    continue
                page = service.list_reviewer_decisions(
                    kinds=kinds,
                    statuses=list(segment),
                    limit=max(1, remaining),
                    offset=offset,
                )
                entries = [item for item in page.get("items", []) if isinstance(item, dict)]
                total = int(page.get("total", len(entries)))
                if known is not None and known[index] != total:
                    return {"recount_page": number}
                totals.append(total)
                if offset >= total:
                    offset -= total
                    continue
                if remaining:
                    items.extend(entries)
                offset = 0
            return {"items": items, "totals": tuple(totals), "page": number}

        if self.runner.start("load", work):
            self.status_label.setText("Reading the decisions (read-only)…")
            self.progress_bar.setRange(0, 0)

    def _loaded_page(self, result: Mapping[str, Any]) -> None:
        if "recount_page" in result:
            self._counts = None
            self._load_page(int(result["recount_page"]))
            return
        self._counts = tuple(result["totals"])
        page = int(result["page"])
        last = max(0, (sum(self._counts) - 1) // self._page_size)
        if page > last:
            self._load_page(last)
            return
        self._loaded = True
        self._reading = False
        self._items = [item for item in result.get("items", []) if isinstance(item, dict)]
        self._page = page
        self._populate()
        stale = sum(1 for item in self._items if _is_stale(item))
        self.status_label.setText(
            f"{plural(len(self._items), 'decision')} on this page · {sum(self._counts):,} total"
            + (f" · {stale:,} stale or no longer fitting" if stale else "")
        )

    def _populate(self) -> None:
        selected = {str(item.get("id")) for item in self.selected_items()}
        sorting = self.table.isSortingEnabled()
        self.table.setSortingEnabled(False)
        self.model.removeRows(0, self.model.rowCount())
        for index in no_longer_fitting_first(self._items):
            item = self._items[index]
            path = str(item.get("path") or item.get("decided_path") or "")
            moved = bool(item.get("decided_path")) and item.get("decided_path") != item.get("path")
            fit = item.get("fit")
            cells = [
                QStandardItem(Path(path).name if path else "(not in the Library)"),
                QStandardItem(decision_title(item)),
                QStandardItem(STATUS_LABELS.get(str(item.get("status")), str(item.get("status")))),
                QStandardItem(
                    STALE_REASONS.get(str(item.get("stale_reason")), "")
                    if item.get("status") == "stale"
                    else FIT_LABELS.get(str(fit), "")
                    if fit
                    else ""
                ),
                QStandardItem(str(item.get("decided_at") or "")[:19].replace("T", " ")),
                QStandardItem(str(item.get("note") or "")),
                QStandardItem("Moved" if moved else ""),
            ]
            cells[0].setData(index, _PATH_ROLE)
            tooltip = decision_details_text(item)
            for cell in cells:
                cell.setToolTip(tooltip)
            self.model.appendRow(cells)
        # A sort the reviewer chose by a column header applies again; until then the rows keep
        # the loaded order (stale first).
        self.table.setSortingEnabled(sorting)
        for row in range(self.model.rowCount()):
            shown = self._item_at(row)
            if shown is not None and str(shown.get("id")) in selected:
                self.table.selectionModel().select(
                    self.model.index(row, 0),
                    QItemSelectionModel.SelectionFlag.Select
                    | QItemSelectionModel.SelectionFlag.Rows,
                )
        self.empty_state.refresh()
        self._render_selection()

    def _item_at(self, row: int) -> dict[str, Any] | None:
        """The decision a visible (possibly sorted) row shows."""

        cell = self.model.item(row, 0)
        source = None if cell is None else cell.data(_PATH_ROLE)
        if isinstance(source, int) and 0 <= source < len(self._items):
            return self._items[source]
        return None

    def selected_items(self) -> list[dict[str, Any]]:
        rows = sorted({index.row() for index in self.table.selectionModel().selectedRows()})
        return [item for row in rows if (item := self._item_at(row)) is not None]

    def select_decision(self, decision_id: str) -> bool:
        for row in range(self.model.rowCount()):
            item = self._item_at(row)
            if item is not None and str(item.get("id")) == decision_id:
                self.table.selectionModel().select(
                    self.model.index(row, 0),
                    QItemSelectionModel.SelectionFlag.ClearAndSelect
                    | QItemSelectionModel.SelectionFlag.Rows,
                )
                return True
        return False

    def _render_selection(self, *_args: object) -> None:
        selected = self.selected_items()
        if len(selected) == 1:
            self.details.setPlainText(decision_details_text(selected[0]))
        elif selected:
            self.details.setPlainText(
                f"{len(selected)} decisions selected. Reconcile… reconciles their tracks."
            )
        else:
            # 0.8.59: an empty list says why in its empty state (``_empty_words``).
            self.details.setPlainText(
                "Select a decision to see its status, note, the track's current and former "
                "paths and its events."
                if self._items
                else ""
            )
        # 0.8.59: with no decision listed the details pane gives the list its height, so the
        # empty state has room in a short window.
        self.details.setVisible(bool(self._items))
        self._update_actions()

    def _filtered(self) -> bool:
        """Whether the kind or status filter narrows the list (not every decision)."""

        status = self.status_combo.currentData()
        every = len(STATUS_FILTERS) - 1
        return isinstance(self.kind_combo.currentData(), str) or status not in {0, every}

    def _empty_words(self) -> tuple[str, str, str]:
        """The empty list's title, sentence and next step (all empty until the first read)."""

        if not self._loaded or self._reading or self._items:
            return "", "", ""
        if self._filtered():
            return (
                "No decisions match these filters",
                "Choose another kind or status, or list every decision you recorded.",
                "Show every decision",
            )
        recorded = (
            "Record Decision on a proposal keeps your choice for a track through new research "
            "and renames, and Full Auto follows it."
        )
        if self.status_combo.currentData() == 0:
            return "No open decisions", recorded, "Show every decision"
        return "No decisions recorded yet", recorded, ""

    @Slot()
    def show_every_decision(self) -> None:
        """The empty state's Show every decision: every kind and every status, listed again."""

        self.kind_combo.blockSignals(True)
        self.status_combo.blockSignals(True)
        self.kind_combo.setCurrentIndex(0)
        self.status_combo.setCurrentIndex(len(STATUS_FILTERS) - 1)
        self.kind_combo.blockSignals(False)
        self.status_combo.blockSignals(False)
        self.load()

    # -- actions -------------------------------------------------------------------------------

    def open_track(self) -> None:
        selected = self.selected_items()
        if len(selected) == 1 and selected[0].get("path"):
            self.open_track_requested.emit(str(selected[0]["path"]))

    def revoke(self) -> None:
        selected = self.selected_items()
        if self.busy:
            self.status_label.setText(waits_for("the current reviewer decision job"))
            return
        if len(selected) != 1:
            self.status_label.setText("Select one decision to revoke.")
            return
        dialog = RevokeDecisionDialog(selected, parent=self.window())
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        decision_id, reason = dialog.decision_id(), dialog.reason()

        def work(_progress: Progress) -> object:
            return self._service_factory().revoke_reviewer_decision(decision_id, reason=reason)

        self.runner.start("revoke", work)
        self.status_label.setText("Revoking the decision…")

    def reconcile(self) -> None:
        if self.busy:
            self.status_label.setText(waits_for("the current reviewer decision job"))
            return
        selected = self.selected_items()
        paths = sorted({str(item.get("path")) for item in selected if item.get("path")})
        scope = (
            f"the {plural(len(paths), 'track')} of the selected decisions"
            if paths
            else "every track with an open decision (at most 500)"
        )
        text = (
            f"Reconcile {scope}?\n\nA decision that no longer fits (the audio or the kept tags "
            "changed, research no longer offers the chosen release, the written values are "
            "gone) is recorded stale and holds its track. A fitting candidate or values "
            "decision becomes the track's manual Review approval on its current research. No "
            "file is written."
        )
        if not self._confirm(self, "Reconcile decisions", text):
            self.status_label.setText("Reconcile cancelled · nothing changed")
            return

        def work(_progress: Progress) -> object:
            service = self._service_factory()
            if paths:
                return service.reconcile_reviewer_decisions(paths=[Path(path) for path in paths])
            return service.reconcile_reviewer_decisions()

        self.runner.start("reconcile", work)
        self.status_label.setText("Reconciling the decisions…")
        self.progress_bar.setRange(0, 0)

    # -- outcomes ------------------------------------------------------------------------------

    @Slot(str, int, int, str)
    def _on_progress(self, _phase: str, done: int, total: int, text: str) -> None:
        track_progress(self.job, done, total)
        if total > 0:
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(min(done, total))
        if text:
            self.status_label.setText(text)

    @Slot(str, object)
    def _on_succeeded(self, phase: str, result: object) -> None:
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(1)
        if not isinstance(result, dict):
            return
        if phase == "load":
            self._loaded_page(result)
            return
        if phase == "revoke":
            message = "Decision revoked · the Review row and its approval are unchanged"
        else:
            message = reconcile_summary(result)
        self.decisions_changed.emit(message)
        self.load()
        self.status_label.setText(message)

    @Slot(str, str)
    def _on_failed(self, phase: str, message: str) -> None:
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(1)
        self.status_label.setText(f"{phase.capitalize()} failed safely · {message}")


_RECONCILE_ACTIONS: Final[Mapping[str, str]] = {
    "approved": "approved",
    "already_approved": "already approved",
    "recorded_stale": "recorded stale",
    "stale": "stale",
    "kept": "kept",
    "held": "held",
    "written": "written",
    "pending": "pending research",
    "not_approved": "could not be approved",
    "none": "without a decision",
    "unknown_track": "unknown",
}


def reconcile_summary(result: Mapping[str, Any]) -> str:
    """One status line for a reconcile: counts per action."""

    actions = result.get("actions") if isinstance(result.get("actions"), Mapping) else {}
    parts = [
        f"{int(count)} {_RECONCILE_ACTIONS.get(str(action), str(action))}"
        for action, count in sorted((actions or {}).items())
    ]
    unknown = result.get("unknown_paths") or []
    text = f"Reconciled {plural(int(result.get('count') or 0), 'track')}"
    if parts:
        text += ": " + ", ".join(parts)
    if unknown:
        text += f" · {plural(len(unknown), 'unknown path')}"
    return text + " · no file was written"


__all__ = [
    "FIT_LABELS",
    "KIND_LABELS",
    "MAXIMUM_TRACKS",
    "STALE_REASONS",
    "STATUS_FILTERS",
    "STATUS_LABELS",
    "DecisionCandidate",
    "DecisionSelection",
    "DecisionTrack",
    "RecordDecisionDialog",
    "ReviewerDecisionPanel",
    "ReviewerDecisionsView",
    "RevokeDecisionDialog",
    "ValuesDecisionDialog",
    "cover_decision_prefill",
    "decision_candidate",
    "decision_details_text",
    "decision_state",
    "decision_title",
    "reconcile_summary",
    "record_summary",
]
