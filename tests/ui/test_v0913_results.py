"""One result for the run that actually finished."""

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QApplication, QLabel
from tests.ui.test_v084d_first_run import session_factory, window  # noqa: F401

from beatneat.ui.activity_strip import ActivityStripJobs
from beatneat.ui.full_auto_panel import FullAutoDecisionPanel
from beatneat.ui.home_workspace import RunningJob
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.theme import SPACE, THEME_TOKENS, stylesheet_for_theme


@pytest.fixture
def held_panel(qtbot):
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    panel.setStyleSheet(stylesheet_for_theme("light"))
    panel.resize(1150, 540)
    songs = (Path("One.flac").absolute(), Path("Two.flac").absolute())
    tags = dict(title="One", artist="Leaf", album="Sun", date="2000", genre="Pop")
    panel.begin(songs)
    panel.set_finished(
        dict(
            count=2,
            items=[
                dict(path=str(song), current=tags, proposed=tags, outcome="manual_release_review")
                for song in songs
            ],
        )
    )
    QApplication.processEvents()
    return panel


def test_result_has_two_headings_with_separate_plain_explanations(held_panel):
    detail = held_panel.detail_title.parentWidget()
    labels = {label.text(): label for label in detail.findChildren(QLabel) if label.isVisible()}
    held = labels["Left out, nothing written"]
    match = labels["The tags already match"]
    reason = next(label for text, label in labels.items() if text.startswith("Check which album"))
    fields = next(label for text, label in labels.items() if text.startswith("Title, artist"))
    for heading, body in ((held, reason), (match, fields)):
        assert heading.font().weight() >= QFont.Weight.DemiBold
        assert body.font().weight() == QFont.Weight.Normal
        assert body.textFormat() == Qt.TextFormat.PlainText
        assert body.y() >= heading.y() + heading.height()
    assert match.y() - reason.y() - reason.height() >= SPACE[3]
    held_panel.begin((Path("Next.flac"),))
    assert all(label.isHidden() for label in (held, match, reason, fields))


def test_result_title_star_and_time_share_the_panel_background(held_panel):
    panel = held_panel
    star = next(
        label
        for label in panel.findChildren(QLabel)
        if label.accessibleName() == "Full Auto Process"
    )
    image = panel.grab().toImage()
    for label in (panel.title_label, star, panel.finished_at):
        assert label.isVisible()
        point = label.mapTo(panel, label.rect().topLeft()) * image.devicePixelRatio()
        assert image.pixelColor(point) == QColor(THEME_TOKENS["light"]["sunk"])


def test_result_group_keeps_the_count_lighter_than_the_reason(held_panel):
    groups = held_panel.groups
    group = groups.topLevelItem(0)
    assert group.data(0, Qt.ItemDataRole.AccessibleTextRole) == "Album not certain · 2 songs"
    header = groups.itemWidget(group, 0)
    labels = {label.text().strip(): label for label in header.findChildren(QLabel)}
    assert labels["Album not certain"].font().weight() >= QFont.Weight.DemiBold
    assert labels["· 2 songs"].font().weight() == QFont.Weight.Normal


def test_translated_group_uses_the_available_width_and_grows_when_wrapped(qtbot):
    from beatneat.messages import load_catalog, using_catalog

    with using_catalog(load_catalog("de")):
        panel = FullAutoDecisionPanel()
        qtbot.addWidget(panel)
        panel.setStyleSheet(stylesheet_for_theme("midnight"))
        panel.resize(980, 530)
        song = Path("One.flac").absolute()
        panel.begin((song,))
        panel.set_finished(
            dict(count=1, items=[dict(path=str(song), outcome="moderate_evidence_skipped")])
        )
        groups = panel.groups
        header = groups.itemWidget(groups.topLevelItem(0), 0)
        title = header.findChild(QLabel, "fullAutoStudioSectionTitle")
        QApplication.processEvents()
        assert title.width() >= title.fontMetrics().horizontalAdvance(title.text())
        panel.resize(610, 420)

        def wrapped_labels_fit():
            assert header.width() < 400
            for label in header.findChildren(QLabel):
                assert label.height() >= label.heightForWidth(label.width())

        qtbot.waitUntil(wrapped_labels_fit)


def test_activity_caption_blends_into_strip_and_both_messages_are_inset(window):  # noqa: F811
    caption = window.findChild(QLabel, "jobStatusEyebrow")
    strip = caption.parentWidget()
    strip.setStyleSheet(stylesheet_for_theme("midnight"))
    QApplication.processEvents()
    image = strip.grab().toImage()
    point = caption.geometry().topLeft() * image.devicePixelRatio()
    assert image.pixelColor(point) == QColor(THEME_TOKENS["midnight"]["surface"])
    for label in (window.status_label, window.job_surface_controller.strip_jobs.label):
        assert label.contentsRect().left() >= SPACE[2]
        label.show()
        QApplication.processEvents()
        pixels = strip.grab().toImage()
        point = label.mapTo(strip, label.rect().topLeft()) * pixels.devicePixelRatio()
        assert pixels.pixelColor(point) == QColor(THEME_TOKENS["midnight"]["surface"])


def test_library_review_and_analytics_spell_sizes_alike():
    from beatneat.ui.cover_views import cover_size
    from beatneat.ui.library_selection_details import _size
    from beatneat.ui.storage_sizes import storage_size

    assert _size(139_000) == storage_size(139_000) == "139 KB"
    assert cover_size(18_000, review=True) == "18 KB"
    assert storage_size(18_000) == "18.0 KB"


def test_failure_after_write_and_missing_answers_are_counted(qtbot):
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    panel.begin(tuple(Path(name) for name in ("a", "b", "c", "d")))
    panel.set_finished(
        dict(
            count=4,
            applied_count=1,
            failed_count=1,
            operation_id="first",
            items=[
                dict(path=str(Path("a").absolute()), applied=True, error="Could not finish"),
                dict(path=str(Path("b").absolute()), outcome="moderate_evidence_skipped"),
                dict(path=str(Path("c").absolute()), outcome="no_changes"),
            ],
        )
    )
    assert panel.needs_attention
    for part in (
        "3 checked",
        "1 written",
        "1 failed",
        "1 left out",
        "1 unchanged",
        "1 not checked",
    ):
        assert part in panel.totals
    assert panel.progress.isHidden()
    panel.begin((Path("new"),))
    assert not panel.totals and not panel.progress.isHidden()
    assert panel.run_undo_button.isHidden() and "failed" not in panel.summary_label.text()


def test_a_second_run_with_the_same_name_replaces_result_even_between_polls(qtbot):
    jobs = [RunningJob("Full Auto", "One", key="full_auto")]
    strip = ActivityStripJobs(lambda: jobs, open_activity=lambda: None)
    qtbot.addWidget(strip.label)
    strip.refresh()
    strip.finished("Full Auto", "1 written")
    jobs[:] = [RunningJob("Full Auto", "Two", key="full_auto")]
    strip.refresh()
    assert "Two" in strip.text() and "written" not in strip.text()
    strip.shutdown()


def test_ending_thread_never_hides_another_running_job(qtbot):
    first, second = object(), object()
    workers = {"write": first, "scan": second}
    jobs = [RunningJob("Writing", key="write"), RunningJob("Scan", "Folder", key="scan")]
    strip = ActivityStripJobs(lambda: jobs, open_activity=lambda: None, thread_for=workers.get)
    qtbot.addWidget(strip.label)
    strip.refresh()
    strip.finished("Writing", "1 failed", job=first, attention=True)
    strip.refresh()
    assert "Folder" in strip.text() and "Writing" not in strip.text()
    strip.shutdown()


def test_failed_write_survives_another_three_messages(window):  # noqa: F811
    shell = window.shell
    notice = shell.announce("Full Auto", "1 written · 1 failed", failed=True)
    for n in range(4):
        shell.announce("Scan", str(n))
    assert notice in shell.toast_host.toasts and notice.isVisible()
    assert not notice._timer.isActive()
    assert (
        shell.toast_host.geometry().top()
        >= window.workspace_stack.mapTo(
            shell.toast_host.parentWidget(), window.workspace_stack.rect().bottomLeft()
        ).y()
    )
    notice.dismiss()
    assert notice not in shell.toast_host.toasts


def test_partial_result_stays_readable_and_links_are_bound(window, monkeypatch):  # noqa: F811
    window.shell.open_workspace(Workspace.LIBRARY)
    controller = window.full_auto_controller
    panel = window.library_page.full_auto_decision_panel
    panel.begin((Path("one"), Path("two"), Path("three")))
    monkeypatch.setattr(window, "_show_operation_warning", lambda *_: None)
    opened = []
    undone = []
    monkeypatch.setattr(window.activity_controller, "focus_operation", opened.append)
    monkeypatch.setattr(window.review_apply_controller, "preview_last_change", undone.append)
    panel.back_button.setFocus()
    focus = QApplication.focusWidget()
    controller._on_full_auto_finished(
        dict(
            count=3,
            operation_id="first",
            applied_count=1,
            failed_count=1,
            items=[
                dict(path=str(Path("one").absolute()), applied=True),
                dict(path=str(Path("two").absolute()), error="Read failed"),
                dict(path=str(Path("three").absolute()), outcome="manual_release_review"),
            ],
        )
    )
    strip = window.job_surface_controller.strip_jobs
    assert all(word in strip.text() for word in ("1 written", "1 failed", "1 left out"))
    assert "finished" not in strip.text().lower()
    assert window.status_label.isHidden()
    notice = window.shell.toast_host.toasts[-1]
    assert not notice._timer.isActive()
    assert QApplication.focusWidget() is focus
    controller.last_run = controller.panel_run = "second"
    strip.undo_button.click()
    strip.view_button.click()
    assert opened == undone == ["first"]


def test_results_page_has_no_success_overlay_and_new_status_wins(window):  # noqa: F811
    window.shell.open_workspace(Workspace.LIBRARY)
    panel = window.library_page.full_auto_decision_panel
    panel.begin((Path("one"),))
    assert panel.isVisible()
    window.full_auto_controller._on_full_auto_finished(
        dict(
            count=1,
            applied_count=1,
            operation_id="first",
            items=[dict(path=str(Path("one").absolute()), applied=True)],
        )
    )
    assert not window.shell.toast_host.toasts
    strip = window.job_surface_controller.strip_jobs
    assert "1 written" in strip.text()
    window.status_label.setText("Reading folders")
    assert strip.label.isHidden() and not window.status_label.isHidden()
    assert strip.view_button.isHidden() and strip.undo_button.isHidden()


def test_holds_grouped_by_reason_and_matching_fields_one_click_away(qtbot):
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    panel.begin((Path("one"), Path("two"), Path("three")))
    tags = {"title": "One", "album": "Sun", "artist": "Leaf", "date": "2000", "genre": "Pop"}
    panel.set_finished(
        dict(
            count=3,
            provider_retry_queued_count=1,
            items=[
                dict(
                    path=str(Path("one").absolute()),
                    current=tags,
                    proposed=tags,
                    outcome="manual_release_review",
                ),
                dict(path=str(Path("two").absolute()), outcome="provider_retry_queued"),
                dict(path=str(Path("three").absolute()), outcome="manual_release_review"),
            ],
        )
    )
    assert panel.totals == "3 checked · 0 written · 3 left out"
    assert panel.groups.topLevelItemCount() == 2
    panel.resize(600, 320)
    QApplication.processEvents()
    assert panel.groups.verticalScrollBar().value() == 0
    assert panel.groups.topLevelItem(0).childCount() == 2
    assert panel.fields.isHidden() and not panel.show_fields.isHidden()
    panel.show_fields.click()
    assert panel.fields.isVisible()
    panel.groups.setCurrentItem(panel.groups.topLevelItem(1).child(0))
    assert panel.detail_title.text() == "two"
    assert panel.show_fields.isHidden()


def test_short_panel_keeps_all_ten_fields_reachable(qtbot):
    from PySide6.QtWidgets import QScrollArea

    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    panel.resize(620, 300)
    song = Path("Song.flac").absolute()
    panel.begin((song,))
    panel.set_finished(dict(count=1, items=[dict(path=str(song), applied=True)]))
    scroll = panel.findChild(QScrollArea, "fullAutoDetailScroll")
    assert scroll is not None
    qtbot.waitUntil(lambda: scroll.verticalScrollBar().maximum() > 0)
    scroll.ensureWidgetVisible(panel._chosen_labels["artwork"])
    assert scroll.verticalScrollBar().value() > 0


def test_narrow_header_shortens_the_german_undo_label(qtbot):
    from beatneat.messages import load_catalog, using_catalog
    from beatneat.ui import messages_full_auto as auto

    with using_catalog(load_catalog("de")):
        panel = FullAutoDecisionPanel()
        qtbot.addWidget(panel)
        panel.setFixedWidth(505)
        song = Path("Song.flac").absolute()
        panel.begin((song,))
        panel.set_finished(
            dict(
                operation_id="recent",
                applied_count=1,
                count=1,
                items=[dict(path=str(song), applied=True)],
            )
        )
        assert panel.run_undo_button.text() == auto.AUTO_UNDO()
        assert panel.run_undo_button.accessibleName() == auto.UNDO_RUN()
        panel.setFixedWidth(1240)
        qtbot.waitUntil(lambda: panel.run_undo_button.text() == auto.UNDO_RUN())


def test_help_explains_the_result_line_in_the_readers_language():
    from beatneat.messages import load_catalog, using_catalog
    from beatneat.ui.documentation_model import DocTable
    from beatneat.ui.documentation_workspace import _reader_sections

    with using_catalog(load_catalog("de")):
        overview = next(page for page in _reader_sections() if page.section_id == "overview")
        cell = next(
            row[1]
            for block in overview.blocks
            if isinstance(block, DocTable)
            for row in block.rows
            if "Completion messages" in row[0]
        )
        assert "In Aktivität anzeigen" in cell and "Esc" in cell
