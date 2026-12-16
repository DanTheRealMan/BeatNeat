"""Review dialog for approving explicit reviewer-supplied values (0.7.17)."""

from __future__ import annotations

from collections.abc import Mapping

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

# (request key, label, object-name stem). The keys match ``review.approve_values`` arguments.
APPROVE_VALUE_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("title", "Title", "Title"),
    ("artist", "Artist", "Artist"),
    ("album", "Album", "Album"),
    ("album_artist", "Album artist", "AlbumArtist"),
    ("date", "Date", "Date"),
    ("genre", "Genre", "Genre"),
    ("composer", "Composer", "Composer"),
)
_MAXIMUM_NOTE_LENGTH = 500


class ApproveValuesDialog(QDialog):
    """Collect edited values and a required evidence note for one Review track.

    Every field starts with the file's current value. Only edited fields are sent, so an
    untouched field keeps the current file value, exactly like the automation operation.
    ``release_candidate`` (candidate ID, description) offers to keep the selected researched
    candidate's release context (0.7.19) so artwork can still come from that release.
    """

    def __init__(
        self,
        current: Mapping[str, str | None],
        *,
        filename: str,
        release_candidate: tuple[str, str] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("approveValuesDialog")
        self.setWindowTitle("Approve Values")
        self.setAccessibleName("Approve reviewer-supplied values")
        self._current = {
            key: (current.get(key) or "").strip() for key, _, _ in APPROVE_VALUE_FIELDS
        }
        layout = QVBoxLayout(self)
        intro = QLabel(
            f"Enter the values research did not offer for <b>{_escape(filename)}</b>. Edited "
            "fields are approved; untouched fields keep the current file values. Nothing is "
            "written until you Apply."
        )
        intro.setObjectName("approveValuesIntro")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        self.edits: dict[str, QLineEdit] = {}
        for key, label, stem in APPROVE_VALUE_FIELDS:
            edit = QLineEdit(self._current[key])
            edit.setObjectName(f"approveValues{stem}Edit")
            edit.setAccessibleName(f"Approved {label.lower()}")
            edit.setClearButtonEnabled(True)
            if key == "date":
                edit.setPlaceholderText("YYYY, YYYY-MM or YYYY-MM-DD")
            edit.textChanged.connect(self._refresh)
            form.addRow(label, edit)
            self.edits[key] = edit
        self.note_edit = QPlainTextEdit()
        self.note_edit.setObjectName("approveValuesNoteEdit")
        self.note_edit.setAccessibleName("Evidence note: why these values are right")
        self.note_edit.setPlaceholderText(
            "Required: why these values are right (catalog, label, liner notes, release ID)."
        )
        self.note_edit.setTabChangesFocus(True)
        self.note_edit.setFixedHeight(84)
        self.note_edit.textChanged.connect(self._refresh)
        form.addRow("Evidence note", self.note_edit)
        self.keep_filename_checkbox = QCheckBox("Keep current filename")
        self.keep_filename_checkbox.setObjectName("approveValuesKeepFilenameCheckbox")
        form.addRow("", self.keep_filename_checkbox)
        self._release_candidate_id = None if release_candidate is None else release_candidate[0]
        # Parented at once (0.8.61): shown without a parent, it was a window for a moment.
        self.keep_release_context_checkbox = QCheckBox(
            "Keep the release context of the selected candidate"
            + ("" if release_candidate is None else f" ({release_candidate[1]})"),
            self,
        )
        self.keep_release_context_checkbox.setObjectName("approveValuesKeepReleaseContextCheckbox")
        self.keep_release_context_checkbox.setAccessibleName(
            "Keep the selected candidate's MusicBrainz release for artwork"
        )
        self.keep_release_context_checkbox.setToolTip(
            "Keeps that release's MusicBrainz identity so Cover Art Archive covers of the right "
            "release can still be offered. Your values are still the ones written."
        )
        self.keep_release_context_checkbox.setVisible(release_candidate is not None)
        form.addRow("", self.keep_release_context_checkbox)
        layout.addLayout(form)
        self.status = QLabel("")
        self.status.setObjectName("approveValuesStatus")
        self.status.setAccessibleName("Approve values status")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.approve_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.approve_button.setText("Approve Values")
        self.approve_button.setObjectName("approveValuesConfirmButton")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self._refresh()

    def changed_values(self) -> dict[str, str]:
        """Edited, non-empty values keyed like the ``review.approve_values`` arguments."""

        return {
            key: edit.text().strip()
            for key, edit in self.edits.items()
            if edit.text().strip() and edit.text().strip() != self._current[key]
        }

    def evidence_note(self) -> str:
        """The reviewer's evidence note with whitespace collapsed."""

        return " ".join(self.note_edit.toPlainText().split())

    def release_candidate_id(self) -> str | None:
        """The candidate whose release context is kept, when the reviewer chose to keep it."""

        if self._release_candidate_id is None:
            return None
        return (
            self._release_candidate_id if self.keep_release_context_checkbox.isChecked() else None
        )

    def request(self) -> dict[str, object]:
        """Keyword arguments for ``AutomationService.approve_values`` (path excluded)."""

        request: dict[str, object] = {
            **self.changed_values(),
            "evidence_note": self.evidence_note(),
            "lock_filename": self.keep_filename_checkbox.isChecked(),
        }
        if (release_candidate_id := self.release_candidate_id()) is not None:
            request["release_candidate_id"] = release_candidate_id
        return request

    def _refresh(self) -> None:
        cleared = [
            label
            for key, label, _stem in APPROVE_VALUE_FIELDS
            if not self.edits[key].text().strip() and self._current[key]
        ]
        note = " ".join(self.note_edit.toPlainText().split())
        if cleared:
            message = f"{', '.join(cleared)} cannot be cleared; restore the value or change it."
        elif not self.changed_values():
            message = "Edit at least one value."
        elif not note:
            message = "An evidence note is required."
        elif len(note) > _MAXIMUM_NOTE_LENGTH:
            message = f"The evidence note must be at most {_MAXIMUM_NOTE_LENGTH} characters."
        else:
            message = ""
        self.status.setText(message)
        self.approve_button.setEnabled(not message)


def _escape(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
