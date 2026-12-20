"""Presentation and bounded artwork reads for the Album Review comparison."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import (
    QApplication,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
)

from beatneat.messages import viewing_draft
from beatneat.providers.http import ProviderResponseError
from beatneat.providers.reviewer_artwork import ReviewerArtworkError, read_reviewer_image_file
from beatneat.ui import review_messages as words
from beatneat.ui.design_system import (
    STATE_BY_KEY,
    StatePresentation,
    option_tokens,
    paint_state_badge,
)
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.image_decode import decode_image
from beatneat.ui.library_labels import badge_meaning, badge_word
from beatneat.ui.review_labels import facet_label
from beatneat.ui.review_selection_reads import COVER_PREVIEW_SIZE, read_current_cover
from beatneat.ui.reviewer_decisions import cover_decision_prefill

if TYPE_CHECKING:
    from PySide6.QtCore import QModelIndex, QPersistentModelIndex
    from PySide6.QtGui import QPainter

    from beatneat.automation.service import AutomationService


FIELD_TITLES = {
    "title": "Title",
    "artist": "Artist",
    "album": "Album",
    "album_artist": "Album artist",
    "track": "Track",
    "disc": "Disc",
    "date": words.QUEUE_ALBUM_YEAR.text,
    "genre": "Genre",
    "composer": "Composer",
    "producer": "Producer",
    "publisher": "Publisher",
}


def album_field_title(name: str) -> str:
    if name == "date":
        return words.QUEUE_ALBUM_YEAR()
    return facet_label(f"change:{name}", FIELD_TITLES[name])


_STATE_ROLE = Qt.ItemDataRole.UserRole + 1
_STATES = {
    "ready": replace(STATE_BY_KEY["ready"], glyph="✓"),
    "approved": STATE_BY_KEY["approved"],
    "held": StatePresentation(
        "held",
        words.QUEUE_ALBUM_HELD.text,
        "danger",
        "outline",
        "!",
        words.QUEUE_ALBUM_HELD_TIP.text,
    ),
    "separate": StatePresentation(
        "separate",
        words.QUEUE_ALBUM_SEPARATE.text,
        "accent",
        "outline",
        "?",
        words.QUEUE_ALBUM_SEPARATE_TIP.text,
    ),
    "no_proposal": StatePresentation(
        "no_proposal",
        words.QUEUE_ALBUM_NONE.text,
        "neutral",
        "outline",
        "○",
        words.QUEUE_ALBUM_NO_PROPOSAL.text,
    ),
}


_ALBUM_STATES = {
    "held": (words.QUEUE_ALBUM_HELD, words.QUEUE_ALBUM_HELD_TIP),
    "separate": (words.QUEUE_ALBUM_SEPARATE, words.QUEUE_ALBUM_SEPARATE_TIP),
    "no_proposal": (words.QUEUE_ALBUM_NONE, words.QUEUE_ALBUM_NO_PROPOSAL),
}


def _display_state(state: StatePresentation) -> StatePresentation:
    if not viewing_draft():
        return state
    if state.key in _ALBUM_STATES:
        word, tip = _ALBUM_STATES[state.key]
        return replace(state, word=word(), meaning=tip())
    return replace(state, word=badge_word(state.key), meaning=badge_meaning(state.key))


class AlbumStateDelegate(QStyledItemDelegate):
    """Paint v6 state chips over the ordinary table row and selection surface."""

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        state = _STATES.get(index.data(_STATE_ROLE))
        if state is None:
            super().paint(painter, option, index)
            return
        styled = QStyleOptionViewItem(option)
        self.initStyleOption(styled, index)
        styled.text = ""
        style = styled.widget.style() if styled.widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, styled, painter, styled.widget)
        tokens = option_tokens(styled, styled.widget)
        if tokens:
            paint_state_badge(
                painter,
                QRectF(styled.rect).adjusted(7, 1, -4, -1),
                _display_state(state),
                tokens,
                styled.font,
            )


def album_state_item(row: dict[str, Any]) -> QTableWidgetItem:
    key = "held" if row.get("held") else row["state"]
    state = _display_state(_STATES[key])
    item = QTableWidgetItem(state.word)
    item.setData(_STATE_ROLE, key)
    item.setToolTip("\n".join(row["reasons"]) or state.meaning)
    return item


_REASON_LABELS = {
    "The proposed album differs from the other tracks.": words.QUEUE_ALBUM_REASON_ALBUM,
    "The proposed album artist differs from the other tracks.": words.QUEUE_ALBUM_REASON_ARTIST,
    "The proposed release date differs from the other tracks.": words.QUEUE_ALBUM_REASON_DATE,
    "The proposals identify different release groups for this album.": (
        words.QUEUE_ALBUM_REASON_GROUP
    ),
    "A saved reviewer decision holds this track.": words.QUEUE_ALBUM_REASON_HELD,
    "The full audio decode found damage.": words.QUEUE_ALBUM_REASON_DAMAGE,
    "The file name and the proposed recording disagree.": words.QUEUE_ALBUM_REASON_NAME,
    "No tag changes are proposed. Review any filename or artwork change individually.": (
        words.QUEUE_ALBUM_REASON_SAME
    ),
}


def album_reason_item(reasons: tuple[str, ...] | list[str]) -> QTableWidgetItem:
    reason = reasons[0] if reasons else ""
    message = _REASON_LABELS.get(reason)
    text = message() if message else reason
    item = QTableWidgetItem(text)
    item.setToolTip("\n".join(reasons))
    return item


def proposal_cell(
    table: QTableWidget, current: str | None, proposed: str | None, *, show_current: bool = True
) -> QTableWidgetItem:
    tokens = theme_tokens(table)
    changed = proposed is not None and proposed != current
    value = proposed if proposed is not None or not show_current else current
    label = value or "—"
    item = QTableWidgetItem(f"→ {label}" if changed else label)
    item.setForeground(QColor(tokens["accent"] if changed else tokens["muted"]))
    if changed:
        font = item.font()
        font.setBold(True)
        item.setFont(font)
        item.setToolTip(
            words.QUEUE_ALBUM_OLD_VALUE(value=current or "—")
            + "\n"
            + words.QUEUE_ALBUM_NEW_VALUE(value=label)
        )
        item.setData(
            Qt.ItemDataRole.AccessibleTextRole,
            words.QUEUE_ALBUM_CHANGED(before=current or words.QUEUE_EMPTY(), after=label),
        )
    else:
        item.setToolTip(label)
    return item


@dataclass(frozen=True, slots=True)
class AlbumCovers:
    current: QImage | None = None
    proposed: QImage | None = None
    has_proposal: bool = False


def read_album_covers(
    service: AutomationService, path: Path, tracks: list[dict[str, Any]]
) -> AlbumCovers:
    """Read the anchor's embedded cover and existing, pinned Review cover choice."""
    current_read = read_current_cover(path)
    current = current_read.scaled
    if current is None:
        sibling = next(
            (
                Path(row["path"])
                for row in tracks
                if row["path"] != str(path) and row.get("current_artwork_count", 0)
            ),
            None,
        )
        if sibling is not None:
            current_read = read_current_cover(sibling)
            current = current_read.scaled
    choice = cover_decision_prefill(service.session_factory, path)
    if choice is None or choice.source == "keep_current":
        return AlbumCovers(current)
    if not choice.sha256:
        return AlbumCovers(current, has_proposal=True)
    if (
        current_read.artwork is not None
        and hashlib.sha256(current_read.artwork.data).hexdigest() == choice.sha256
    ):
        return AlbumCovers(current)
    data = _saved_cover_bytes(service, choice.image_path, choice.sha256)
    # 0.8.65: decoded without the interpreter lock in Qt's image locks (ui/image_decode).
    image = decode_image(data) if data else QImage()
    if image.isNull():
        return AlbumCovers(current, has_proposal=True)
    scaled = image.scaled(
        COVER_PREVIEW_SIZE,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    return AlbumCovers(current, scaled, has_proposal=True)


def _saved_cover_bytes(service: AutomationService, path: str | None, digest: str) -> bytes | None:
    store = service._reviewed_cover_store()
    if store is not None and (stored := store.for_pin(digest)) and stored.sha256 == digest:
        return stored.image.data
    if path:
        try:
            return read_reviewer_image_file(Path(path), expected_sha256=digest).image.data
        except (OSError, ProviderResponseError, ReviewerArtworkError, ValueError):
            return None
    return None
