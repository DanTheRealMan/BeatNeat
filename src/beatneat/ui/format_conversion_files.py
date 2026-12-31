"""The files of a conversion, one row each: what becomes of them, and what became of them (0.9.10).

:func:`plan_rows` reads a plan's answer (away from the window: a plan holds up to 10,000 files),
:func:`with_results` adds what became of the files, as the journal knows it
(:func:`journal_files`), :class:`FileTable` lists them, and :func:`why` says everything about one.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from os.path import normcase
from pathlib import PurePath
from typing import Any, ClassVar, Final, Literal

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, Qt
from PySide6.QtWidgets import QAbstractItemView, QTableView, QWidget
from sqlalchemy.exc import SQLAlchemyError

from beatneat.application.format_conversion_transactions import UNDOABLE
from beatneat.db.engine import SessionFactory
from beatneat.domain.format_conversion import conversion_error
from beatneat.messages import display_number
from beatneat.ui import review_messages as words
from beatneat.ui.charts import format_bytes
from beatneat.ui.format_conversion_recipe import short_name
from beatneat.ui.table_fit import TableFit, fit_table
from beatneat.ui.table_paint import TextTableModel
from beatneat.ui.table_widgets import remember_table_layout
from beatneat.ui.tool_model import Change, Why

type State = Literal[
    "ready", "left", "waiting", "done", "failed", "recovery", "half", "same", "unsure", "undone"
]
type Item = Mapping[str, Any]

_RECEIPTS: Final[dict[str, State]] = {
    "COMMITTED": "done",
    "UNDONE": "undone",
    "FAILED": "failed",
    # The program ended in the middle of the file: each start looks at it again.
    "STARTED": "half",
    "STAGED": "half",
    "UNDO_STARTED": "half",
}
# These say where the original is, with its full path.
_UNFINISHED: Final = frozenset({"recovery", "half"})
_COLUMNS: Final = ("File", "New file", "Size now", "Checked after")
_WIDTHS: Final = (260, 260, 90, 260)
_FIT: Final = TableFit(
    elastic={0: 14, 1: 14, 3: 14}, compact={2: "999.9 MB"}, weights={0: 3, 1: 3, 3: 3}
)

_NOTICES = {
    item.text: item
    for item in (
        words.AUDIO_CONVERT_WRITER,
        words.AUDIO_CONVERT_EXACT,
        words.AUDIO_CONVERT_MATCH,
        words.AUDIO_CONVERT_LARGER,
        words.AUDIO_CONVERT_LOSSY,
        words.AUDIO_CONVERT_OPUS,
        words.CONVERT_OPUS_CAP,
        words.CONVERT_UNSUPPORTED_LAYOUT,
        words.CONVERT_CHANGED_LAYOUT,
        words.CONVERT_CLIP,
        words.CONVERT_DAMAGED,
        words.CONVERT_IO,
        words.CONVERT_READ_FAILED,
        words.CONVERT_SOUND_FAILED,
        words.CONVERT_ENCODE_FAILED,
        words.CONVERT_FINGERPRINT_SOURCE,
        words.CONVERT_FINGERPRINT_TOOL,
        words.AUDIO_CONVERT_NO_TAGS,
        words.AUDIO_CONVERT_SEPARATE_ARTISTS,
        words.AUDIO_CONVERT_IN_PLACE,
        words.AUDIO_CONVERT_SOURCE_COLLISION,
        words.AUDIO_CONVERT_DUPLICATE,
        words.AUDIO_CONVERT_EXISTS,
        words.AUDIO_CONVERT_CHANGED,
        words.CONVERT_UNTOUCHED,
    )
}
# Only recognize complete built-in sentences. Keep the original path in the translated text.
_NAMING_NOTICES = (
    *(
        (re.compile(re.escape(item.text).replace(r"\{path\}", "(?P<path>.+)"), re.DOTALL), item)
        for item in (
            words.CONVERT_PERMISSION,
            words.CONVERT_UNTOUCHED_FILE,
            words.CONVERT_WAITS_FILE,
        )
    ),
    (
        re.compile(
            r"ffmpeg executable '(?P<path>.+)' was not found; "
            r"WAV and SHN conversion to FLAC is disabled\."
        ),
        words.CONVERT_NEEDS_FFMPEG,
    ),
    (
        re.compile(
            r"ffprobe was not found next to (?P<path>.+) or on PATH; "
            r"WAV and SHN conversion to FLAC is disabled\."
        ),
        words.CONVERT_NEEDS_FFPROBE,
    ),
)


def notice(value: str) -> str:
    """Only localize exact built-in notices. Keep any service details intact."""

    value = conversion_error(value)
    if value.startswith("Already "):
        return words.CONVERT_ALREADY(format=value.removeprefix("Already "))
    if label := _NOTICES.get(value):
        return label()
    for pattern, message in _NAMING_NOTICES:
        if found := pattern.fullmatch(value):
            return message(path=found["path"])
    return value


def damaged(value: str) -> bool:
    """The service's own message says that the song itself is damaged: Repair files may help."""

    return conversion_error(value) == words.CONVERT_DAMAGED.text


def ended(text: str) -> str:
    """A reason as a sentence of its own."""

    text = text.strip()
    return text if not text or text[-1] in ".!?…" else f"{text}."


@dataclass(frozen=True, slots=True)
class FileRow:
    """One file of a plan. ``item`` is what the plan says about it, ``copies`` the names of the
    pictures that go with it, ``why`` the reason of a state, and ``operation`` its receipt."""

    source: str
    target: str
    state: State
    size: int | None = None
    item: Item | None = None
    copies: tuple[str, ...] = ()
    why: str = ""
    operation: str = ""
    output_root: str = ""
    new_size: int | None = None
    damaged: bool = False

    @property
    def name(self) -> str:
        return short_name(self.source)

    @property
    def replaces(self) -> bool:
        return bool(self.item and self.item.get("retire_source"))

    @property
    def loss(self) -> str:
        """What the new file lacks for good: "", "reduced", "lossy" or "lossy_again"
        (``ConversionAudioPlan.quality_loss``)."""

        return str((self.item or {}).get("quality_loss") or "")

    @property
    def quieter_db(self) -> str:
        """By how much a loud song is made quieter to fit, in words; "" when it stays as loud."""

        headroom = ((self.item or {}).get("audio") or {}).get("headroom_db")
        return display_number(-headroom, decimals=1) if headroom else ""

    def new_name(self) -> str:
        """The new file by its name; with its folder when that is another one."""

        if not self.target or self.state == "left":
            return ""
        if self.output_root:
            target = PurePath(self.target)
            if target.is_relative_to(self.output_root):
                return str(target.relative_to(self.output_root))
        beside = PurePath(self.source).parent == PurePath(self.target).parent
        return short_name(self.target) if beside else self.target


def plan_rows(result: Item, output_root: str = "") -> tuple[FileRow, ...]:
    """The files of a plan in its order."""

    copies = {
        source: tuple(short_name(move["target_path"]) for move in group["moves"])
        for group in result.get("album_copies", ())
        for source in group["sources"]
    }
    return tuple(
        plan_row(item, copies.get(item["source"], ()), output_root)
        for item in result.get("items", ())
    )


def plan_row(item: Item, copies: tuple[str, ...] = (), output_root: str = "") -> FileRow:
    size = (item.get("source_identity") or {}).get("size_bytes")
    ready = item.get("status", "ready") == "ready"
    return FileRow(
        item["source"],
        item.get("target") or "",
        "ready" if ready else "left",
        size if isinstance(size, int) else None,
        item,
        copies,
        "" if ready else notice(item.get("reason") or ""),
        output_root=output_root,
        damaged=not ready and damaged(item.get("reason") or ""),
    )


def journal_files(service: Any, confirmation: str) -> Item | None:
    """What the journal knows of the conversion of a confirmed plan: the run it belongs to and
    its files. None when it can't be read."""

    from beatneat.automation.format_conversion_operations import conversion_files

    try:
        return conversion_files(service.session_factory, confirmation)
    except (SQLAlchemyError, OSError, ValueError):
        return None


def confirmed_files(service: Any, confirmation: str) -> Item | None:
    """The files of a confirmed plan, for a page that did not make it. None when it is gone."""

    from beatneat.automation.format_conversion_operations import confirmed_conversion

    return confirmed_conversion(service.session_factory, confirmation)


def with_results(
    rows: Sequence[FileRow],
    results: Iterable[Item],
    *,
    others: State | None = None,
    goes_on: bool = False,
) -> tuple[FileRow, ...]:
    """The rows with what became of each file; ``others``: of the ones without a result, which
    stay as they are when it is None.
    ``goes_on``: the conversion can continue, so the files it took back are waiting again."""

    found = {
        normcase(str(item.get("scope") or "")): item
        for item in results
        if not (goes_on and item.get("again"))
    }

    def told(row: FileRow) -> FileRow:
        item = found.get(normcase(row.source))
        if item is None:
            if others is None or row.state == "left":
                return row
            return replace(row, state=others, why="", operation="")
        state = _RECEIPTS.get(str(item.get("state")), "recovery")
        if item.get("stays"):
            state = "done"  # an Undo left the new file at its place, and says why
        says = state in {"failed", *_UNFINISHED} or item.get("stays")
        why = notice(str(item.get("message") or "")) if says else ""
        operation = str(item.get("id") or "") if item.get("state") in UNDOABLE else ""
        size = item.get("size_bytes")
        return replace(
            row,
            state=state,
            why=why,
            operation=operation,
            new_size=size if isinstance(size, int) else None,
            damaged=bool(says) and damaged(str(item.get("message") or "")),
        )

    return tuple(told(row) for row in rows)


def _gets(row: FileRow) -> str:
    """What the new file is, and by how much a loud song is made quieter to fit."""

    what = _sound(row)
    if db := row.quieter_db:
        return words.CONVERT_QUIETER(what=what.rstrip("."), db=db)
    return what


def _sound(row: FileRow) -> str:
    """The same sound, or less for good."""

    item: Item = row.item or {}
    audio = item.get("audio") or {}
    if not row.loss:
        if audio.get("verification") == "identical_pcm":
            return words.CONVERT_SAME_SAMPLES()
        return words.CONVERT_BIGGER() if audio else notice(item.get("verification") or "")
    if not row.replaces and row.loss in {"lossy", "lossy_again"}:
        return words.CONVERT_LOSSY_COPY()
    bits, rate = audio.get("pcm_sample_bits"), audio.get("sample_rate_hz")
    if row.loss == "reduced" and bits and rate:
        loss = words.CONVERT_LOSS_REDUCED(
            bits=display_number(bits), rate=display_number(rate / 1000)
        )
    else:
        loss = (words.CONVERT_LOSS_AGAIN if row.loss == "lossy_again" else words.CONVERT_LOSS)()
    return words.CONVERT_LOSS_LEAVES(loss=loss) if row.replaces else loss


def _compared(row: FileRow) -> str:
    """How the new file is compared with its original."""

    kind = ((row.item or {}).get("audio") or {}).get("verification")
    if kind is None:
        return ""
    sound = kind == "duration_and_fingerprint"
    return (words.CONVERT_CHECK_SOUND if sound else words.CONVERT_CHECK_SAMPLES)()


def quieter_lines(rows: Sequence[FileRow]) -> list[str]:
    """For the question: the loud songs that get quieter, the first ones with their decibels."""

    quieter = [row for row in rows if row.quieter_db]
    if not quieter:
        return []
    some = ", ".join(words.CONVERT_SONG_DB(name=row.name, db=row.quieter_db) for row in quieter[:3])
    if len(quieter) > 3:
        some = words.CONVERT_AND_MORE(names=some, n=len(quieter) - 3)
    return [words.CONVERT_CONFIRM_QUIETER(n=len(quieter), names=some)]


def result_text(row: FileRow) -> str:
    """What becomes of a file, or what became of it, in a few words."""

    if row.state == "ready":
        return _gets(row)
    if row.state == "left":
        return words.CONVERT_LEFT_OUT(why=row.why)
    if row.state == "failed":
        return words.CONVERT_FAILED(why=row.why)
    if row.state == "done" and row.quieter_db:
        return words.CONVERT_DONE_QUIETER(db=row.quieter_db)
    label = {
        "waiting": words.CONVERT_WAITS,
        "done": words.CONVERT_DONE,
        "recovery": words.CONVERT_RECOVERY,
        "half": words.CONVERT_HALF,
        "same": words.CONVERT_SAME,
        "unsure": words.CONVERT_UNSURE,
        "undone": words.CONVERT_BACK,
    }[row.state]
    return label()


def _tag_words(item: Item) -> str:
    note, tags = item.get("tag_note") or "", item.get("tags_to_copy")
    if tags and note == "Copies " + ", ".join(tags) + ".":
        return words.AUDIO_CONVERT_COPIES(tags=", ".join(tags))
    return notice(note)


def why(row: FileRow) -> Why:
    """Everything about one file: the new name, its check, its tags and what goes along."""

    item: Item = row.item or {}
    audio = item.get("audio") or {}
    left = row.state == "left"
    # A crossed-out name means that the file leaves its place. It is there still, or again, when
    # the conversion was not done or was undone.
    known = row.state in {"ready", "waiting", "done"}
    missing = list(item.get("unmapped_fields", ()))
    notes = [
        notice(item.get("notice") or ""),
        _gets(row) if known and row.state != "ready" else "",
        notice(audio.get("playback_note") or ""),
        item.get("loudness") or "",
    ]
    if artists := item.get("song_artists_note"):
        notes.append(notice(artists))
        missing = [name for name in missing if name.casefold() != "artists"]
    lyrics = [short_name(copy["target_path"]) for copy in item.get("lyrics_copies") or ()]
    new = "" if left else short_name(row.target)
    leaves = row.replaces and known
    facts = (
        (words.CONVERT_NEW_FILE(), "" if leaves else new),
        (words.CONVERT_SIZE(), "" if row.size is None else format_bytes(row.size)),
        (words.CONVERT_CHECK(), _compared(row) if known else ""),
        (
            words.CONVERT_FACT_ORIGINAL(),
            ""
            if not known or item == {}
            else words.CONVERT_ORIGINAL_GOES()
            if row.replaces
            else words.CONVERT_ORIGINAL_STAYS(),
        ),
        (words.CONVERT_FACT_TAGS(), "" if left else _tag_words(item)),
        (words.CONVERT_FACT_MISSING(), ", ".join(missing)),
        (words.CONVERT_FACT_COPIES(), ", ".join((*row.copies, *lyrics))),
        (words.CONVERT_FACT_STAYS(), ", ".join(item.get("sidecars") or ())),
        (words.CONVERT_FACT_NOTE(), " ".join(note for note in notes if note)),
    )
    return Why(
        row.name,
        row.source,
        f"{ended(result_text(row))} {row.why}"
        if row.why and row.state in {"done", *_UNFINISHED}
        else result_text(row),
        ((words.CONVERT_NEW_FILE(), Change(row.name, new)),) if new and leaves else (),
        tuple((name, value) for name, value in facts if value),
        technical=tuple(
            (name, value)
            for name, value in (
                (words.CONVERT_FACT_FROM(), row.source),
                (words.CONVERT_FACT_TO(), row.target),
            )
            if value
        ),
    )


class _Files(TextTableModel):
    right_aligned_columns: ClassVar[frozenset[int]] = frozenset({2})

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.rows: list[FileRow] = []
        self.results = False

    def replace(self, rows: Sequence[FileRow], *, results: bool) -> None:
        self.beginResetModel()
        self.rows, self.results = list(rows), results
        self.endResetModel()

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self.rows)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(_COLUMNS)

    def text_for_paint(self, row: int, column: int) -> str:
        shown = self.rows[row]
        if column == 0:
            return shown.name
        if column == 1:
            return shown.new_name()
        if column == 2:
            return "" if shown.size is None else format_bytes(shown.size)
        return result_text(shown)

    def data(
        self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole
    ) -> str | None:
        if not index.isValid():
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self.text_for_paint(index.row(), index.column())
        if role == Qt.ItemDataRole.ToolTipRole:
            shown = self.rows[index.row()]
            texts = (shown.source, shown.target, "", result_text(shown))
            return texts[index.column()]
        return None

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> str | None:
        if orientation != Qt.Orientation.Horizontal or role != Qt.ItemDataRole.DisplayRole:
            return None
        last = words.CONVERT_RESULT if self.results else words.CONVERT_GET
        return (words.CONVERT_FILE, words.CONVERT_NEW_FILE, words.CONVERT_SIZE, last)[section]()


class FileTable(QTableView):
    """The files of the plan, or of the conversion."""

    def __init__(self, session_factory: SessionFactory | None) -> None:
        super().__init__()
        self.setObjectName("formatConversionFiles")
        self.setAccessibleName(words.CONVERT_LIST())
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setMinimumHeight(240)
        self._files = _Files(self)
        self.setModel(self._files)
        self.verticalHeader().hide()
        for index, width in enumerate(_WIDTHS):
            self.setColumnWidth(index, width)
        fit_table(self, _FIT, default_widths=_WIDTHS)
        remember_table_layout(self, session_factory, "format-conversion-files", column_ids=_COLUMNS)

    @property
    def rows(self) -> tuple[FileRow, ...]:
        return tuple(self._files.rows)

    def show_rows(self, rows: Sequence[FileRow], *, results: bool) -> None:
        """List ``rows`` and select the first; the file that was selected stays so."""

        chosen = self.selected()
        self._files.replace(rows, results=results)
        if not rows:
            return
        sources = [row.source for row in rows]
        at = sources.index(chosen.source) if chosen and chosen.source in sources else 0
        self.selectRow(at)

    def selected(self) -> FileRow | None:
        index = self.currentIndex()
        return self._files.rows[index.row()] if index.isValid() else None


__all__ = [
    "FileRow",
    "FileTable",
    "Item",
    "State",
    "confirmed_files",
    "ended",
    "journal_files",
    "notice",
    "plan_row",
    "plan_rows",
    "result_text",
    "why",
    "with_results",
]
