"""Review's before/after fields: the comparison rows, the field locks and the values a write uses.

``ReviewFieldsController`` runs the proposal's comparison form (built by ``ReviewPage``): each
field's current and proposed value (``build_comparison_pair``, changed marks), the field locks
that keep a current value, and the values an approval or an Apply writes:
``effective_review_values`` (the proposal with the locks and the reviewer's own values),
``converged_approval_values`` (an earlier approval's values), ``effective_supplemental_values``
(composer, producer, publisher and the other supplemental fields) and whether anything would still
change. It also shows the target path a write would move the file to
(``refresh_target_path_preview``, with the path policy and length limits), restores the locks of an
earlier approval and marks the row's state. It reads the Review selection on the window and never
writes.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from html import escape
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Final

from PySide6.QtCore import Qt, QTimer, Slot
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QWidget,
)
from sqlalchemy.exc import SQLAlchemyError

from beatneat.application.album_name_parts import NamedSong, with_album_parts
from beatneat.application.album_spelling import converged_album_spelling
from beatneat.application.artist_alphabet import (
    alphabet_credit,
    alphabet_names,
    authority_keys,
    could_convert,
    for_candidate,
)
from beatneat.application.artist_alphabet import preferred_spellings as alphabet_preferred
from beatneat.application.credit_spelling import (
    chosen_credit,
    converged_credit,
    credit_from_file_name,
)
from beatneat.application.metadata_comparison import (
    describe_difference,
    difference_runs,
    keep_file_display_spelling,
    kept_value_as_approved,
    metadata_values_differ,
    with_file_spelling,
)
from beatneat.application.path_readiness import filename_limits
from beatneat.application.review_release_positions import with_cleared_positions, written_positions
from beatneat.db.artist_alphabet import candidate_artist_ids
from beatneat.db.artist_name_repository import ArtistNameAuthorityStore
from beatneat.db.repositories import RootRepository
from beatneat.db.review_repository import (
    CandidateReleaseContext,
    IdentificationReviewRepository,
    ReviewDecisionRecord,
)
from beatneat.domain.artist_names import PreferredSpellings
from beatneat.domain.curation_rules import preferred_spellings
from beatneat.domain.genre_policy import GenrePolicy, genre_key
from beatneat.domain.genre_values import split_genre_values
from beatneat.domain.identification import (
    MANUAL_VALUES_PROVIDER,
    WRITTEN_TWIN_PROVIDER,
    CandidateRecord,
    ReviewQueueItem,
    carries_exact_values,
)
from beatneat.domain.metadata import Positions, normalize_position
from beatneat.domain.naming import (
    NamingError,
    NamingMetadata,
    check_kept_path,
    place_rendered_mp3_path,
    render_relative_media_path,
    visible_path_component,
    windows_media_paths_equivalent,
    with_visible_filename,
)
from beatneat.domain.naming_parts import RELEASE_PARTS, parse_naming_pattern
from beatneat.domain.pipeline import ReviewState
from beatneat.domain.review_dates import (
    ManualReviewDate,
    default_review_date_choice,
    manual_review_date,
)
from beatneat.domain.review_release_fields import release_fields_kept
from beatneat.messages import inline_field, viewing_draft
from beatneat.ui import messages_review as choices
from beatneat.ui import review_messages as review_text
from beatneat.ui.layout_items import grid_widget
from beatneat.ui.messages_pages import LIBRARY_EDIT_SELECTION
from beatneat.ui.review_comparison_label import ReviewComparisonLabel
from beatneat.ui.review_items import (
    KEEP_CURRENT_PATH_MODE,
    review_state_word,
    review_values_differ,
)
from beatneat.ui.review_labels import difference_label
from beatneat.ui.review_removals import proposal_clears, removal_summary, removed
from beatneat.ui.review_title_label import ReviewTitleLabel
from beatneat.ui.window_controller import WindowController

if TYPE_CHECKING:
    pass

# The comparison's grid columns. 0.8.58 (owner): Keep sits on the left, just before Now; the
# change mark stays in the narrow first column.
MARKER_COLUMN: Final = 0
KEEP_COLUMN: Final = 1
NOW_COLUMN: Final = 2
PROPOSED_COLUMN: Final = 3


_SUMMARY_NAMES = {
    "title": review_text.FIELD_TITLE,
    "artist": review_text.FIELD_ARTIST,
    "album": review_text.FIELD_ALBUM,
    "date": review_text.SUMMARY_DATE,
    "genre": review_text.FIELD_GENRE,
    "composer": review_text.FIELD_COMPOSER,
    "producer": review_text.FIELD_PRODUCER,
    "publisher": review_text.FIELD_PUBLISHER,
    "track": review_text.FIELD_TRACK,
    "disc": review_text.FIELD_DISC,
    "album artist": review_text.FIELD_ALBUM_ARTIST,
    "cover": review_text.SUMMARY_COVER,
    "folder": review_text.SUMMARY_FOLDER,
    "file name": review_text.SUMMARY_FILE,
}


def _summary_name(key: str) -> str:
    message = _SUMMARY_NAMES.get(key)
    return inline_field(message()) if message is not None else key


def proposal_summary_text(fields: Sequence[str], others: Sequence[str] = ()) -> str:
    """The Proposal card's summary of what Apply changes (0.8.60): the changed tag fields (the
    first two and how many more when there are over four), then the file name, the folder and
    the cover when Apply changes them ("Changes title, artist, file name and cover.")."""

    count = len(fields) + len(others)
    if not count:
        return review_text.SUMMARY_NONE()
    short = len(fields) > 4
    parts = [_summary_name(key) for key in (fields[:2] if short else fields)]
    if short:
        parts.append(review_text.SUMMARY_FIELDS(count=len(fields) - 2))
    parts.extend(_summary_name(key) for key in others)
    shown = (
        parts[0]
        if count == 1
        else review_text.JOIN_LAST(first=", ".join(parts[:-1]), last=parts[-1])
    )
    return review_text.CHANGE_LIST(items=shown)


@dataclass(frozen=True)
class _AlbumRead:
    epoch: int
    item: ReviewQueueItem
    candidate: CandidateRecord
    roots: tuple[Path, ...]
    result: Future[NamingMetadata]


class ReviewFieldsController(WindowController):
    """Runs Review's comparison rows and field locks and computes the values a write uses."""

    # 0.8.33: the selected file's path and the available library roots its last selection read
    # brought (the target-path preview of a field lock reuses them).
    _preview_roots: tuple[str, tuple[Path, ...]] | None = None
    _album_worker: ThreadPoolExecutor | None = None
    _album_timer: QTimer | None = None
    _album_read: _AlbumRead | None = None
    _after_folder: Callable[[], None] | None = None
    # 0.8.37 (part RP): the fields the field write policies keep for the shown proposal (field ->
    # what Review says), checked and disabled while it is shown.
    _policy_kept: dict[str, str] | None = None
    # 0.8.60: what the summary names besides the tags, as the comparison shows it:
    # the changed tag fields, and whether Apply renames the file and moves it to another folder.
    _summary_fields: tuple[str, ...] = ()
    _summary_removals: tuple[str, ...] = ()
    _summary_path: tuple[bool, bool] = (False, False)
    _date_choices: QComboBox | None = None
    _date_proposed: str | None = None
    _date_candidate_id: str | None = None

    def review_value(self, object_name: str) -> QLabel:
        value = ReviewComparisonLabel("—")
        value.setObjectName(object_name)
        value.setWordWrap(True)
        value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return value

    def build_comparison_pair(
        self, field_label: str, *, allow_keep_current: bool = True
    ) -> tuple[QWidget, QLabel, QLabel, QCheckBox]:
        """Build the Keep, Now and Proposed cells for one field (0.8.58: Keep on the left)."""
        spoken_field = "album artist" if field_label == "AlbumArtist" else field_label.lower()
        container = QWidget()
        container.setObjectName(f"{field_label.lower()}ComparisonPair")
        container.setProperty("proposalComparison", True)
        layout = self._comparison_columns(container)
        marker = QLabel("•")
        marker.setObjectName("proposalChangeMarker")
        marker.hide()
        layout.addWidget(marker, 0, MARKER_COLUMN)
        # The keyboard reaches Keep before the row's other controls, as it reads left to right.
        field_lock = QCheckBox()
        field_lock.setObjectName(f"lock{field_label}FieldCheckBox")
        field_lock.setAccessibleName(f"Keep current {spoken_field}")
        field_lock.setMinimumSize(24, 24)
        keep_tip = (
            f"Keep the current {spoken_field} for this file. Approve saves this choice "
            "in the durable decision and exact Apply manifest."
        )
        field_lock.setToolTip(keep_tip)
        # 0.8.58: a new selection gives it back this tooltip (a field policy's reason replaces
        # it while the policy keeps the field); it was left empty after the first selection.
        field_lock.setProperty("keepToolTip", keep_tip)
        field_lock.setEnabled(False)
        field_lock.toggled.connect(self._on_field_lock_changed)
        field_lock.setProperty("allowsKeep", allow_keep_current)
        field_lock.hide()
        layout.addWidget(field_lock, 0, KEEP_COLUMN, Qt.AlignmentFlag.AlignHCenter)
        current_value = self.review_value(f"current{field_label}Value")
        current_value.setAccessibleName(f"Current {spoken_field}")
        current_value.setProperty("proposalNow", True)
        layout.addWidget(current_value, 0, NOW_COLUMN)
        proposed_value: QLabel
        if field_label in {"Title", "Album"}:
            fold = QPushButton()
            fold.setObjectName(
                "reviewWholeTitleButton"
                if field_label == "Title"
                else "reviewWholeAlbumTitleButton"
            )
            fold.setProperty("kind", "secondary")
            layout.addWidget(fold, 1, NOW_COLUMN, 1, 2, Qt.AlignmentFlag.AlignLeft)
            proposed_value = ReviewTitleLabel(fold)
            proposed_value.setObjectName(f"proposed{field_label}Value")
            proposed_value.setWordWrap(True)
        else:
            proposed_value = self.review_value(f"proposed{field_label}Value")
        proposed_value.setAccessibleName(f"Proposed {spoken_field}")
        proposed_value.setProperty("proposalNew", True)
        layout.addWidget(proposed_value, 0, PROPOSED_COLUMN)
        for value in (current_value, proposed_value):
            value.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            value.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        if field_label != "Filename":
            policy_lock = QLabel("🔒")
            policy_lock.setObjectName("proposalPolicyLock")
            policy_lock.setAccessibleName("Locked by your field policy")
            policy_lock.hide()
            layout.addWidget(policy_lock, 0, KEEP_COLUMN, Qt.AlignmentFlag.AlignHCenter)
            policy = QLabel()
            policy.setObjectName(f"{field_label.lower()}PolicyReason")
            policy.setProperty("proposalPolicyReason", True)
            policy.setWordWrap(True)
            policy.setTextFormat(Qt.TextFormat.RichText)
            policy.setTextInteractionFlags(
                Qt.TextInteractionFlag.LinksAccessibleByMouse
                | Qt.TextInteractionFlag.LinksAccessibleByKeyboard
            )
            policy.linkActivated.connect(
                lambda _href, label=policy: self._window.navigation_controller.setup_open_settings(
                    str(label.property("policySetting"))
                )
            )
            policy.hide()
            layout.addWidget(policy, 2, KEEP_COLUMN, 1, 3)

        return container, current_value, proposed_value, field_lock

    @staticmethod
    def _comparison_columns(container: QWidget) -> QGridLayout:
        layout = QGridLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.setColumnMinimumWidth(MARKER_COLUMN, 8)
        keep_width = max(35, container.fontMetrics().horizontalAdvance(review_text.KEEP_VALUE()))
        if viewing_draft():
            # The heading is semibold. Give the same column to every row, so
            # the checkboxes line up even when the caption is much longer.
            font = QFont(container.font())
            font.setWeight(QFont.Weight.DemiBold)
            keep_width = max(
                keep_width, QFontMetrics(font).horizontalAdvance(review_text.KEEP_VALUE())
            )
            layout.setHorizontalSpacing(10)
        layout.setColumnMinimumWidth(KEEP_COLUMN, keep_width)
        # Room for a usual word: a value wraps between words, never inside one (0.9.10).
        word = container.fontMetrics().averageCharWidth() * 11
        for column in (NOW_COLUMN, PROPOSED_COLUMN):
            layout.setColumnStretch(column, 1)
            layout.setColumnMinimumWidth(column, word)
        return layout

    def comparison_header(self) -> QWidget:
        header = QWidget()
        header.setObjectName("proposalComparisonHeader")
        header.setProperty("proposalComparison", True)
        layout = self._comparison_columns(header)
        for column, name, title in (
            (KEEP_COLUMN, "Keep", review_text.KEEP_VALUE()),
            (NOW_COLUMN, "Now", review_text.NOW()),
            (PROPOSED_COLUMN, "Proposed", review_text.PROPOSED()),
        ):
            label = QLabel(title)
            label.setObjectName(f"proposalColumnHeading{name}")
            label.setProperty("proposalColumnHeading", True)
            alignment = (
                Qt.AlignmentFlag.AlignHCenter if column == KEEP_COLUMN else Qt.AlignmentFlag(0)
            )
            layout.addWidget(label, 0, column, alignment)
        return header

    @staticmethod
    def set_comparison_pair_changed(
        proposed_value: QLabel,
        *,
        changed: bool,
        approved: bool = False,
        values: tuple[str | None, str | None] | None = None,
        removal: bool = False,
    ) -> None:
        """Mark a proposed-value label so the stylesheet highlights it when it differs."""
        row = proposed_value.parentWidget()
        layout = None if row is None else row.layout()
        kept = False
        old, new = ("", "") if values is None else tuple(value or "" for value in values)
        kind = describe_difference(old, new) if changed else "same"
        old_runs, new_runs = difference_runs(old, new) if kind != "same" else ((), ())
        if removal:
            # The label already has the field's accessible name. Read the action as well.
            proposed_value.setAccessibleDescription(proposed_value.text())
        elif isinstance(proposed_value, ReviewComparisonLabel) and (
            values is not None or not changed
        ):
            proposed_value.set_difference(new, new_runs, difference_label(kind))
        if row is not None and isinstance(layout, QGridLayout):
            marker = row.findChild(QLabel, "proposalChangeMarker")
            now = grid_widget(layout, 0, NOW_COLUMN)
            keep = row.findChild(QCheckBox)
            kept = keep is not None and keep.isChecked()
            if isinstance(proposed_value, ReviewComparisonLabel):
                proposed_value.set_kept(changed and kept)
            if marker is not None:
                marker.setVisible(changed)
            if isinstance(now, QLabel):
                now.setWordWrap(True)
                now.setToolTip(f"<qt>{escape(now.text())}</qt>")
                if isinstance(now, ReviewComparisonLabel):
                    now.set_difference(old, old_runs)
                diff = changed and not kept
                if now.property("proposalDiff") != diff:
                    now.setProperty("proposalDiff", diff)
                    now.style().unpolish(now)
                    now.style().polish(now)
            if keep is not None:
                keep.setVisible(
                    changed
                    and keep.property("allowsKeep") is True
                    and keep.property("policyLocked") is not True
                )
            proposed_value.setVisible(changed)
            if isinstance(proposed_value, ReviewTitleLabel):
                proposed_value.show_fold_control(changed)
        # Remove inactive dynamic properties instead of leaving a false value behind. Some
        # Windows Qt styles retain the previous selector palette across rapid row changes.
        restyle = False
        for name, value in (
            ("changed", True if changed else None),
            ("proposalKept", True if changed and kept else None),
            ("approved", True if changed and approved and not kept else None),
        ):
            if proposed_value.property(name) != value:
                proposed_value.setProperty(name, value)
                restyle = True
        if not restyle:
            return
        style = proposed_value.style()
        if style is not None:
            style.unpolish(proposed_value)
            style.polish(proposed_value)
        proposed_value.update()

    def show_selected_approval_feedback(self) -> None:
        """Mark approved values without waiting for a queue rebuild."""

        page = self._window.review_page
        for proposed_value in (
            page.review_path_value,
            page.proposed_title_value,
            page.proposed_artist_value,
            page.proposed_album_value,
            page.proposed_date_value,
            page.proposed_genre_value,
            page.proposed_composer_value,
            page.proposed_producer_value,
            page.proposed_publisher_value,
            page.target_path_preview_value,
        ):
            # Genre chips, a date picker or an inline editor can own this grid cell.
            # Reapplying the comparison to a hidden label would show it underneath them.
            if proposed_value.property("changed") is True and not proposed_value.isHidden():
                self.set_comparison_pair_changed(
                    proposed_value,
                    changed=True,
                    approved=True,
                )
        page.proposed_genre_chips.set_approved(not page.lock_genre_field_checkbox.isChecked())
        if (
            self._window.review_selection.artwork_candidate is not None
            and not page.keep_current_artwork_checkbox.isChecked()
        ):
            self._window.artwork_lookup_controller.render_proposed_cover_art(
                self._window.review_selection.artwork_candidate,
                approved=True,
                payload=self._window.review_selection.artwork_payload,
            )

    def reset_field_locks(self, *, enabled: bool = False) -> None:
        """Clear file-scoped Review locks so they can never leak to another selection."""

        page = self._window.review_page
        for field_lock in (
            page.lock_filename_field_checkbox,
            page.lock_title_field_checkbox,
            page.lock_artist_field_checkbox,
            page.lock_album_field_checkbox,
            page.lock_date_field_checkbox,
            page.lock_genre_field_checkbox,
            page.lock_composer_field_checkbox,
            page.lock_producer_field_checkbox,
            page.lock_publisher_field_checkbox,
            *self._release_keep_controls().values(),
        ):
            field_lock.blockSignals(True)
            field_lock.setChecked(False)
            field_lock.setEnabled(enabled)
            field_lock.setToolTip(str(field_lock.property("keepToolTip") or ""))
            field_lock.setAccessibleDescription("")
            self._show_policy_reason(field_lock, "")
            field_lock.blockSignals(False)
        self._policy_kept = None
        self._date_candidate_id = None
        self._date_proposed = None
        if self._date_choices is not None:
            self._date_choices.hide()
        page.current_genre_chips.set_genres(())
        page.proposed_genre_chips.set_genres(())
        page.proposed_genre_chips.set_approved(False)
        page.review_genre_choice_note.hide()

    def set_field_locks_enabled(self, enabled: bool) -> None:
        page = self._window.review_page
        enabled = enabled and page.review_inline_values.target is None
        for field_lock in (
            page.lock_filename_field_checkbox,
            page.lock_title_field_checkbox,
            page.lock_artist_field_checkbox,
            page.lock_album_field_checkbox,
            page.lock_date_field_checkbox,
            page.lock_genre_field_checkbox,
            page.lock_composer_field_checkbox,
            page.lock_producer_field_checkbox,
            page.lock_publisher_field_checkbox,
            *self._release_keep_controls().values(),
        ):
            field_lock.setEnabled(enabled)
        # 0.8.37 (part RP): a field the policies keep stays kept.
        for name, kept in (self._policy_kept or {}).items():
            checkbox = self._field_lock(name)
            if checkbox is not None:
                checkbox.setEnabled(False)
                checkbox.setToolTip(kept)

    def restore_field_locks_from_approval(
        self,
        item: ReviewQueueItem,
        candidate: CandidateRecord,
        approval: ReviewDecisionRecord | None,
    ) -> None:
        """Restore durable Keep current choices from the latest approval snapshot."""

        page = self._window.review_page
        current = self._window.review_selection.current_tags
        current_composer = item.current_composer if current is None else current.composer
        current_producer = item.current_producer if current is None else current.producer
        current_publisher = item.current_publisher if current is None else current.publisher
        candidate_date = self._candidate_date_comparison(item, candidate).proposed
        pairs = (
            (
                page.lock_title_field_checkbox,
                item.current_title,
                candidate.title,
                None if approval is None else approval.proposed_title,
            ),
            (
                page.lock_artist_field_checkbox,
                item.current_artist,
                candidate.artist,
                None if approval is None else approval.proposed_artist,
            ),
            (
                page.lock_album_field_checkbox,
                item.current_album,
                candidate.album or item.current_album,
                None if approval is None else approval.proposed_album,
            ),
            (
                page.lock_date_field_checkbox,
                item.current_date,
                candidate_date,
                None if approval is None else approval.proposed_date,
            ),
            (
                page.lock_genre_field_checkbox,
                item.current_genre,
                candidate.genre or item.current_genre,
                None if approval is None else approval.proposed_genre,
            ),
            (
                page.lock_composer_field_checkbox,
                current_composer,
                candidate.composer or current_composer,
                None if approval is None else approval.proposed_composer,
            ),
            (
                page.lock_producer_field_checkbox,
                current_producer,
                candidate.producer or current_producer,
                None if approval is None else approval.proposed_producer,
            ),
            (
                page.lock_publisher_field_checkbox,
                current_publisher,
                candidate.publisher or current_publisher,
                None if approval is None else approval.proposed_publisher,
            ),
        )
        # Start with editable keeps. A saved decision for this song restores its own choices.
        trust = bool(item.trusted_tag_folder and approval is None)
        for field_lock, current_value, candidate_value, approved_value in pairs:
            kept = bool(
                approval is not None
                and review_values_differ(current_value, candidate_value)
                # A kept value may be recorded with its look-alike punctuation repaired.
                and not review_values_differ(
                    kept_value_as_approved(current_value, approved_value), approved_value
                )
            )
            if approval is None and field_lock is page.lock_date_field_checkbox:
                kept = default_review_date_choice() == "file" and bool(
                    self._candidate_date_comparison(item, candidate).choices
                )
            field_lock.blockSignals(True)
            field_lock.setChecked(kept or trust)
            field_lock.blockSignals(False)
        page.lock_filename_field_checkbox.blockSignals(True)
        page.lock_filename_field_checkbox.setChecked(
            False if approval is None else approval.keep_current_filename
        )
        page.lock_filename_field_checkbox.blockSignals(False)
        keeps = (
            frozenset() if approval is None else release_fields_kept(approval.kept_release_values)
        )
        for name, checkbox in self._release_keep_controls().items():
            checkbox.blockSignals(True)
            checkbox.setChecked(trust or name in keeps)
            checkbox.blockSignals(False)
        self.apply_field_policy_locks(
            item, candidate, current_values=(current_composer, current_producer, current_publisher)
        )
        if approval is None:
            for name, day in item.own_edits:
                edit_box = self._field_lock(name) or self._release_keep_controls().get(name)
                if edit_box is None or name in (self._policy_kept or {}):
                    continue
                reason = choices.OWN_EDIT(day=day)
                edit_box.blockSignals(True)
                edit_box.setChecked(True)
                edit_box.setToolTip(reason)
                edit_box.setAccessibleDescription(reason)
                self._show_policy_reason(edit_box, reason)
                edit_box.blockSignals(False)
        genre = self.proposed_supplemental_values(item, candidate)[0]
        available = self._suggested_genres(genre)
        included = frozenset(available)
        # 0.8.65: the current genres the approval kept beside the proposed ones (none for a
        # proposal not approved yet, so a choice never carries over from another track).
        kept_current: frozenset[str] = frozenset()
        if approval is not None:
            approved = {genre_key(name) for name in self._suggested_genres(approval.proposed_genre)}
            included = frozenset(name for name in available if genre_key(name) in approved)
            offered, _reasons = self._genre_keep_choices(self._current_genres(item), available)
            kept_current = frozenset(
                name
                for name in offered
                if all(genre_key(part) in approved for part in self._suggested_genres(name))
            )
        page.proposed_genre_chips.set_genres(available, included=included)
        page.current_genre_chips.set_kept(kept_current)

    def _suggested_genres(self, value: str | None) -> tuple[str, ...]:
        return GenrePolicy.from_settings(self._window._user_settings).parts(value)

    # -- keeping current genres one by one (0.8.65) ------------------------------------------

    _current_genre_chips_wired = False

    def _current_genres(self, item: ReviewQueueItem) -> tuple[str, ...]:
        """The file's genres as the Genre row's Now side shows them."""

        current_tags = self._window.review_selection.current_tags
        if current_tags is None or not current_tags.genres:
            return split_genre_values((item.current_genre,))
        return tuple(current_tags.genres)

    def _genre_keep_choices(
        self, current_genres: tuple[str, ...], proposed_genres: tuple[str, ...]
    ) -> tuple[frozenset[str], dict[str, str]]:
        """The current genres that may be kept one by one beside the proposed ones, and why
        each of the others may not: a genre already proposed could only be
        added twice, and a junk genre is never offered."""

        policy = GenrePolicy.from_settings(self._window._user_settings)
        proposed_keys = {genre_key(name) for name in proposed_genres}
        offered: set[str] = set()
        reasons: dict[str, str] = {}
        for name in current_genres:
            written = policy.parts(name)
            if not written:
                reasons[name] = (
                    "on your junk genres list, so it is never kept"
                    if policy.is_junk(name)
                    else "names no genre, so it is not kept"
                )
            elif all(genre_key(part) in proposed_keys for part in written):
                reasons[name] = "already among the proposed genres"
            else:
                offered.add(name)
        return frozenset(offered), reasons

    def kept_current_genres(self, proposed_genres: tuple[str, ...]) -> tuple[str, ...]:
        """The current genres kept one by one, as a write carries them (merged, in their usual
        spelling), without any that is among the proposed genres: they follow the proposed
        ones in the approved value."""

        policy = GenrePolicy.from_settings(self._window._user_settings)
        keys = {genre_key(name) for name in proposed_genres}
        kept: list[str] = []
        for name in self._window.review_page.current_genre_chips.kept_genres():
            for part in policy.parts(name):
                key = genre_key(part)
                if key not in keys:
                    keys.add(key)
                    kept.append(part)
        return tuple(kept)

    def _one_genre_per_track(self) -> bool:
        return GenrePolicy.from_settings(self._window._user_settings).values == "single"

    @Slot()
    def on_current_genre_choice_changed(self) -> None:
        """A current genre was kept or dropped. With one genre per track, the one kept last
        replaces the proposal (and any other kept one)."""

        page = self._window.review_page
        chips = page.current_genre_chips
        kept = chips.kept_genres()
        if self._one_genre_per_track() and kept:
            last = chips.last_toggled if chips.last_toggled in kept else kept[0]
            chips.set_kept(frozenset({last}))
            page.proposed_genre_chips.deselect_all()
        self._on_field_lock_changed(False)

    def _release_keep_controls(self) -> dict[str, QCheckBox]:
        page = self._window.review_page
        return {
            "album_artist": page.lock_album_artist_field_checkbox,
            "track": page.lock_track_field_checkbox,
            "disc": page.lock_disc_field_checkbox,
        }

    def kept_release_fields(self) -> frozenset[str]:
        return frozenset(
            name for name, box in self._release_keep_controls().items() if box.isChecked()
        )

    @staticmethod
    def current_positions(item: ReviewQueueItem) -> Positions:
        return (
            *normalize_position(item.current_track_number, item.current_track_total),
            *normalize_position(item.current_disc_number, item.current_disc_total),
        )

    def proposed_positions(
        self, item: ReviewQueueItem, candidate: CandidateRecord, album: str | None
    ) -> Positions:
        if (
            item.top_candidate_id == candidate.id
            and item.proposed_positions is not None
            and album == (item.proposed_album or item.current_album)
        ):
            return item.proposed_positions
        positions, _ = written_positions(
            self._window._user_settings.album_change_track_numbers,
            album_changed=metadata_values_differ(item.current_album, album),
            researched=CandidateReleaseContext(
                candidate.album,
                candidate.album_artist,
                candidate.release_track_number,
                candidate.release_track_total,
                candidate.release_disc_number,
                candidate.release_disc_total,
                candidate.provider,
            ),
            current=self.current_positions(item),
            keep_unverified=True,
        )
        return with_cleared_positions(positions, proposal_clears(item, candidate))

    def effective_positions(
        self, item: ReviewQueueItem, candidate: CandidateRecord, album: str | None
    ) -> Positions:
        page = self._window.review_page
        current = self.current_positions(item)
        proposed = self.proposed_positions(item, candidate, album)
        return (
            *(current[:2] if page.lock_track_field_checkbox.isChecked() else proposed[:2]),
            *(current[2:] if page.lock_disc_field_checkbox.isChecked() else proposed[2:]),
        )

    def _field_lock(self, name: str) -> QCheckBox | None:
        """The Keep current checkbox of one managed field."""

        page = self._window.review_page
        return {
            "title": page.lock_title_field_checkbox,
            "artist": page.lock_artist_field_checkbox,
            "album": page.lock_album_field_checkbox,
            "date": page.lock_date_field_checkbox,
            "genre": page.lock_genre_field_checkbox,
            "composer": page.lock_composer_field_checkbox,
            "producer": page.lock_producer_field_checkbox,
            "publisher": page.lock_publisher_field_checkbox,
        }.get(name)

    @staticmethod
    def _show_policy_reason(
        checkbox: QCheckBox, message: str, *, setting: str = "", locked: bool = False
    ) -> None:
        checkbox.setProperty("policyLocked", locked)
        row = checkbox.parentWidget()
        if row is None:
            return
        icon = row.findChild(QLabel, "proposalPolicyLock")
        if icon is not None:
            icon.setVisible(locked)
        field = row.objectName().removesuffix("ComparisonPair")
        policy = row.findChild(QLabel, f"{field}PolicyReason")
        if policy is not None:
            policy.setProperty("policySetting", setting)
            policy.setText(
                f'{escape(message)} <a href="policy">{escape(review_text.QUEUE_POLICY())}</a>'
                if message and setting
                else escape(message)
            )
            policy.setVisible(bool(message))

    def apply_field_policy_locks(
        self,
        item: ReviewQueueItem,
        candidate: CandidateRecord,
        *,
        current_values: tuple[str | None, str | None, str | None] | None = None,
    ) -> dict[str, str]:
        """0.8.37 (part RP): check and disable the Keep current of each field the field write
        policies keep for this proposal, each saying "kept by your field policy" and why; and,
        when the proposal moves the track to another album whose date a policy keeps, say that
        Approve needs the album kept. Returns the kept fields and their words."""

        from beatneat.application.field_policies import decision_for

        settings = self._window._user_settings
        composer, producer, publisher = current_values or (
            item.current_composer,
            item.current_producer,
            item.current_publisher,
        )
        decision = decision_for(
            settings,
            {
                "title": item.current_title,
                "artist": item.current_artist,
                "album": item.current_album,
                "date": item.current_date,
                "genre": item.current_genre,
                "composer": composer,
                "producer": producer,
                "publisher": publisher,
            },
            {
                "title": candidate.title,
                "artist": candidate.artist,
                "album": candidate.album or item.current_album,
                "date": candidate.original_release_date
                or candidate.release_date
                or item.current_date,
                "genre": candidate.genre or item.current_genre,
                "composer": candidate.composer or composer,
                "producer": candidate.producer or producer,
                "publisher": candidate.publisher or publisher,
            },
            candidate,
        )
        kept = {entry.name: entry.text for entry in decision.kept}
        for name in (
            "title",
            "artist",
            "album",
            "date",
            "genre",
            "composer",
            "producer",
            "publisher",
        ):
            checkbox = self._field_lock(name)
            if checkbox is None:
                continue
            words = kept.get(name, "")
            if name == "album" and decision.hold:
                hold = f"{decision.hold}. Keep the album to approve the other fields."
                self._show_policy_reason(checkbox, hold, setting="field_policy_date")
                checkbox.setToolTip(hold)
                continue
            self._show_policy_reason(
                checkbox,
                f"{words}." if words else "",
                setting=f"field_policy_{name}",
                locked=bool(words),
            )
            if not words:
                continue
            checkbox.blockSignals(True)
            checkbox.setChecked(True)
            checkbox.setEnabled(False)
            checkbox.setToolTip(words)
            checkbox.blockSignals(False)
        self._policy_kept = kept or None
        return kept

    def _all_metadata_changes_are_explicitly_kept(
        self, item: ReviewQueueItem, candidate: CandidateRecord
    ) -> bool:
        """Return whether every actual candidate change has Keep current selected."""

        page = self._window.review_page
        current = self._window.review_selection.current_tags
        current_composer = item.current_composer if current is None else current.composer
        current_producer = item.current_producer if current is None else current.producer
        current_publisher = item.current_publisher if current is None else current.publisher
        title, artist, album, _album_artist, date = self.proposed_review_values(item, candidate)
        current_genres = (
            split_genre_values((item.current_genre,)) if current is None else current.genres
        )
        proposed_genres = self._suggested_genres(candidate.genre or item.current_genre)
        clears = proposal_clears(item, candidate)
        changes_and_locks = (
            (
                page.target_path_preview_value.property("filenameWouldChange") is True,
                page.lock_filename_field_checkbox,
            ),
            (
                review_values_differ(item.current_title, title),
                page.lock_title_field_checkbox,
            ),
            (
                review_values_differ(item.current_artist, artist),
                page.lock_artist_field_checkbox,
            ),
            (
                review_values_differ(item.current_album, album),
                page.lock_album_field_checkbox,
            ),
            (
                review_values_differ(item.current_date, date),
                page.lock_date_field_checkbox,
            ),
            (
                "genre" in clears or (bool(proposed_genres) and current_genres != proposed_genres),
                page.lock_genre_field_checkbox,
            ),
            ("track" in clears, page.lock_track_field_checkbox),
            ("disc" in clears, page.lock_disc_field_checkbox),
            (
                review_values_differ(current_composer, candidate.composer or current_composer),
                page.lock_composer_field_checkbox,
            ),
            (
                review_values_differ(current_producer, candidate.producer or current_producer),
                page.lock_producer_field_checkbox,
            ),
            (
                review_values_differ(current_publisher, candidate.publisher or current_publisher),
                page.lock_publisher_field_checkbox,
            ),
        )
        changed = tuple(pair for pair in changes_and_locks if pair[0])
        date_kept = bool(
            item.current_date and self.review_date_choice(candidate) == item.current_date
        )
        return (bool(changed) or date_kept) and all(
            field_lock.isChecked() for _differs, field_lock in changed
        )

    def all_proposed_changes_are_explicitly_kept(
        self, item: ReviewQueueItem, candidate: CandidateRecord
    ) -> bool:
        """Return whether every visible proposal has an explicit Keep current choice."""

        metadata_or_filename_kept = self._all_metadata_changes_are_explicitly_kept(item, candidate)
        artwork_proposed = self._window.review_selection.artwork_candidate is not None
        artwork_kept = (
            not artwork_proposed
            or self._window.review_page.keep_current_artwork_checkbox.isChecked()
        )
        has_any_proposal = metadata_or_filename_kept or artwork_proposed
        return bool(
            has_any_proposal
            and not self.waiting_for_folder()
            and not self._window.review_selection.candidate_has_metadata_changes
            and not self.selected_target_path_has_change()
            and artwork_kept
        )

    def nothing_is_proposed(self, item: ReviewQueueItem, candidate: CandidateRecord) -> bool:
        """0.8.65: the waiting proposal changes no tag and no file name or folder, and no cover
        is included: all there is to approve is the file as it is (**Approve as is**).

        A proposal whose every change a Keep box holds back is the same.
        It was approved with nothing to write and stayed in Review as approved. It
        now leaves Review as Up to date. ``candidate`` is the proposal shown."""

        del candidate  # the comparison shown (candidate_has_metadata_changes) is the proposal's
        cover_included = (
            self._window.review_selection.artwork_candidate is not None
            and not self._window.review_page.keep_current_artwork_checkbox.isChecked()
        )
        return bool(
            item.decision_state == ReviewState.REQUIRED.value
            and not self.waiting_for_folder()
            and not self._window.review_selection.candidate_has_metadata_changes
            and not self.selected_target_path_has_change()
            and not cover_included
        )

    def proposed_review_values(
        self, item: ReviewQueueItem, candidate: CandidateRecord
    ) -> tuple[str | None, str | None, str | None, str | None, str | None]:
        """Return researched values with the normal spelling and missing-value rules."""

        applied_snapshot = bool(
            item.candidate_status == "applied" and item.top_candidate_id == candidate.id
        )
        # 0.7.25: a researched value that only drops the file's diacritics keeps the file's
        # spelling, as every approval does; so does an artist credit that only drops the file's
        # edge punctuation (0.7.26) and a title that only loses capitals, spaces or punctuation
        # (0.7.32). The values written to a byte-identical twin are applied exactly (0.7.36).
        twin_values = candidate.provider == WRITTEN_TWIN_PROVIDER
        # 0.8.37 (part LA, research_punctuation): research's typographic marks in a title or an
        # album shown as the plain ASCII marks the approval records.
        settings = getattr(self._window, "_user_settings", None)
        plain = settings is None or settings.research_punctuation == "plain"
        candidate_title = (
            item.proposed_title
            if applied_snapshot
            else candidate.title
            if twin_values
            else with_file_spelling(
                item.current_title, candidate.title, title=True, plain_punctuation=plain
            )
        )
        candidate_artist = (
            item.proposed_artist
            if applied_snapshot
            else candidate.artist
            if twin_values
            else self._shown_artist(item, candidate)
        )
        candidate_album = (
            item.proposed_album
            if applied_snapshot
            else candidate.album
            if twin_values
            else with_file_spelling(item.current_album, candidate.album, plain_punctuation=plain)
        )
        candidate_date = (
            item.proposed_date if applied_snapshot else self._proposed_review_date(item, candidate)
        )
        release_credit = candidate.album_artist
        candidate_album_artist = (
            item.proposed_album_artist
            if item.top_candidate_id == candidate.id and item.proposed_album_artist is not None
            else release_credit
            if release_credit
            and (
                candidate.provider == MANUAL_VALUES_PROVIDER
                or release_credit.casefold() == "various artists"
            )
            else candidate_artist
        )
        spelling = "when_decided" if settings is None else settings.write_display_only_spelling
        return (
            keep_file_display_spelling(item.current_title, candidate_title, spelling),
            keep_file_display_spelling(item.current_artist, candidate_artist, spelling),
            keep_file_display_spelling(item.current_album, candidate_album, spelling)
            or item.current_album,
            keep_file_display_spelling(item.current_album_artist, candidate_album_artist, spelling),
            None
            if "date" in proposal_clears(item, candidate)
            else candidate_date or item.current_date,
        )

    def _shown_artist(self, item: ReviewQueueItem, candidate: CandidateRecord) -> str | None:
        """0.9.10: a waiting proposal's artist in the spelling its approval records: the row's
        own, and for another candidate of the track what was read with it."""

        researched = with_file_spelling(item.current_artist, candidate.artist, credit=True)
        if item.review_state == ReviewState.APPROVED.value or item.candidate_status == "applied":
            return researched
        if item.top_candidate_id == candidate.id:
            return researched if item.researched_artist is None else item.proposed_artist
        selection = self._window.review_selection
        spelled = selection.artist_spelling if selection.candidate_id == candidate.id else None
        return spelled or researched

    def effective_review_values(
        self, item: ReviewQueueItem, candidate: CandidateRecord
    ) -> tuple[str | None, str | None, str | None, str | None, str | None]:
        """Return the exact managed metadata values selected for Apply."""

        page = self._window.review_page
        candidate_title, candidate_artist, candidate_album, candidate_album_artist, date = (
            self.proposed_review_values(item, candidate)
        )
        title = (
            item.current_title if page.lock_title_field_checkbox.isChecked() else candidate_title
        )
        artist = (
            item.current_artist if page.lock_artist_field_checkbox.isChecked() else candidate_artist
        )
        album = (
            item.current_album if page.lock_album_field_checkbox.isChecked() else candidate_album
        )
        album_artist = (
            item.current_album_artist
            if page.lock_album_artist_field_checkbox.isChecked()
            else self._album_artist_with_keeps(candidate_album_artist)
        )
        album_date = item.current_date if page.lock_date_field_checkbox.isChecked() else date
        return title, artist, album, album_artist, album_date

    def _album_artist_with_keeps(self, proposed: str | None) -> str | None:
        page = self._window.review_page
        keep_album = page.lock_album_field_checkbox.isChecked()
        keep_artist = page.lock_artist_field_checkbox.isChecked()
        choice = "both" if keep_album and keep_artist else "album" if keep_album else "artist"
        if keep_album or keep_artist:
            return self._window.review_selection.album_artist_keeps.get(choice, proposed)
        return proposed

    def converged_approval_values(
        self,
        item: ReviewQueueItem,
        candidate: CandidateRecord,
        artist: str | None,
        album: str | None,
        *,
        lock_artist: bool | None = None,
        lock_album: bool | None = None,
    ) -> tuple[str | None, str | None]:
        """The artist and album title an approval records, as the automation service records
        them: the credit in the authority's or the Library's spelling (0.7.90 part B,
        ``approved_credit_spelling``; a credited name stays, 0.7.91 ruling bd) and the album in
        the spelling the Library's other copies of it use (0.7.91, ``approved_album_spelling``).
        Locked fields and a written twin's values are kept exactly. Apply then writes exactly
        the approved values, as the transaction's durable authority requires.

        0.8.20: ``lock_artist`` and ``lock_album`` are the field locks read on the GUI thread, for
        a call from a job's worker (None: read them here, on the GUI thread)."""

        if candidate.provider == WRITTEN_TWIN_PROVIDER:
            return artist, album
        settings = self._window._user_settings
        if lock_artist is None:
            lock_artist = self._window.review_page.lock_artist_field_checkbox.isChecked()
        if lock_album is None:
            lock_album = self._window.review_page.lock_album_field_checkbox.isChecked()
        try:
            if artist and not lock_artist:
                # 0.9.8: an act written in an alphabet you don't read takes its name in yours
                # (artist_names_alphabet), as the automation service's approvals do: only the
                # candidate's own MusicBrainz artists.
                factory = self._window._session_factory
                spellings = alphabet_preferred(
                    factory,
                    settings,
                    PreferredSpellings.of(
                        preferred_spellings(settings.artist_name_preferred_spellings)
                    ),
                    authority=authority_keys(factory),
                )
                if could_convert(artist, spellings):
                    names = alphabet_names(factory, settings)

                    def candidate_ids() -> frozenset[str]:
                        with factory() as session:
                            return candidate_artist_ids(session, candidate.id)

                    spellings = for_candidate(
                        spellings, candidate_ids, None if names is None else names.merges
                    )
                # 0.9.10: your own pick, then the band's preferred spelling, then the name in
                # your alphabet, as the automation service records them.
                chosen = chosen_credit(
                    artist, spellings, ArtistNameAuthorityStore(factory).own_pick
                )
                artist = (
                    chosen.name
                    if chosen is not None
                    else converged_credit(
                        alphabet_credit(artist, spellings),
                        session_factory=self._window._session_factory,
                        cache=self._window._library_spelling_cache(),
                        use_library=settings.approved_credit_spelling == "library",
                        current=(item.current_album_artist, item.current_artist),
                        keep_credited_names=settings.album_choice_credited_name == "credited_name",
                        # 0.7.92: a file-name credit takes the Library's spelling.
                        file_name_credit=credit_from_file_name(
                            candidate.provider,
                            getattr(candidate, "artist", None),
                            Path(item.path) if getattr(item, "path", None) else None,
                        ),
                        # 0.7.95 (ruling cg): an act the release bills shorter keeps that billing.
                        keep_billing=settings.artist_name_release_billing == "release_credit",
                    )
                )
            if (
                album
                and not (lock_album or lock_artist)
                and settings.approved_album_spelling == "library_majority"
            ):
                album = converged_album_spelling(
                    album,
                    candidate.album_artist or artist,
                    session_factory=self._window._session_factory,
                    cache=self._window._library_album_cache(),
                    release_group_id=candidate.release_group_id,
                    inventory_id=candidate.inventory_record_id,
                    current=(item.current_album, item.current_album_artist),
                    keep_billing=settings.artist_name_release_billing == "release_credit",
                ).album
        except (SQLAlchemyError, OSError, ValueError):
            return artist, album
        return artist, album

    def proposed_supplemental_values(
        self, item: ReviewQueueItem, candidate: CandidateRecord
    ) -> tuple[str | None, str | None, str | None, str | None]:
        current = self._window.review_selection.current_tags
        current_genre = (
            item.current_genre if current is None else (current.genre or item.current_genre)
        )
        current_composer = None if current is None else current.composer
        current_producer = None if current is None else current.producer
        current_publisher = None if current is None else current.publisher
        applied_snapshot = bool(
            item.candidate_status == "applied" and item.top_candidate_id == candidate.id
        )
        return (
            None
            if "genre" in proposal_clears(item, candidate)
            else (item.proposed_genre if applied_snapshot else candidate.genre) or current_genre,
            (item.proposed_composer if applied_snapshot else candidate.composer)
            or current_composer,
            (item.proposed_producer if applied_snapshot else candidate.producer)
            or current_producer,
            (item.proposed_publisher if applied_snapshot else candidate.publisher)
            or current_publisher,
        )

    def effective_supplemental_values(
        self, item: ReviewQueueItem, candidate: CandidateRecord
    ) -> tuple[str | None, str | None, str | None, str | None]:
        page = self._window.review_page
        current = self._window.review_selection.current_tags
        genre, composer, producer, publisher = self.proposed_supplemental_values(item, candidate)
        current_genre = (
            item.current_genre
            if current is None
            else (";".join(current.genres) or current.genre or item.current_genre)
        )
        if page.lock_genre_field_checkbox.isChecked():
            genre = current_genre
        elif proposed_genres := self._suggested_genres(genre):
            # 0.8.65: the proposed genres first, then the current ones kept beside them.
            genre = (
                ";".join(
                    (
                        *page.proposed_genre_chips.selected_genres(),
                        *self.kept_current_genres(proposed_genres),
                    )
                )
                or current_genre
            )
        return (
            genre,
            (None if current is None else current.composer)
            if page.lock_composer_field_checkbox.isChecked()
            else composer,
            (None if current is None else current.producer)
            if page.lock_producer_field_checkbox.isChecked()
            else producer,
            (None if current is None else current.publisher)
            if page.lock_publisher_field_checkbox.isChecked()
            else publisher,
        )

    def effective_metadata_differs_from_latest_approval(
        self, item: ReviewQueueItem, candidate: CandidateRecord
    ) -> bool:
        """Return whether the displayed choices contain information not yet approved.

        0.8.20: a row whose file an Apply just renamed or moved is no longer in the
        inventory under its path until the queue is read again; it has nothing left to approve
        (the lookup's ValueError ended the Apply's completion slot early: no completion message,
        the status stuck at "Applying reviewed changes…").
        """

        # 0.8.33: the approval the shown candidate was read with (desktop application), unless
        # the row changed since; otherwise it is read here, as before.
        known, approved = self._window.review_selection_controller.shown_approval(
            item, candidate.id
        )
        if not known:
            try:
                with self._window._session_factory() as session:
                    approved = IdentificationReviewRepository(session).get_approved_decision(
                        Path(item.path), candidate.id
                    )
            except ValueError:
                return False
        if approved is None:
            return True
        title, artist, album, _album_artist, date = self.effective_review_values(item, candidate)
        genre, composer, producer, publisher = self.effective_supplemental_values(item, candidate)
        return (
            any(
                review_values_differ(previous, current)
                for previous, current in (
                    (approved.proposed_title, title),
                    (approved.proposed_artist, artist),
                    (approved.proposed_album, album),
                    (approved.proposed_date, date),
                    (approved.proposed_genre, genre),
                    (approved.proposed_composer, composer),
                    (approved.proposed_producer, producer),
                    (approved.proposed_publisher, publisher),
                )
            )
            or approved.keep_current_filename
            != self._window.review_page.lock_filename_field_checkbox.isChecked()
            or release_fields_kept(approved.kept_release_values) != self.kept_release_fields()
        )

    def _proposed_review_date(
        self, item: ReviewQueueItem, candidate: CandidateRecord
    ) -> str | None:
        if (
            item.review_state == ReviewState.APPROVED.value
            and item.top_candidate_id == candidate.id
        ):
            return item.proposed_date or item.current_date
        if selected := self.review_date_choice(candidate):
            return selected
        return self._candidate_date_comparison(item, candidate).proposed

    def _candidate_date_comparison(
        self, item: ReviewQueueItem, candidate: CandidateRecord
    ) -> ManualReviewDate:
        proposed = candidate.original_release_date or candidate.release_date
        if carries_exact_values(candidate.provider):
            return ManualReviewDate(proposed or item.current_date)
        return manual_review_date(
            item.current_date, proposed, (candidate.release_date, *candidate.date_evidence)
        )

    def review_date_choice(self, candidate: CandidateRecord) -> str | None:
        if self._date_candidate_id != candidate.id:
            return None
        return self.visible_date_choice()

    def visible_date_choice(self) -> str | None:
        if self._window.review_page.lock_date_field_checkbox.isChecked():
            return None
        if self._date_choices is not None and not self._date_choices.isHidden():
            date = self._date_choices.currentData()
            return date if isinstance(date, str) else None
        return self._date_proposed

    def _update_date_choices(self, item: ReviewQueueItem, candidate: CandidateRecord) -> None:
        choices = (
            ()
            if (
                carries_exact_values(candidate.provider)
                or item.review_state == ReviewState.APPROVED.value
                or item.candidate_status == "applied"
                or "date" in item.field_policy_kept
                or self._window._user_settings.field_policy_date
                in {"never_change", "fill_if_empty"}
            )
            else self._candidate_date_comparison(item, candidate).choices
        )
        same_candidate = self._date_candidate_id == candidate.id
        self._date_candidate_id = candidate.id if choices else None
        self._date_proposed = choices[1] if choices else None
        if len(choices) <= 2:
            if self._date_choices is not None:
                self._date_choices.hide()
            return
        label = self._window.review_page.proposed_date_value
        row = label.parentWidget()
        layout = None if row is None else row.layout()
        if row is None or not isinstance(layout, QGridLayout):
            return
        if self._date_choices is None:
            combo = QComboBox(row)
            combo.setObjectName("reviewProposedDateChoices")
            combo.setAccessibleName("Proposed date")
            combo.setToolTip(
                "Choose the date you want to approve, or check Keep to use the file's date."
            )
            combo.setMinimumHeight(24)
            combo.currentIndexChanged.connect(lambda _index: self._on_field_lock_changed(False))
            layout.addWidget(combo, 0, PROPOSED_COLUMN)
            self._date_choices = combo
        combo = self._date_choices
        active = combo.currentData() if same_candidate else None
        combo.blockSignals(True)
        combo.clear()
        for date in choices[1:]:
            combo.addItem(date, date)
        if active in choices[1:]:
            combo.setCurrentIndex(combo.findData(active))
        combo.blockSignals(False)
        keep = self._window.review_page.lock_date_field_checkbox
        combo.setEnabled(not keep.isChecked() and keep.property("policyLocked") is not True)
        combo.setVisible(not keep.isChecked())

    def refresh_review_field_presentation(
        self, item: ReviewQueueItem, candidate: CandidateRecord
    ) -> None:
        page = self._window.review_page
        self._update_date_choices(item, candidate)
        clears = proposal_clears(item, candidate)
        title, artist, album, album_artist, album_date = self.proposed_review_values(
            item, candidate
        )
        genre, composer, producer, publisher = self.proposed_supplemental_values(item, candidate)
        current_tags = self._window.review_selection.current_tags
        current_genres = (
            split_genre_values((item.current_genre,))
            if current_tags is None or not current_tags.genres
            else current_tags.genres
        )
        proposed_genres = self._suggested_genres(genre)
        approved = bool(
            item.review_state == ReviewState.APPROVED.value or item.candidate_status == "applied"
        )
        rows = (
            ("title", page.proposed_title_value, item.current_title, title),
            ("artist", page.proposed_artist_value, item.current_artist, artist),
            ("album", page.proposed_album_value, item.current_album, album),
            ("date", page.proposed_date_value, item.current_date, album_date),
            (
                "genre",
                page.proposed_genre_value,
                "; ".join(current_genres),
                None if "genre" in clears else "; ".join(proposed_genres or current_genres),
            ),
            (
                "composer",
                page.proposed_composer_value,
                None if current_tags is None else current_tags.composer,
                composer,
            ),
            (
                "producer",
                page.proposed_producer_value,
                None if current_tags is None else current_tags.producer,
                producer,
            ),
            (
                "publisher",
                page.proposed_publisher_value,
                None if current_tags is None else current_tags.publisher,
                publisher,
            ),
        )
        current_values = []
        raw_other_changes = False
        for key, proposed_value, current_value, proposed in rows:
            normalized_current = None if current_value == "—" else current_value
            current_values.append(normalized_current)
            proposed_value.setText(removed() if key in clears else proposed or "—")
            changed = key in clears or review_values_differ(normalized_current, proposed)
            raw_other_changes |= changed
            self.set_comparison_pair_changed(
                proposed_value,
                changed=changed,
                approved=approved,
                values=(normalized_current, proposed),
                removal=key in clears,
            )
        if self._date_choices is not None and not self._date_choices.isHidden():
            page.proposed_date_value.hide()
        # 0.8.65: with the row's Keep unticked, a current genre that is not proposed (and not
        # junk) can be kept as an additional genre; with Keep ticked all stay and none is
        # chosen one by one.
        keep_choices: tuple[frozenset[str], dict[str, str]] = (frozenset(), {})
        if (
            proposed_genres
            and page.proposed_genre_value.property("changed") is True
            and not page.lock_genre_field_checkbox.isChecked()
            and item.candidate_status != "applied"
        ):
            keep_choices = self._genre_keep_choices(tuple(current_genres), proposed_genres)
        if not self._current_genre_chips_wired:
            page.current_genre_chips.changed.connect(self.on_current_genre_choice_changed)
            self._current_genre_chips_wired = True
        page.current_genre_chips.set_genres(
            tuple(current_genres), offered=keep_choices[0], reasons=keep_choices[1]
        )
        page.current_genre_chips.setVisible(bool(current_genres))
        page.current_genre_value.setVisible(not current_genres)
        page.proposed_genre_chips.set_genres(proposed_genres)
        page.proposed_genre_chips.setVisible(
            bool(proposed_genres)
            and page.proposed_genre_value.property("changed") is True
            and not page.lock_genre_field_checkbox.isChecked()
        )
        page.proposed_genre_chips.setEnabled(not page.lock_genre_field_checkbox.isChecked())
        page.proposed_genre_chips.set_approved(
            approved and not page.lock_genre_field_checkbox.isChecked()
        )
        no_genres_selected = bool(
            proposed_genres
            and not page.lock_genre_field_checkbox.isChecked()
            and not page.proposed_genre_chips.selected_genres()
        )
        if no_genres_selected:
            # 0.8.65: the current genres kept one by one are then the whole value.
            kept_names = page.current_genre_chips.kept_genres() or tuple(current_genres)
            note = (
                review_text.QUEUE_GENRE_KEPT(names=", ".join(kept_names))
                if kept_names
                else review_text.QUEUE_GENRE_EMPTY()
            )
            page.review_genre_choice_note.setText(
                f'{escape(note)} <a href="restore">{escape(review_text.QUEUE_RESTORE_GENRES())}</a>'
            )
        page.review_genre_choice_note.setVisible(no_genres_selected)
        if proposed_genres and not page.lock_genre_field_checkbox.isChecked():
            page.proposed_genre_value.hide()
        proposed_album = album
        title, artist, album, effective_album_artist, album_date = self.effective_review_values(
            item, candidate
        )
        changed_fields = [
            key
            for (key, label, _displayed, _suggested), current, effective in zip(
                rows,
                current_values,
                (
                    title,
                    artist,
                    album,
                    album_date,
                    *self.effective_supplemental_values(item, candidate),
                ),
                strict=True,
            )
            if (
                split_genre_values((current,)) != split_genre_values((effective,))
                if label is page.proposed_genre_value
                else review_values_differ(current, effective)
            )
        ]

        def pretty(number: int | None, total: int | None) -> str:
            if number is None:
                return "—"
            return str(number) if total is None else review_text.ORDINAL(index=number, total=total)

        before = self.current_positions(item)
        after = self.proposed_positions(item, candidate, proposed_album)
        explicit_album_artist = (
            candidate.album_artist is not None and candidate.album_artist == album_artist
        )
        if not (explicit_album_artist or raw_other_changes or before != after):
            album_artist = item.current_album_artist
        album_artist = self._album_artist_with_keeps(album_artist)
        for key, current_label, proposed_label, now, new in (
            (
                "album_artist",
                page.current_album_artist_value,
                page.proposed_album_artist_value,
                item.current_album_artist or "—",
                album_artist or "—",
            ),
            (
                "track",
                page.current_track_value,
                page.proposed_track_value,
                pretty(*before[:2]),
                pretty(*after[:2]),
            ),
            (
                "disc",
                page.current_disc_value,
                page.proposed_disc_value,
                pretty(*before[2:]),
                pretty(*after[2:]),
            ),
        ):
            current_label.setText(now)
            proposed_label.setText(removed() if key in clears else new)
            self.set_comparison_pair_changed(
                proposed_label,
                changed=key in clears or review_values_differ(now, new),
                approved=approved,
                values=(now, new),
                removal=key in clears,
            )
        effective_positions = self.effective_positions(item, candidate, album)
        if before[:2] != effective_positions[:2]:
            changed_fields.append("track")
        if before[2:] != effective_positions[2:]:
            changed_fields.append("disc")
        if (explicit_album_artist or changed_fields) and review_values_differ(
            item.current_album_artist, effective_album_artist
        ):
            changed_fields.append("album artist")
        self._summary_removals = tuple(key for key in changed_fields if key in clears)
        self._summary_fields = tuple(key for key in changed_fields if key not in clears)
        self.render_proposal_summary()
        page.review_proposal_summary.show()
        self._window.review_selection.candidate_has_metadata_changes = bool(changed_fields)
        self.sync_review_row_state(item)

    def sync_review_row_state(self, item: ReviewQueueItem) -> None:
        """Replace the summary state with the selected proposal's exact live comparison."""

        model = self._window.review_page.review_model
        row = self._window.review_queue_controller.review_row_for_item(item)
        if row is None:
            return
        model.set_state_text(
            row,
            review_state_word(
                item,
                has_metadata_changes=self._window.review_selection.candidate_has_metadata_changes,
                has_path_change=self.selected_target_path_has_change(),
                artwork_updated=bool(
                    self._window._last_artwork_receipt is not None
                    and self._window._last_artwork_receipt.source_path == Path(item.path)
                ),
                comparison_complete=not self.waiting_for_folder(),
            ),
        )

    def selected_target_path_has_change(self) -> bool:
        """Return whether the live naming preview still proposes a file path change."""

        return (
            self._window.review_page.target_path_preview_value.property("targetPathChanged") is True
        )

    def render_proposal_summary(self) -> None:
        """The summary under the proposal's title: every kind of change Apply writes that the
        card shows (0.8.60): the changed tags, the file name, the folder and the cover. The
        cover counts when Apply embeds it: one is chosen, Keep this cover is off, and cover
        embedding and the backup folder are set (as Apply decides it)."""

        name, folder = self._summary_path
        others = [
            *(("file name",) if name else ()),
            *(("folder",) if folder else ()),
            *(("cover",) if self._window.review_apply_controller.selected_cover_in_apply() else ()),
        ]
        summary = proposal_summary_text(self._summary_fields, others)
        if self._summary_removals:
            removals = removal_summary(self._summary_removals)
            summary = f"{summary} {removals}" if self._summary_fields or others else removals
        page = self._window.review_page
        page.show_tag_rows()
        kept = sum(value.property("proposalKept") is True for _, value, _ in page.tag_rows[:-1])
        if kept:
            summary = f"{summary} {choices.KEPT_COUNT(n=kept)}"
        page.review_proposal_summary.setText(
            self._window.review_selection.applied_summary or summary
        )

    def waiting_for_folder(self) -> bool:
        read = self._album_read
        if read is None:
            return False
        shown = self._window.review_selection
        return (
            shown.render_epoch == read.epoch
            and shown.review_path == Path(read.item.path)
            and shown.candidate_id == read.candidate.id
        )

    def after_folder_shown(self, callback: Callable[[], None]) -> None:
        """Continue a pending approval only after this exact preview succeeds."""
        if not self.waiting_for_folder():
            callback()
        elif self._album_timer is not None and self._album_timer.isActive():
            self._after_folder = callback

    def _drop_album_read(self) -> None:
        self._after_folder = None
        if self._album_timer is not None:
            self._album_timer.stop()
        if self._album_read is not None:
            self._album_read.result.cancel()
            self._album_read = None

    def shutdown(self) -> None:
        self._drop_album_read()
        if self._album_worker is not None:
            self._album_worker.shutdown(wait=False, cancel_futures=True)
            self._album_worker = None

    @Slot()
    def _show_album_read(self) -> None:
        read = self._album_read
        if read is None or not self.waiting_for_folder():
            self._drop_album_read()
            return
        if not read.result.done():
            return
        if self._album_timer is not None:
            self._album_timer.stop()
        after, self._after_folder = self._after_folder, None
        if read.result.exception() is not None:
            # No "Approve as is" on a failed comparison. A new selection or edit retries.
            self._window.review_page.target_path_preview_value.setText(
                review_text.QUEUE_LOAD_FAILED()
            )
            return
        if not self._refresh_target_path_preview(
            read.item, read.candidate, roots=read.roots, prepared=read.result.result()
        ):
            # An unreadable destination isn't proof that the name can stay as it is.
            # Keep the same hold as a failed album lookup until an edit or reselection.
            return
        self._album_read = None
        self.render_proposal_summary()
        self.sync_review_row_state(read.item)
        self._window.review_selection_controller.update_review_decision_actions()
        if after is not None:
            after()

    def refresh_target_path_preview(
        self,
        item: ReviewQueueItem,
        candidate: CandidateRecord,
        *,
        roots: tuple[Path, ...] | None = None,
    ) -> None:
        if self._after_folder is not None:
            # A redraw or edit replaced the comparison that the combined click awaited.
            # Do not transfer the click to a new preview, even for the same path.
            self._window.review_page.review_action_status.setText(LIBRARY_EDIT_SELECTION())
        self._drop_album_read()
        self._summary_path = (False, False)
        try:
            self._refresh_target_path_preview(item, candidate, roots=roots)
        finally:
            self.render_proposal_summary()

    def _refresh_target_path_preview(
        self,
        item: ReviewQueueItem,
        candidate: CandidateRecord,
        *,
        roots: tuple[Path, ...] | None = None,
        prepared: NamingMetadata | None = None,
    ) -> bool:
        """The proposed filename and folder. 0.8.33: ``roots`` are the available library roots
        the selection read brought (and kept for this file's later previews, a field lock's);
        without them in the desktop application the kept ones serve; else they are read here.
        Return True only when the preview is ready, never while loading or unavailable."""

        page = self._window.review_page
        source = Path(item.path).absolute()
        if roots is not None:
            self._preview_roots = (item.path, roots)
        elif self._window._defer_startup_work and self._preview_roots is not None:
            kept_path, kept_roots = self._preview_roots
            if kept_path == item.path:
                roots = kept_roots
        if self._window._user_settings.path_update_mode == KEEP_CURRENT_PATH_MODE:
            page.review_path_value.setText(str(source.parent))
            page.target_path_preview_value.setText(source.name)
            page.target_path_preview_value.setProperty("filenameWouldChange", None)
            page.target_path_preview_value.setProperty("targetPathChanged", None)
            page.target_path_preview_value.setToolTip(f"Current path: {source}")
            self.set_comparison_pair_changed(page.target_path_preview_value, changed=False)
            self.set_comparison_pair_changed(page.review_path_value, changed=False)
            return True
        title, artist, album, album_artist, album_date = self.effective_review_values(
            item, candidate
        )
        track_number, track_total, disc_number, disc_total = self.effective_positions(
            item, candidate, album
        )
        try:
            if roots is None:
                with self._window._session_factory() as session:
                    roots = tuple(
                        root.path.absolute()
                        for root in RootRepository(session).list_roots()
                        if root.available
                    )
            containing = [root for root in roots if source.is_relative_to(root)]
            library_root = max(containing, key=lambda p: len(p.parts)) if containing else None
            # 0.7.60: the renderer's limits of the settings, beside the file's library root.
            limits = filename_limits(self._window._user_settings, library_root)
            approved = item.review_state == ReviewState.APPROVED.value
            template = self._window._user_settings.naming_template
            if prepared is None:
                song = NamedSong(
                    source,
                    NamingMetadata(
                        album_artist=album_artist,
                        album=album,
                        title=title,
                        disc_number=disc_number,
                        disc_total=disc_total,
                        track_number=track_number,
                        track_total=track_total,
                        artist=artist,
                    ),
                    album_date,
                    item.proposed_genre or item.current_genre,
                    # Before an approval the proposal's own date is what research found.
                    None if approved else not page.lock_date_field_checkbox.isChecked(),
                )
                if RELEASE_PARTS & parse_naming_pattern(template).folder_fields:
                    if self._album_worker is None:
                        self._album_worker = ThreadPoolExecutor(max_workers=1)
                    if self._album_timer is None:
                        self._album_timer = QTimer(self)
                        self._album_timer.timeout.connect(self._show_album_read)
                    self._album_read = _AlbumRead(
                        self._window.review_selection.render_epoch,
                        item,
                        candidate,
                        roots,
                        self._album_worker.submit(
                            with_album_parts,
                            self._window._session_factory,
                            song,
                            template=template,
                            library_root=library_root,
                            limits=limits,
                            proposed_candidate_id=None if approved else candidate.id,
                        ),
                    )
                    page.review_path_value.setText(str(source.parent))
                    page.target_path_preview_value.setText(review_text.QUEUE_ALBUM_LOADING())
                    page.target_path_preview_value.setProperty("filenameWouldChange", None)
                    page.target_path_preview_value.setProperty("targetPathChanged", None)
                    page.target_path_preview_value.setToolTip("")
                    self.set_comparison_pair_changed(page.target_path_preview_value, changed=False)
                    self.set_comparison_pair_changed(page.review_path_value, changed=False)
                    self._album_timer.start(25)
                    return False
                prepared = with_album_parts(
                    self._window._session_factory,
                    song,
                    template=template,
                    library_root=library_root,
                    limits=limits,
                )
            rendered = render_relative_media_path(
                template,
                prepared,
                source_suffix=source.suffix,
                include_disc_when_single=self._window._user_settings.include_disc_when_single,
                limits=limits,
            )
            current_relative = (
                PureWindowsPath(*source.relative_to(library_root).parts)
                if library_root is not None
                else PureWindowsPath(source.name)
            )
            # 0.8.x (unreleased): a current path too long to keep is renamed to fit (its
            # standard name, shortened) or skipped by over_long_paths, as Apply writes it.
            too_long = check_kept_path(
                PureWindowsPath(*with_visible_filename(current_relative).parts), limits
            ).too_long
            over_long = self._window._user_settings.over_long_paths
            target_preview = place_rendered_mp3_path(
                current_relative_path=current_relative,
                rendered_path=rendered,
                limits=limits,
                shorten_folders=too_long,
            )
            filename_would_change = not windows_media_paths_equivalent(
                PureWindowsPath(target_preview.name), PureWindowsPath(current_relative.name)
            )
            effective_target = (
                # A locked filename is kept visible (0.7.27), as Apply writes it.
                target_preview.with_name(visible_path_component(current_relative.name))
                if page.lock_filename_field_checkbox.isChecked()
                and not (too_long and over_long == "shorten")
                else target_preview
            )
            target_path_changed = not windows_media_paths_equivalent(
                effective_target, current_relative
            )
            proposed_folder = (
                library_root.joinpath(*effective_target.parent.parts)
                if library_root is not None and effective_target.parent.parts
                else source.parent
            )
            folder_changed = str(proposed_folder).casefold() != str(source.parent).casefold()
            if not too_long or over_long == "shorten":
                # A path too long to write is skipped (over_long_paths): Apply changes neither.
                self._summary_path = (
                    not windows_media_paths_equivalent(
                        PureWindowsPath(effective_target.name),
                        PureWindowsPath(current_relative.name),
                    ),
                    folder_changed,
                )
            page.review_path_value.setText(
                f"{source.parent}  →  {proposed_folder}" if folder_changed else str(source.parent)
            )
            self.set_comparison_pair_changed(
                page.review_path_value,
                changed=folder_changed,
                approved=item.review_state == ReviewState.APPROVED.value,
            )
            page.target_path_preview_value.setText(
                target_preview.name
                if not too_long
                else f"Renamed to fit: {target_preview.name}"
                if over_long == "shorten"
                else "Skipped: the path is too long (setting)"
            )
            page.target_path_preview_value.setProperty(
                "filenameWouldChange", True if filename_would_change else None
            )
            page.target_path_preview_value.setProperty(
                "targetPathChanged", True if target_path_changed else None
            )
            absolute_target = (
                library_root.joinpath(*effective_target.parts)
                if library_root is not None
                else source.with_name(effective_target.name)
            )
            target_label = (
                "Destination with current filename"
                if page.lock_filename_field_checkbox.isChecked()
                else "Proposed path"
            )
            page.target_path_preview_value.setToolTip(
                f"Current path: {source}\n{target_label}: {absolute_target}"
            )
            self.set_comparison_pair_changed(
                page.target_path_preview_value,
                changed=filename_would_change or too_long,
                approved=item.review_state == ReviewState.APPROVED.value,
                values=(current_relative.name, target_preview.name),
            )
        except (NamingError, TypeError, ValueError):
            page.review_path_value.setText(str(source.parent))
            self.set_comparison_pair_changed(page.review_path_value, changed=False)
            page.target_path_preview_value.setText("Unavailable — correct Naming settings")
            page.target_path_preview_value.setProperty("filenameWouldChange", None)
            page.target_path_preview_value.setProperty("targetPathChanged", None)
            self.set_comparison_pair_changed(page.target_path_preview_value, changed=True)
            return False
        return True

    @Slot()
    def on_genre_choice_changed(self) -> None:
        page = self._window.review_page
        if self._one_genre_per_track() and page.proposed_genre_chips.selected_genres():
            # 0.8.65, one genre per track: a proposed genre chosen again replaces a kept one.
            page.current_genre_chips.set_kept(frozenset())
        self._on_field_lock_changed(False)

    @Slot(bool)
    def _on_field_lock_changed(self, _checked: bool) -> None:
        page = self._window.review_page
        spans = self._window.review_selection_controller.selection_spans()
        if spans.count != 1 or spans.first is None:
            return
        row = spans.first
        if not 0 <= row < page.review_model.rowCount():
            return
        candidate = next(
            (
                value
                for value in self._window.review_selection.candidates
                if value.id == self._window.review_selection.candidate_id
            ),
            None,
        )
        if candidate is None:
            return
        item = self._window.review_queue_controller.review_item_at_row(row)
        self.refresh_review_field_presentation(item, candidate)
        self.refresh_target_path_preview(item, candidate)
        self.sync_review_row_state(item)
        self._window.review_selection_controller.update_review_decision_actions()
        every_change_kept = item.review_state == ReviewState.REQUIRED.value and (
            self.all_proposed_changes_are_explicitly_kept(item, candidate)
        )
        if (
            every_change_kept
            and page.review_inline_values.target is None
            and self.nothing_is_proposed(item, candidate)
        ):
            # The song leaves Review as Up to date.
            page.review_action_status.setText(review_text.QUEUE_ALL_KEPT())
        elif every_change_kept:
            page.review_action_status.setText(
                "Approve to record that you are keeping all current values."
            )
        elif self.selected_target_path_has_change():
            page.review_action_status.setText(
                "The filename or folder can still change. Approve to record your choice."
            )
        else:
            page.review_action_status.setText(
                "Field choices updated · preview and Apply use the retained current values"
            )
