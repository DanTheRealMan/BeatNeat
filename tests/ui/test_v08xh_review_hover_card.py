"""Review's hover card (0.8.x unreleased, part H; the approved design).

The card's content comes from a proposal's structured why: the state and file name, a damaged
file's damage first, the verdict, two meters, only the values that change, at most two reasons
to check, and the sources and rules in the footer. It appears after about half a second, closes
on Esc, on scrolling and when the pointer leaves, summarises a multi-row selection, follows
``review_row_hover`` (card, short text, off), never takes the focus, shows no rule code or
version, and builds the why only for the row the pointer rests on. Invented names only.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TIT2, TPE1
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSize, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent, QStandardItem, QStandardItemModel
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QTableView, QToolTip, QVBoxLayout, QWidget

from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal, EvidenceItem, ReviewQueueItem
from beatneat.domain.scope import ScanRoot
from beatneat.domain.why import (
    WhyDocument,
    WhyMeter,
    WhyReview,
    WhyReviewReason,
    WhyRuleGroup,
    WhyRuleRef,
    WhySegment,
    WhySource,
    WhyStep,
    WhyVersion,
    forbidden_display_tokens,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.review_evidence_settings import ROWS, ReviewEvidenceSettingsGroup
from beatneat.ui.review_hover_card import (
    CARD_MAX_WIDTH,
    HOVER_DELAY_MS,
    MAX_CHECKS,
    PREVIOUS_HOVER_DELAY_MS,
    HoverChange,
    ReviewHoverCard,
    ReviewHoverController,
    hover_card_content,
    hover_short_text,
    place_card,
    selection_summary,
)

WHEN = datetime(2026, 11, 2, 15, tzinfo=UTC)
_RULE = WhyRuleRef("album.example", "An example rule", "album")


def _document(
    *,
    reasons: tuple[WhyReviewReason, ...] = (),
    album_changed: bool = True,
    rules: int = 3,
) -> WhyDocument:
    return WhyDocument(
        kind="deep_research",
        provider="musicbrainz-deep-research",
        verdict=(
            WhySegment("This is "),
            WhySegment("“Velvet Road”", bold=True),
            WhySegment(" by Cal Brennan. It goes on the song's original album, "),
            WhySegment("Copper Sky", bold=True),
            WhySegment(", dated "),
            WhySegment("1958", bold=True),
            WhySegment("."),
        ),
        song_match=WhyMeter("Song match", "99 %", 99, "Certain"),
        album_choice=WhyMeter("Album choice", "Likely", 80, "Sources agree"),
        facts={"title": "Velvet Road", "artist": "Cal Brennan", "album": "Copper Sky"},
        steps=(
            WhyStep("song", "Velvet Road · Cal Brennan", _RULE),
            WhyStep("album", "Copper Sky", _RULE, detail="US · Official", changed=album_changed),
            WhyStep("date", "1958", _RULE, detail="Your file says 1956-05-19", changed=True),
        ),
        sources=(
            WhySource("tags", "Tags in the file", "Where research started", "used"),
            WhySource("musicbrainz", "MusicBrainz", "The earliest release", "used"),
            WhySource("discogs", "Discogs", "Names the same album", "agrees"),
            WhySource("length", "Length", "Matches the reference", "agrees"),
            WhySource("name", "File name", "Names another song", "disagrees"),
            WhySource("twins", "Your approved copies", "Lead the choice", "leads"),
        ),
        rules_checked=(
            WhyRuleGroup(
                "album",
                tuple(WhyRuleRef(f"policy.rule_{n}", f"Rule {n}", "album") for n in range(rules)),
            ),
        ),
        review=WhyReview(required=True, reasons=reasons),
        versions=(WhyVersion("Original-album verification", "18"), WhyVersion("Rule set", "1")),
    )


def _item(index: int = 0, **changes: Any) -> ReviewQueueItem:
    item = ReviewQueueItem(
        inventory_record_id=index + 1,
        path=rf"D:\Music\Compilations\Collected Songs\{index:03d} - Cal Brennan - Velvet Road.mp3",
        current_title="Velvet Road",
        current_artist="Cal Brennan",
        current_album="Velvet Road / Other Side",
        current_album_artist="Cal Brennan",
        current_track_number=None,
        current_track_total=None,
        current_disc_number=None,
        current_disc_total=None,
        top_candidate_id=f"candidate-{index}",
        proposed_title="Velvet Road",
        proposed_artist="Cal Brennan",
        proposed_album="Copper Sky",
        confidence_score=0.99,
        candidate_count=1,
        review_state="required",
        provider="musicbrainz-deep-research",
        reason="Deep Research used the earliest-release resolver v1",
        current_date="1956-05-19",
    )
    return replace(item, **changes)


_REASONS = (
    WhyReviewReason("The proposed album came out more than a year after the file's own release."),
    WhyReviewReason("The song's only albums are later collections, remakes or bonus editions."),
    WhyReviewReason("Research's first choice was flagged, so this release moved up."),
    WhyReviewReason("Research's first choice was flagged; the earliest clean release leads."),
)


# -- the content -------------------------------------------------------------------------------


def test_the_card_reads_the_why_in_the_designs_order() -> None:
    content = hover_card_content(_item(), _document(reasons=_REASONS))

    assert content.state_word == "Needs review"
    assert content.file_name == "000 - Cal Brennan - Velvet Road.mp3"
    assert content.verdict_text.startswith("This is “Velvet Road” by Cal Brennan.")
    assert [segment.text for segment in content.verdict if segment.bold] == [
        "“Velvet Road”",
        "Copper Sky",
        "1958",
    ]
    assert (content.song_match.value, content.song_match.word) == ("99 %", "Certain")
    assert (content.album_choice.value, content.album_choice.percent) == ("Likely", 80)
    # Only the values that change: the song is unchanged and left out.
    assert content.changes == (
        HoverChange("Album", "Copper Sky", "Velvet Road / Other Side"),
        HoverChange("Date", "1958", "1956-05-19"),
    )
    # At most two reasons, then "and N more".
    assert len(content.checks) == MAX_CHECKS == 2
    assert content.checks[0] == _REASONS[0].text
    assert content.more_text == "and 2 more in Why this proposal"
    assert content.check_title == "Check before approving"
    # The sources by verdict (a source that leads agrees), the rules checked.
    assert [source.text for source in content.sources] == [
        "3 sources agree",
        "1 disagrees",
        "2 used",
    ]
    assert [source.verdict for source in content.sources] == ["agree", "disagree", "used"]
    assert content.rules_text == "3 rules checked"
    assert content.damage == ()


def test_an_album_already_right_says_so_and_a_listen_reason_asks_for_one() -> None:
    listen = (WhyReviewReason("The lengths disagree; listen to it.", listen=True),)
    content = hover_card_content(
        _item(current_album="Copper Sky"), _document(reasons=listen, album_changed=False)
    )
    assert content.changes[0] == HoverChange("Album", "Copper Sky", kept=True)
    assert content.check_title == "Listen before approving"
    assert content.more_text == ""


def test_no_reason_leaves_the_check_out_and_a_settled_proposal_has_none() -> None:
    plain = hover_card_content(_item(), _document())
    assert plain.checks == () and plain.more_checks == 0
    approved = hover_card_content(_item(review_state="approved"), _document(reasons=_REASONS))
    assert approved.state_word == "Approved" and approved.checks == ()
    applied = hover_card_content(_item(candidate_status="applied"), _document(reasons=_REASONS))
    assert applied.state_word == "Applied"
    ready = hover_card_content(
        _item(), replace(_document(), review=WhyReview(required=False, reasons=()))
    )
    assert ready.state_word == "Ready"


def test_a_damaged_file_shows_its_damage_first_in_the_banners_words() -> None:
    item = _item(
        damaged_source=True,
        damage_findings=(
            "The MP4 container is truncated",
            "Frames could not be decoded",
            "The length cannot be read",
        ),
    )
    content = hover_card_content(item, _document())
    assert content.damage == (
        "Damaged source · retained for manual review",
        "• The MP4 container is truncated",
        "• Frames could not be decoded",
        "and 1 more findings",
    )
    assert content.texts()[2] == "Damaged source · retained for manual review"
    assert "Damaged source" in hover_short_text(item, _document()).splitlines()[1]


def test_the_two_reasons_shown_are_the_doubts_first() -> None:
    """A listen first, then doubts about the song, then warnings, then the rest by precedence."""

    band = WhyReviewReason(
        "The recording was released by the singer's band; the band is credited.",
        rule=WhyRuleRef("album.band_release", "The band's release", "album"),
    )
    flagged = WhyReviewReason(
        "Research's first choice was flagged; the earliest clean release leads instead.",
        rule=WhyRuleRef("album.flagged_routed_below_clean", "Flagged below clean", "album"),
    )
    name = WhyReviewReason(
        "The file name disagrees with the fingerprint and the tags.",
        rule=WhyRuleRef("identity.fingerprint_over_file_name", "Fingerprint over name", "identity"),
    )
    content = hover_card_content(_item(), _document(reasons=(band, flagged, name)))
    assert content.checks == (name.text, band.text)
    assert content.more_text == "and 1 more in Why this proposal"
    later = WhyReviewReason(
        "The proposed album came out more than a year after the file's own release.",
        rule=WhyRuleRef("album.postdates_source", "Later album", "album"),
    )
    listen = WhyReviewReason("The lengths disagree; listen to it.", listen=True)
    content = hover_card_content(_item(), _document(reasons=(flagged, later, listen)))
    assert content.checks == (listen.text, later.text)


def test_the_review_phrases_for_the_file_are_reasons_too() -> None:
    item = _item(
        duration_phrase="the file is 40 s shorter than the release v1", duration_kind="mismatch"
    )
    content = hover_card_content(item, _document())
    assert content.checks == ("The file is 40 s shorter than the release",)
    assert content.listen is True


def test_the_card_never_shows_a_rule_code_or_a_version(qtbot: Any) -> None:
    reasons = (
        WhyReviewReason("Fingerprint over file name"),
        WhyReviewReason("Album choice held for a listen", listen=True),
    )
    content = hover_card_content(_item(), _document(reasons=reasons))
    joined = " ".join(content.texts())
    assert forbidden_display_tokens(joined) == []
    assert "18" not in joined and "Rule set" not in joined
    assert "resolver" not in joined
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(1200, 900)
    card = ReviewHoverCard(host)
    card.show_content(content)
    shown = " ".join(card.texts())
    assert forbidden_display_tokens(shown) == []
    assert "version" not in shown.casefold()


def test_the_selection_summary_counts_states_and_listens() -> None:
    listen_doc = _document(reasons=(WhyReviewReason("Listen first", listen=True),))
    items = [_item(0), _item(1), _item(2), _item(3, review_state="approved")]
    documents: Mapping[str, WhyDocument] = {"candidate-0": listen_doc, "candidate-1": _document()}
    assert selection_summary(items, documents) == (
        "3 need review · 1 asks for a listen · 1 approved",
    )
    damaged = [_item(0, damaged_source=True), _item(1)]
    assert selection_summary(damaged, {}) == ("2 need review", "1 damaged source")


def test_the_card_is_at_most_420_wide_never_taller_than_the_window_and_never_focused(
    qtbot: Any,
) -> None:
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(1024, 300)
    card = ReviewHoverCard(host)
    long_reasons = tuple(WhyReviewReason("A long reason " * 20) for _ in range(4))
    card.show_content(hover_card_content(_item(), _document(reasons=long_reasons)))
    assert card.width() <= CARD_MAX_WIDTH
    assert card.height() <= host.height()
    assert card.focusPolicy() == Qt.FocusPolicy.NoFocus
    assert all(
        widget.focusPolicy() == Qt.FocusPolicy.NoFocus for widget in card.findChildren(QWidget)
    )
    assert card.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)


def test_the_card_is_placed_beside_the_pointer_inside_the_window() -> None:
    window = QRect(0, 0, 1366, 768)
    below = place_card(QSize(420, 300), QRect(100, 200, 800, 46), QPoint(300, 220), window)
    assert below == QPoint(316, 200 + 46 - 1 + 6)
    # No room below: above the row. No room right: pulled back inside.
    above = place_card(QSize(420, 300), QRect(100, 600, 800, 46), QPoint(1200, 620), window)
    assert above.y() == 600 - 6 - 300
    assert above.x() + 420 <= window.right() - 8 + 1


# -- the behaviour (a table, a fake window) ----------------------------------------------------


class _Queue:
    def __init__(self, items: list[ReviewQueueItem]) -> None:
        self.items = items

    def review_item_at_row(self, row: int) -> ReviewQueueItem:
        if not 0 <= row < len(self.items):
            raise IndexError(row)
        return self.items[row]


class _Window(QWidget):
    def __init__(self, rows: int, mode: str = "card") -> None:
        super().__init__()
        self._user_settings = UserSettings(review_row_hover=mode)  # type: ignore[arg-type]
        self.items = [_item(index) for index in range(rows)]
        self.review_queue_controller = _Queue(self.items)
        layout = QVBoxLayout(self)
        self.table = QTableView()
        model = QStandardItemModel(rows, 2, self.table)
        for row, item in enumerate(self.items):
            model.setItem(row, 0, QStandardItem(Path(item.path).name))
            model.setItem(row, 1, QStandardItem(item.proposed_title))
        self.table.setModel(model)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableView.SelectionMode.MultiSelection)
        layout.addWidget(self.table)
        self.resize(1200, 800)


class _Builds:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, ids: list[str]) -> dict[str, WhyDocument]:
        self.calls.append(list(ids))
        return {candidate: _document(reasons=_REASONS[:1]) for candidate in ids}


def _controller(qtbot: Any, rows: int = 40, mode: str = "card", delay: int = HOVER_DELAY_MS):
    window = _Window(rows, mode)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    builds = _Builds()
    controller = ReviewHoverController(
        window,  # type: ignore[arg-type]
        window.table,
        build_why=builds,
        delay_ms=delay,
    )
    return window, controller, builds


def _move(window: _Window, row: int) -> None:
    viewport = window.table.viewport()
    rect = window.table.visualRect(window.table.model().index(row, 0))
    local = QPointF(rect.center())
    event = QMouseEvent(
        QEvent.Type.MouseMove,
        local,
        QPointF(viewport.mapToGlobal(rect.center())),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(viewport, event)


def test_hover_distinguishes_undone_from_applied(qtbot: Any) -> None:
    window, controller, _ = _controller(qtbot, delay=1)
    window.items[1] = _item(1, candidate_status="applied", apply_undone=True)
    window.items[2] = _item(2, candidate_status="applied")
    _move(window, 1)
    qtbot.waitUntil(lambda: controller.card_visible)
    assert controller.card.content.state_word == "Undone"
    assert selection_summary(window.items[1:3], {}) == ("1 applied · 1 undone",)


@pytest.mark.parametrize("row", [9, 10, 11])
def test_tall_card_scrolls_clear_of_its_row(qtbot: Any, row: int) -> None:
    from PySide6.QtWidgets import QScrollArea

    window, controller, _ = _controller(qtbot, delay=1)
    window.resize(1080, 680)
    window.table.verticalHeader().setDefaultSectionSize(32)
    controller.cache.put(f"candidate-{row}", _document(reasons=_REASONS))
    _move(window, row)
    qtbot.waitUntil(lambda: controller.card_visible)
    card = controller.card
    rect = window.table.visualRect(window.table.model().index(row, 0))
    rect.moveTopLeft(window.table.viewport().mapTo(window, rect.topLeft()))
    assert window.rect().contains(card.geometry())
    assert card.geometry().bottom() < rect.top() or card.y() > rect.bottom()
    scroll = card.findChild(QScrollArea)
    assert scroll is not None
    bar = scroll.verticalScrollBar()
    qtbot.waitUntil(lambda: bar.maximum() > 0)
    bar.setValue(bar.maximum())
    assert bar.value() > 0 and card.isVisible()
    qtbot.keyClick(window.table, Qt.Key.Key_Escape)
    assert not card.isVisible()


def test_the_card_appears_after_the_delay_and_esc_closes_it(qtbot: Any) -> None:
    window, controller, builds = _controller(qtbot)
    # 0.8.65: twice the half second of before.
    assert controller._delay.interval() == HOVER_DELAY_MS == 2 * PREVIOUS_HOVER_DELAY_MS == 1000
    started = time.perf_counter()
    _move(window, 3)
    assert not controller.card_visible
    qtbot.waitUntil(lambda: controller.card_visible, timeout=5_000)
    assert time.perf_counter() - started >= 0.95
    assert builds.calls == [["candidate-3"]]
    assert controller.card.content is not None
    assert controller.card.content.file_name.startswith("003 - ")
    assert controller.card.isVisibleTo(window)
    # Esc closes it, wherever the focus is.
    QApplication.sendEvent(
        window.table,
        QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier),
    )
    assert not controller.card_visible


def test_a_key_closes_the_card_and_the_resting_pointer_does_not_bring_it_back(qtbot: Any) -> None:
    """0.9.10: with the arrows the card covered the details and told of another song."""

    window, controller, builds = _controller(qtbot, delay=10)

    def press(key: Qt.Key) -> None:
        for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            QApplication.sendEvent(
                window.table, QKeyEvent(kind, key, Qt.KeyboardModifier.NoModifier)
            )

    _move(window, 2)
    qtbot.waitUntil(lambda: controller.card_visible, timeout=5_000)
    press(Qt.Key.Key_Shift)
    assert controller.card_visible  # a held key alone does nothing
    press(Qt.Key.Key_Down)
    assert not controller.card_visible
    _move(window, 2)
    qtbot.wait(100)
    assert not controller.card_visible and len(builds.calls) == 1
    # A key also stops a card that is about to come; another song under the pointer brings one.
    _move(window, 3)
    press(Qt.Key.Key_Down)
    qtbot.wait(100)
    assert not controller.card_visible
    _move(window, 4)
    qtbot.waitUntil(lambda: controller.card_visible, timeout=5_000)


def test_scrolling_closes_the_card(qtbot: Any) -> None:
    window, controller, _builds = _controller(qtbot, delay=10)
    _move(window, 2)
    qtbot.waitUntil(lambda: controller.card_visible, timeout=5_000)
    window.table.verticalScrollBar().setValue(window.table.verticalScrollBar().maximum())
    assert not controller.card_visible
    assert controller.hovered_row == -1


def test_the_card_stays_open_while_the_pointer_is_on_it(qtbot: Any) -> None:
    window, controller, _builds = _controller(qtbot, delay=10)
    _move(window, 1)
    qtbot.waitUntil(lambda: controller.card_visible, timeout=5_000)
    QApplication.sendEvent(window.table.viewport(), QEvent(QEvent.Type.Leave))
    QApplication.sendEvent(controller.card, QEvent(QEvent.Type.Enter))
    qtbot.wait(400)
    assert controller.card_visible


def test_hovering_one_row_of_a_multi_row_selection_summarises_it(qtbot: Any) -> None:
    window, controller, builds = _controller(qtbot, delay=10)
    for row in (0, 1, 2):
        window.table.selectRow(row)
    _move(window, 1)
    qtbot.waitUntil(lambda: controller.card_visible, timeout=5_000)
    assert controller.card.content is None
    assert controller.card.summary_lines == ("3 need review",)
    assert "3 selected" in controller.card.texts()
    assert builds.calls == []


def test_moving_across_many_rows_builds_nothing_until_the_pointer_rests(qtbot: Any) -> None:
    window, controller, builds = _controller(qtbot, rows=60)
    for row in range(40):
        _move(window, row)
        QApplication.processEvents()
    assert builds.calls == []
    assert not controller.card_visible
    qtbot.waitUntil(lambda: controller.card_visible, timeout=5_000)
    assert builds.calls == [["candidate-39"]]
    # A row seen before shows from the cache: no second build, well under 150 ms.
    _move(window, 10)
    _move(window, 39)
    qtbot.waitUntil(lambda: controller.card_visible, timeout=5_000)
    assert builds.calls == [["candidate-39"]]
    assert controller.last_show_ms is not None and controller.last_show_ms < 150


def test_a_card_whose_row_was_left_is_dropped(qtbot: Any) -> None:
    window, controller, builds = _controller(qtbot, delay=10)
    _move(window, 5)
    qtbot.waitUntil(lambda: builds.calls == [["candidate-5"]], timeout=5_000)
    _move(window, 6)  # before the build's result arrives
    qtbot.waitUntil(lambda: controller.card_visible, timeout=5_000)
    assert controller.card.content is not None
    assert controller.card.content.file_name.startswith("006 - ")


@pytest.mark.parametrize("mode", ["card", "short_text", "off"])
def test_the_setting_chooses_card_short_text_or_nothing(qtbot: Any, mode: str) -> None:
    window, controller, builds = _controller(qtbot, mode=mode, delay=10)
    _move(window, 4)
    if mode == "off":
        qtbot.wait(200)
        assert builds.calls == [] and not controller.card_visible
        return
    qtbot.waitUntil(lambda: bool(builds.calls), timeout=5_000)
    if mode == "card":
        qtbot.waitUntil(lambda: controller.card_visible, timeout=5_000)
        return
    qtbot.waitUntil(lambda: controller.last_show_ms is not None, timeout=5_000)
    assert not controller.card_visible
    lines = controller.last_short_text.splitlines()
    assert lines[0] == window.items[4].path
    assert lines[1].startswith("This is “Velvet Road”")
    assert len(lines) == 2
    QToolTip.hideText()


def test_the_rows_plain_tooltip_is_replaced(qtbot: Any) -> None:
    window, _hover, _builds = _controller(qtbot, mode="card")
    viewport = window.table.viewport()
    rect = window.table.visualRect(window.table.model().index(0, 0))
    _move(window, 0)
    from PySide6.QtGui import QHelpEvent

    event = QHelpEvent(QEvent.Type.ToolTip, rect.center(), viewport.mapToGlobal(rect.center()))
    assert QApplication.sendEvent(viewport, event) is True


def test_the_settings_row_offers_the_three_values() -> None:
    row = next(row for row in ROWS if row.field == "review_row_hover")
    assert row.object_name == "reviewRowHoverComboBox"
    assert [value for _label, value in row.choices] == ["card", "short_text", "off"]
    assert UserSettings().review_row_hover == "card"


def test_the_settings_row_loads_and_reads_each_value(qtbot: Any) -> None:
    for value in ("card", "short_text", "off"):
        group = ReviewEvidenceSettingsGroup(UserSettings(review_row_hover=value))  # type: ignore[arg-type]
        assert group.values()["review_row_hover"] == value
        combo = group.controls["review_row_hover"]
        qtbot.addWidget(combo)
        assert combo.count() == 3


# -- the real window ---------------------------------------------------------------------------


def _song(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Old"]))
    tags.add(TPE1(encoding=3, text=["Old"]))
    tags.save(path, v2_version=3)
    path.write_bytes(path.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    return path


def _library(tmp_path: Path) -> SessionFactory:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    library = tmp_path / "Music"
    with factory() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
        session.commit()
    for index in range(3):
        path = _song(library / f"Your Artist - Song {index}.mp3")
        with factory() as session:
            repository = InventoryRepository(session)
            repository.upsert_discovered_file(
                path=path, size_bytes=100, modified_time_ns=1, status="ok"
            )
            repository.mark_inspected(
                path=path,
                status="ok",
                error_message=None,
                title=f"Song {index}",
                artist="Your Artist",
                album="Old album",
                album_artist="Your Artist",
                track_number=None,
                track_total=None,
                disc_number=None,
                disc_total=None,
                year=None,
                date="1991",
                genre=None,
                artwork_count=0,
                duration_seconds=240.0,
                bitrate=None,
                sample_rate=None,
                channels=None,
            )
            session.commit()
        proposal = CandidateProposal(
            provider="musicbrainz-deep-research",
            provider_recording_id=f"rec-{index}",
            provider_release_id=None,
            title=f"Song {index}",
            artist="Your Artist",
            album="Your Album",
            release_group_id=None,
            release_date="1991-09",
            original_release_date="1991-09",
            edition=None,
            source_url=None,
            confidence_score=0.9,
            release_confidence_score=0.49,
            rank=1,
            query_summary=(
                "Deep Research used earliest-release resolver, MusicBrainz indexed search "
                "(original-album verification v18); exact original-era catalog album track "
                "verified v1. Human review remains required. proposed album postdates the file's "
                "own release v1. album-choice policy v1."
            ),
            retrieved_at=WHEN,
            evidence=(EvidenceItem("MusicBrainz", "release", True, 0.6, "Same album", None, WHEN),),
        )
        with factory() as session:
            IdentificationReviewRepository(session).replace_candidates(path, (proposal,))
            session.commit()
    return factory


@pytest.mark.parametrize("size", [(1080, 680), (1483, 891)])
def test_hover_leaves_the_whole_review_row_visible(
    qtbot: Any, tmp_path: Path, size: tuple[int, int]
) -> None:
    window = MainWindow(_library(tmp_path), user_settings=UserSettings())
    qtbot.addWidget(window)
    window.resize(*size)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_queue_controller.reload_review_queue()
    page = window.review_page
    table = page.review_table
    row = 2
    qtbot.waitUntil(lambda: table.isVisible() and table.model().rowCount() == 3)
    # The queue can be populated before its first layout. Measure the cell after
    # the window is exposed, or the first resize moves a different row under it.
    qtbot.waitExposed(window)
    QApplication.processEvents()
    assert table.isColumnHidden(0)
    cell = table.visualRect(table.model().index(row, 2))
    assert table.viewport().rect().contains(cell.center())
    QTest.mouseMove(table.viewport(), cell.center())
    qtbot.waitUntil(lambda: page.review_hover.card_visible, timeout=10_000)
    assert page.review_hover.hovered_row == row
    card = page.review_hover.card.geometry()
    top = table.viewport().mapTo(window, QPoint(0, table.rowViewportPosition(row)))
    band = QRect(top, QSize(table.viewport().width(), table.rowHeight(row)))
    assert window.rect().contains(card)
    assert not card.intersects(band), (card, band)
    window.close()


def test_a_review_row_shows_its_card_from_the_database(qtbot: Any, tmp_path: Path) -> None:
    window = MainWindow(_library(tmp_path), user_settings=UserSettings())
    qtbot.addWidget(window)
    window.resize(1366, 900)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_queue_controller.reload_review_queue()
    page = window.review_page
    controller = page.review_hover
    assert isinstance(controller, ReviewHoverController)
    assert page.review_model.rowCount() == 3
    # No row carries the old one-paragraph tooltip.
    for column in range(page.review_model.columnCount()):
        assert not page.review_model.item(0, column).toolTip()
    controller._delay.setInterval(10)
    table = page.review_table
    # 0.8.58 (option D): Title is the first column shown (File is in the Columns menu).
    rect = table.visualRect(page.review_model.index(1, 2))
    QApplication.sendEvent(
        table.viewport(),
        QMouseEvent(
            QEvent.Type.MouseMove,
            QPointF(rect.center()),
            QPointF(table.viewport().mapToGlobal(rect.center())),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        ),
    )
    qtbot.waitUntil(lambda: controller.card_visible, timeout=10_000)
    content = controller.card.content
    assert content is not None
    item = window.review_queue_controller.review_item_at_row(1)
    assert content.file_name == Path(item.path).name
    assert content.state_word == "Needs review"
    assert "The proposed album came out more than a year after the file's own release." in (
        content.checks
    )
    assert forbidden_display_tokens(" ".join(controller.card.texts())) == []
    assert window.findChild(QLabel, "reviewHoverVerdict") is not None
    assert controller.card.parent() is window
    window.close()
    assert not controller.card_visible
    assert not controller._delay.isActive()
