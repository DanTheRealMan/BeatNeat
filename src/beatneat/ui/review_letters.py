"""Choose proven spelling changes independently from other Review decisions."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QTableWidgetItem, QWidget

from beatneat.application.move_warnings import warning_lines
from beatneat.application.recovery_limit import format_bytes
from beatneat.domain.garbled_letters import LETTER_FIELDS, LetterPreviewRequest
from beatneat.domain.pipeline import ReviewState
from beatneat.ui import review_messages as words
from beatneat.ui.apply_summary_view import fit_table_height
from beatneat.ui.table_widgets import selected_rows
from beatneat.ui.write_confirmation import ChangeRow, StructuredWriteDialog, WriteConfirmationSpec

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow

type LetterChoices = dict[tuple[str, str], bool]


def letter_problem(row: dict[str, Any]) -> str:
    """Access refusals already name the song. Other reasons need its name."""
    name = Path(row["path"]).name
    reason = str(row["reason"])
    return reason if reason.startswith(f"{name} ") else f"{name} — {reason}"


def selected_songs(window: MainWindow) -> tuple[LetterPreviewRequest, ...]:
    """Capture the displayed proposals and the single song's explicit Keep choices."""
    page = window.review_page
    queue = window.review_queue_controller
    count = window.review_selection_controller.selection_spans().count
    if (
        not window._user_settings.review_garbled_letters
        or not page.review_letters_action.isEnabled()
        or page.review_inline_values.target is not None
        or not 1 <= count <= 256
        or queue.review_refresh_holds()
    ):
        return ()
    locks = {
        "title": page.lock_title_field_checkbox,
        "artist": page.lock_artist_field_checkbox,
        "album": page.lock_album_field_checkbox,
        "album_artist": page.lock_album_artist_field_checkbox,
    }
    keep = tuple(key for key in LETTER_FIELDS if count == 1 and locks[key].isChecked())
    songs = []
    for row in selected_rows(page.review_table.selectionModel()):
        item = queue.review_item_at_row(row)
        candidate = window.review_selection.candidate_id if count == 1 else item.top_candidate_id
        if not candidate or item.review_state != ReviewState.REQUIRED.value:
            return ()
        songs.append(
            LetterPreviewRequest(
                inventory_id=item.inventory_record_id,
                path=item.path,
                candidate_id=candidate,
                keep=keep,
            )
        )
    return tuple(songs) if len(songs) == count else ()


class LetterDialog(StructuredWriteDialog):
    """Keep row choices stable when the shared table sorts, filters or changes pages."""

    def __init__(
        self,
        preview: dict[str, Any],
        parent: QWidget | None = None,
        *,
        previous: LetterChoices | None = None,
        changed: str = "",
    ) -> None:
        labels = {
            "title": words.FIELD_TITLE(),
            "artist": words.FIELD_ARTIST(),
            "album": words.FIELD_ALBUM(),
            "album_artist": words.FIELD_ALBUM_ARTIST(),
        }
        self._drive = str(preview["backup_drive"])
        self._sizes = {item["path"]: item["backup_bytes"] for item in preview["items"]}
        self._legacy = {item["path"] for item in preview["items"] if item.get("id3v1_unchanged")}
        names = Counter(Path(path).name.casefold() for path in self._sizes)
        self._picked: LetterChoices = {}
        self._keys: dict[str, tuple[str, str]] = {}
        rows: list[ChangeRow] = []
        for item in preview["items"]:
            path = item["path"]
            name = Path(path).name
            for change in item["changes"]:
                field = change["field"]
                key = (path, field)
                number = str(len(rows) + 1)
                self._keys[number] = key
                self._picked[key] = previous.get(key, False) if previous is not None else True
                rows.append(
                    ChangeRow(
                        path if names[name.casefold()] > 1 else name,
                        labels[field],
                        change["before"][0],
                        change["after"][0],
                        path,
                        choice_id=number,
                    )
                )
            self._respect_album(path)
        omitted = (*preview["refusals"], *preview["unchanged"])
        problems = []
        if changed and not any(row["path"] == changed for row in omitted):
            problems.append(words.LETTERS_AGAIN(song=Path(changed).name))
        problems.extend(warning_lines(preview))
        problems.extend(letter_problem(row) for row in omitted)
        spec = WriteConfirmationSpec(
            title=words.LETTERS_TITLE(),
            scope=next(iter(self._sizes)) if len(self._sizes) == 1 else words.LETTERS_STEP(),
            summary=self._summary(),
            rows=tuple(rows),
            steps=(words.LETTERS_STEP(),),
            problems=tuple(problems),
        )
        super().__init__(spec, parent)
        self.panel.table.itemChanged.connect(self._toggle)
        self.panel.summary_shown.connect(self._connect_list)
        self._connect_list()

    def _connect_list(self) -> None:
        changes = self.panel.change_list
        if changes is not None:
            changes.shown_changed.connect(self._mark_page)
            self._mark_page()

    def choices(self) -> LetterChoices:
        return self._picked.copy()

    def selected_rows(self) -> tuple[int, ...]:
        return tuple(i for i, chosen in enumerate(self._picked.values(), 1) if chosen)

    def _summary(self) -> str:
        paths = {path for (path, _field), chosen in self._picked.items() if chosen}
        if not paths:
            return words.LETTERS_NOTHING()
        proof = words.LETTERS_PROOF if len(self._sizes) == 1 else words.LETTERS_MANY
        backup = words.LETTERS_BACKUP if len(paths) == 1 else words.LETTERS_SUM
        size = format_bytes(sum(self._sizes[path] for path in paths))
        text = proof() + " " + backup(size=size, drive=self._drive)
        return text + " " + words.LETTERS_LEGACY() if paths & self._legacy else text

    def _respect_album(self, path: str) -> None:
        if not self._picked.get((path, "album"), True) and (path, "album_artist") in self._picked:
            self._picked[path, "album_artist"] = False

    def _mark_page(self) -> None:
        table = self.panel.table
        changes = self.panel.change_list
        if changes is None:
            return
        with QSignalBlocker(table):
            for index, row in enumerate(changes.page_rows()):
                box = table.item(index, 0)
                label = table.item(index, 1)
                if box is None or label is None or row.choice_id not in self._keys:
                    self.panel.confirm_button.setEnabled(False)
                    return
                key = self._keys[row.choice_id]
                blocked = key[1] == "album_artist" and not self._picked.get((key[0], "album"), True)
                flags = box.flags() | Qt.ItemFlag.ItemIsUserCheckable
                box.setFlags(
                    flags & ~Qt.ItemFlag.ItemIsEnabled
                    if blocked
                    else flags | Qt.ItemFlag.ItemIsEnabled
                )
                box.setData(Qt.ItemDataRole.UserRole, key)
                box.setData(Qt.ItemDataRole.AccessibleTextRole, f"{row.track} — {row.field}")
                box.setCheckState(
                    Qt.CheckState.Checked if self._picked[key] else Qt.CheckState.Unchecked
                )
                value = row.field + ("\n" + words.LETTERS_NEEDS() if blocked else "")
                label.setText(value)
                label.setData(Qt.ItemDataRole.AccessibleTextRole, value)
            table.resizeRowsToContents()
            fit_table_height(table)
        self.panel.summary_label.setText(self._summary())
        self.panel.confirm_button.setEnabled(any(self._picked.values()))

    def _toggle(self, item: QTableWidgetItem) -> None:
        key = item.data(Qt.ItemDataRole.UserRole)
        if item.column() != 0 or not key:
            return
        self._picked[key[0], key[1]] = item.checkState() == Qt.CheckState.Checked
        self._respect_album(key[0])
        self._mark_page()
