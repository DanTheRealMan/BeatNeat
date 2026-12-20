"""Review's decisions on several rows (0.8.58).

* :class:`ReviewBulkBar`: the floating bar over the list while several rows are selected:
  "5 selected · Approve 5 · Keep 5 as is · Skip 5 · Review as album… · ✕". Each button presses
  the decision Review already has (the same refusals, read-only window rules and automation
  operations).
* :class:`ReviewSelectionSummary`: what the right column shows instead of one proposal while
  several rows are selected: what they share, how they differ, why they were proposed, and
  "Approve the 4 that agree" when some need a look (:func:`summarise_selection`, a pure function
  over the loaded rows; no database read).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.metadata_comparison import review_values_differ
from beatneat.application.review_rows import REVIEW_FIELD_LABELS, review_field_pairs
from beatneat.domain.identification import ReviewQueueItem
from beatneat.domain.pipeline import ReviewState
from beatneat.domain.review_album_agreement import (
    ALBUM_AGREEMENT_MINIMUM_WORDS,
    AlbumAgreement,
    required_album_matches,
)
from beatneat.ui.review_facets import BITS, mask_percent
from beatneat.ui.review_removals import removal_summary, removed

# Above this many selected rows the summary counts them without comparing their values.
SUMMARY_DETAIL_LIMIT: Final = 1_000

# The fields shown in the multi-track album summary.
_ALBUM_FIELDS: Final = ("album", "artist", "date", "genre")


@dataclass(frozen=True, slots=True)
class SelectionSummary:
    """What several selected rows share and why they were proposed (see the module).

    ``agree``: the positions (into the rows given) of the proposals that can be approved
    together; ``look``: the others with their reason."""

    count: int
    shared: tuple[tuple[str, str], ...] = ()
    differs: tuple[str, ...] = ()
    confident: int = 0
    agree: tuple[int, ...] = ()
    look: tuple[tuple[int, str], ...] = ()
    detailed: bool = True
    album_agreement_note: str | None = None


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    return f"{count:,} {singular if count == 1 else plural or singular + 's'}"


def summarise_selection(
    items: Sequence[ReviewQueueItem],
    masks: Sequence[int],
    *,
    threshold_percent: int,
    count: int | None = None,
    album_agreement: AlbumAgreement = "more_than_half",
) -> SelectionSummary:
    """Compare the selected rows (``masks``: their facet masks, in the same order). ``count``:
    how many are selected, when more than ``SUMMARY_DETAIL_LIMIT`` (then only their masks are
    counted)."""

    count = len(items) if count is None else count
    if count > SUMMARY_DETAIL_LIMIT or len(items) != count or len(masks) != count:
        confident = sum(1 for mask in masks if (mask_percent(mask) or 0) >= threshold_percent)
        return SelectionSummary(count, confident=confident, detailed=False)
    shared: list[tuple[str, str]] = []
    differs: list[str] = []
    removals = Counter(name for item in items for name in item.cleared_fields)
    for name, affected in removals.items():
        if affected == count:
            shared.append((REVIEW_FIELD_LABELS[name], removed()))
        else:
            differs.append(f"{removal_summary((name,))} · {affected:,}/{count:,}")
    comparisons = [
        {name: (before, after) for name, before, after in review_field_pairs(item)}
        for item in items
    ]
    for name in _ALBUM_FIELDS:
        if name in removals:
            continue
        values = [fields[name] for fields in comparisons]
        if not any(review_values_differ(before, after) for before, after in values):
            continue
        distinct = {after or "" for _, after in values}
        label = REVIEW_FIELD_LABELS[name]
        if len(distinct) == 1 and values[0][1]:
            shared.append((label, str(values[0][1])))
        elif name in {"album", "date"}:
            differs.append(f"{label} has {_plural(len(distinct), 'proposed value')}")
    path_bit = 1 << BITS["change:path"]
    cover_bit = 1 << BITS["change:cover"]
    moving = sum(1 for mask in masks if mask & path_bit)
    if moving == count:
        shared.append(("File name or folder", f"changes for all {count:,}"))
    elif moving:
        differs.append(
            f"{_plural(moving, 'track')} also "
            f"{'changes its' if moving == 1 else 'change their'} file name or folder"
        )
    covers = sum(1 for mask in masks if mask & cover_bit)
    if covers:
        differs.append(f"{_plural(covers, 'track has', 'tracks have')} no cover yet")
    proposed_albums = tuple((item.proposed_album or "").strip().casefold() for item in items)
    albums = Counter(album for album in proposed_albums if album)
    common_album, common_count = albums.most_common(1)[0] if albums else ("", 0)
    album_reaches_threshold = bool(common_album) and (
        common_count >= required_album_matches(album_agreement, count)
    )
    agreement_note = (
        None
        if album_reaches_threshold or not count
        else f"No album reaches {ALBUM_AGREEMENT_MINIMUM_WORDS[album_agreement]}."
    )
    damaged_bit = 1 << BITS["issue:damaged"]
    attention_bit = 1 << BITS["attention"]
    confident = 0
    agree: list[int] = []
    look: list[tuple[int, str]] = []
    for position, (item, mask) in enumerate(zip(items, masks, strict=True)):
        percent = mask_percent(mask)
        is_confident = percent is not None and percent >= threshold_percent
        confident += is_confident
        if item.review_state != ReviewState.REQUIRED.value or item.candidate_status == "applied":
            continue  # decided already: neither agrees nor needs a look here
        reason = (
            "its file is a damaged source"
            if mask & damaged_bit
            else "its file name disagrees or its album needs checking"
            if mask & attention_bit
            else "it is below your confidence threshold"
            if not is_confident
            else "it proposes another album"
            if album_reaches_threshold and proposed_albums[position] != common_album
            else ""
        )
        if reason:
            look.append((position, reason))
        elif album_reaches_threshold:
            agree.append(position)
    return SelectionSummary(
        count,
        tuple(shared),
        tuple(differs),
        confident,
        tuple(agree),
        tuple(look),
        album_agreement_note=agreement_note,
    )


def _label(text: str, name: str, *, wrap: bool = True, caption: bool = False) -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(wrap)
    if caption:
        label.setProperty("typeStyle", "caption")
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return label


class ReviewBulkBar(QFrame):
    """The floating bar of a multi-row selection (see the module)."""

    approve_requested = Signal()
    keep_requested = Signal()
    skip_requested = Signal()
    album_requested = Signal()
    clear_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("reviewBulkBar")
        self.setAccessibleName("Decide the selected proposals")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)
        self.count_label = QLabel("")
        self.count_label.setObjectName("reviewBulkCount")
        layout.addWidget(self.count_label)
        self.approve_button = self._button("reviewBulkApproveButton", "A", primary=True)
        self.approve_button.clicked.connect(self.approve_requested)
        self.keep_button = self._button("reviewBulkKeepButton", "K")
        self.keep_button.clicked.connect(self.keep_requested)
        self.skip_button = self._button("reviewBulkSkipButton", "S")
        self.skip_button.clicked.connect(self.skip_requested)
        self.album_button = QPushButton("Review as album…")
        self.album_button.setObjectName("reviewBulkAlbumButton")
        self.album_button.setToolTip(
            "Open Album mode for the first selected track's album folder: see and approve the "
            "agreeing proposals together."
        )
        self.album_button.clicked.connect(self.album_requested)
        self.clear_button = QPushButton("✕")
        self.clear_button.setObjectName("reviewBulkClearButton")
        self.clear_button.setProperty("kind", "quiet")
        self.clear_button.setProperty("actionIcon", "none")
        self.clear_button.setAccessibleName("Clear the selection")
        self.clear_button.setToolTip("Clear the selection.")
        self.clear_button.clicked.connect(self.clear_requested)
        for button in (self.approve_button, self.keep_button, self.skip_button):
            layout.addWidget(button)
        layout.addWidget(self.album_button)
        layout.addWidget(self.clear_button)
        self._keys = {"keep": "K"}
        # 0.8.59: the tour's example (``show_sample``): shown while its stop is active.
        self._sample = False
        self.hide()

    @property
    def sample(self) -> bool:
        return self._sample

    def show_sample(self, area: QWidget) -> None:
        """The tour's bulk-bar stop: an example of three selected rows over ``area``, its
        buttons shown but disabled (it never decides anything)."""

        self._sample = True
        self.set_selection(3)
        for button in (
            self.approve_button,
            self.keep_button,
            self.skip_button,
            self.album_button,
            self.clear_button,
        ):
            button.setEnabled(False)
            button.setToolTip("An example: this button does nothing here.")
        # Album mode is a setting of its own; the example leaves its button out (room for the
        # word Example in a narrow list). The real bar shows it again by the setting.
        self.album_button.hide()
        self.place(area)
        self.show()
        self.raise_()

    def remove_sample(self) -> None:
        """End the example; the window shows the bar again only for a real selection."""

        self._sample = False
        for button in (
            self.approve_button,
            self.keep_button,
            self.skip_button,
            self.album_button,
            self.clear_button,
        ):
            button.setEnabled(True)
        self.clear_button.setToolTip("Clear the selection.")
        self.album_button.setToolTip(
            "Open Album mode for the first selected track's album folder: see and approve the "
            "agreeing proposals together."
        )
        self.hide()

    def _button(self, name: str, key: str, *, primary: bool = False) -> QPushButton:
        button = QPushButton("")
        button.setObjectName(name)
        if primary:
            button.setProperty("kind", "primary")
        button.setProperty("keyHint", key)
        return button

    def set_selection(
        self, count: int, *, keep_key: str | None = "K", approved_pending: int = 0
    ) -> None:
        """Label the bar for ``count`` selected rows (hidden below two); ``approved_pending``
        (0.8.62): how many of them are approved and not written yet (Skip leaves them)."""

        self._count = count
        self._apply_texts(compact=False)
        self.approve_button.setToolTip(
            f"Approve the {count:,} selected proposals (A). Approval writes nothing; a damaged "
            "source is approved on its own."
        )
        key = f" ({keep_key})" if keep_key else ""
        self.keep_button.setToolTip(
            f"Keep the {count:,} selected files as they are{key}: their proposals leave Review "
            "and nothing is written."
        )
        self.skip_button.setToolTip(
            f"Skip the {count:,} selected proposals for now (S): they wait under Skipped and "
            "the next proposal that needs a decision is selected."
            if not approved_pending
            else f"Skip the selected proposals that need a decision (S). {approved_pending:,} "
            f"{'is' if approved_pending == 1 else 'are'} approved: Skip leaves "
            f"{'it' if approved_pending == 1 else 'them'} in the next Apply; use Undo the "
            "decision (U) to take "
            f"{'it' if approved_pending == 1 else 'them'} out."
        )

    def _apply_texts(self, *, compact: bool) -> None:
        """The full labels ("5 selected · Approve 5 · Keep 5 as is"), or the short ones where
        the list is narrow ("Approve 5 · Keep 5 · Skip 5 · Album…")."""

        count = getattr(self, "_count", 0)
        # The tour's example always says it is one ("Example" alone where the list is narrow).
        if self._sample:
            self.count_label.setText("Example" if compact else f"Example: {count:,} selected")
        else:
            self.count_label.setText(f"{count:,} selected")
        self.count_label.setVisible(not compact or self._sample)
        self.approve_button.setText(f"Approve {count:,}")
        self.keep_button.setText(f"Keep {count:,}" if compact else f"Keep {count:,} as is")
        self.keep_button.setAccessibleName(f"Keep {count:,} as is")
        self.skip_button.setText(f"Skip {count:,}")
        self.album_button.setText("Album…" if compact else "Review as album…")
        self.album_button.setAccessibleName("Review as album")

    def place(self, area: QWidget) -> None:
        """Float centred near the bottom of ``area`` (its parent's coordinates); a list too
        narrow for the full labels gets the short ones."""

        room = max(0, area.width() - 16)
        self._apply_texts(compact=False)
        self.adjustSize()
        if self.sizeHint().width() > room:
            self._apply_texts(compact=True)
            self.adjustSize()
        hint = self.sizeHint()
        width = min(hint.width(), room)
        self.resize(width, hint.height())
        parent = self.parentWidget()
        origin = area.mapTo(parent, area.rect().topLeft()) if parent is not None else area.pos()
        x = origin.x() + max(8, (area.width() - width) // 2)
        y = origin.y() + max(0, area.height() - hint.height() - 16)
        self.move(x, y)
        self.raise_()


class ReviewSelectionSummary(QFrame):
    """The right column for several selected rows (see the module)."""

    approve_agreeing_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("reviewSelectionSummary")
        self.setAccessibleName("The selected proposals")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)
        self.proposal_card = QFrame()
        self.proposal_card.setObjectName("reviewSummaryProposal")
        self.proposal_card.setProperty("reviewCard", True)
        proposal = QVBoxLayout(self.proposal_card)
        proposal.setContentsMargins(16, 14, 16, 14)
        proposal.setSpacing(8)
        self.heading = _label("", "reviewSummaryHeading", wrap=False)
        proposal.addWidget(self.heading)
        self.shared_caption = _label("", "reviewSummarySharedCaption", caption=True)
        proposal.addWidget(self.shared_caption)
        self.shared_form = QFormLayout()
        self.shared_form.setContentsMargins(0, 0, 0, 0)
        self.shared_form.setHorizontalSpacing(10)
        self.shared_form.setVerticalSpacing(4)
        proposal.addLayout(self.shared_form)
        self.differs_label = _label("", "reviewSummaryDiffers", caption=True)
        proposal.addWidget(self.differs_label)
        outer.addWidget(self.proposal_card)
        self.why_card = QFrame()
        self.why_card.setObjectName("reviewSummaryWhy")
        self.why_card.setProperty("reviewCard", True)
        why = QVBoxLayout(self.why_card)
        why.setContentsMargins(16, 14, 16, 14)
        why.setSpacing(8)
        why.addWidget(_label("Why these proposals", "reviewSummaryWhyHeading", wrap=False))
        self.confidence_label = _label("", "reviewSummaryConfidence", caption=True)
        why.addWidget(self.confidence_label)
        self.agree_label = _label("", "reviewSummaryAgree", caption=True)
        why.addWidget(self.agree_label)
        self.agreement_note = _label("", "reviewSummaryAlbumAgreement", caption=True)
        why.addWidget(self.agreement_note)
        self.look_box = QFrame()
        self.look_box.setObjectName("reviewSummaryLookBox")
        look = QVBoxLayout(self.look_box)
        look.setContentsMargins(12, 10, 12, 10)
        look.setSpacing(6)
        self.look_title = _label("", "reviewSummaryLookTitle", wrap=False)
        look.addWidget(self.look_title)
        self.look_text = _label("", "reviewSummaryLookText", caption=True)
        look.addWidget(self.look_text)
        self.approve_agreeing_button = QPushButton("")
        self.approve_agreeing_button.setObjectName("reviewApproveAgreeingButton")
        self.approve_agreeing_button.setProperty("kind", "primary")
        self.approve_agreeing_button.clicked.connect(self.approve_agreeing_requested)
        look.addWidget(self.approve_agreeing_button, 0, Qt.AlignmentFlag.AlignLeft)
        why.addWidget(self.look_box)
        why.addStretch(1)
        outer.addWidget(self.why_card, 1)
        self.summary: SelectionSummary | None = None
        self.hide()

    def set_summary(
        self,
        summary: SelectionSummary,
        *,
        threshold_percent: int,
        names: Sequence[str] = (),
    ) -> None:
        """Show ``summary``; ``names``: the selected rows' titles, in the same order."""

        self.summary = summary
        count = summary.count
        self.heading.setText(f"Proposal · {count:,} tracks")
        while self.shared_form.rowCount():
            self.shared_form.removeRow(0)
        if not summary.detailed:
            self.shared_caption.setText(
                f"{count:,} tracks are selected: too many to compare value by value here."
            )
            self.differs_label.hide()
        else:
            self.shared_caption.setText(
                f"Shared by all {count:,}" if summary.shared else "No change is shared by all."
            )
            for label, value in summary.shared:
                field = _label(label, "reviewSummaryField", wrap=False, caption=True)
                field.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
                shown = _label(value, "reviewSummaryValue")
                shown.setProperty("summaryValue", True)
                self.shared_form.addRow(field, shown)
            self.differs_label.setText(
                "Differs: " + "; ".join(summary.differs) if summary.differs else ""
            )
            self.differs_label.setVisible(bool(summary.differs))
        self.confidence_label.setText(
            f"{summary.confident:,} of {count:,} are confident: at or above your "
            f"{threshold_percent} % threshold."
            if summary.detailed
            else f"Select at most {SUMMARY_DETAIL_LIMIT:,} proposals to compare their "
            "confidence here."
        )
        self.agreement_note.setText(summary.album_agreement_note or "")
        self.agreement_note.setVisible(bool(summary.album_agreement_note))
        look = summary.look
        agree = summary.agree
        self.agree_label.setVisible(summary.detailed and bool(agree) and not look)
        if agree and not look:
            self.agree_label.setText(
                f"The {len(agree):,} that wait for a decision agree: Approve {count:,} on the "
                "bar approves them together; approval writes nothing."
                if len(agree) == count
                else f"{len(agree):,} wait for a decision and agree; the others are decided "
                "already."
            )
        self.look_box.setVisible(summary.detailed and bool(look))
        self.approve_agreeing_button.setVisible(bool(look and agree))
        self.approve_agreeing_button.setEnabled(bool(look and agree))
        if look:
            self.look_title.setText(f"{len(look):,} need{'s' if len(look) == 1 else ''} a look")
            examples = []
            for position, reason in look[:3]:
                name = names[position] if position < len(names) else "A track"
                examples.append(f'"{name}": {reason}')
            more = len(look) - len(examples)
            text = "; ".join(examples) + (f"; and {more:,} more" if more > 0 else "") + "."
            if agree:
                text += f" Approve the {len(agree):,} that agree and decide the others one by one?"
            self.look_text.setText(text)

            self.approve_agreeing_button.setText(f"Approve the {len(agree):,} that agree")
            self.approve_agreeing_button.setToolTip(
                f"Select the {len(agree):,} proposals that agree and approve them; the others "
                "stay to decide. Approval writes nothing."
            )


__all__ = [
    "SUMMARY_DETAIL_LIMIT",
    "ReviewBulkBar",
    "ReviewSelectionSummary",
    "SelectionSummary",
    "summarise_selection",
]
