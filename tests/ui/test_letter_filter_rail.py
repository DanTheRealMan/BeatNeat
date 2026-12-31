"""Review counts proven saved spelling repairs off the GUI thread."""

from threading import Event, current_thread, main_thread

from tests.unit.automation.test_review_letters import researched as researched

from beatneat.application import letter_filter
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def test_setting_explains_which_text_and_files_it_can_repair():
    from beatneat.ui.setting_details import SETTING_DETAILS

    details = SETTING_DETAILS["review_garbled_letters"]
    text = " ".join([details.decides, details.example, details.interactions])
    formats = ("MP3", "MP2", "M4A", "MP4", "FLAC", "Ogg Vorbis", "Opus")
    for value in ("CafÃ©", "Café", "UTF-8", *formats):
        assert value in text


def test_changing_typography_refreshes_the_opted_in_count(qtbot, researched, monkeypatch):
    service, _, _ = researched
    service.update_settings({"review_garbled_letters": True})
    window = MainWindow(service.session_factory, user_settings=service._settings())
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    queue = window.review_queue_controller
    calls = []
    monkeypatch.setattr(queue, "refresh_letter_filter", lambda: calls.append(True))
    settings = window._user_settings.model_copy(update={"research_punctuation": "research_marks"})
    window.settings_form._apply_changed_settings(
        settings, ["research_punctuation"], previous_cache_ttl=None
    )
    window.close()
    assert calls


def test_completed_count_remains_visible_while_another_job_writes(qtbot, researched, monkeypatch):
    from types import SimpleNamespace

    from PySide6.QtCore import QObject

    from beatneat.db.review_repository import IdentificationReviewRepository
    from beatneat.ui.review_letter_filter import LetterFilter

    service, _, _ = researched
    service.update_settings({"review_garbled_letters": True})
    settings = service._settings()
    with service.session_factory() as session:
        items = IdentificationReviewRepository(session).list_full_queue(processes=1)
    index = SimpleNamespace(items=items)
    parent = QObject()
    reader = LetterFilter(parent)
    versions = []

    def version(_session):
        versions.append(len(versions))
        return 1, len(versions)

    observer = SimpleNamespace(version=version)

    def request():
        reader.request(index, 1, settings, service.session_factory, observer)

    try:
        with qtbot.waitSignal(reader.changed, timeout=10000):
            request()
        assert reader.bits(index, 1, settings) == 1
        for _ in range(30):
            request()
        assert not reader.busy and versions == [0, 1]
        assert reader._retry.isActive() and reader._retry.interval() >= 10000
        reader.changed.connect(request)
        monkeypatch.setattr(letter_filter, "letter_bits", lambda *args, **kwargs: 0)
        reader._retry.start(1)
        qtbot.waitUntil(lambda: reader.bits(index, 1, settings) == 0, timeout=10000)
    finally:
        reader.close()
    assert not reader._retry.isActive()


def test_garbled_letters_rail_is_opt_in_and_refuses_a_late_count(qtbot, researched, monkeypatch):
    service, _, _ = researched
    service.update_settings({"review_garbled_letters": True})
    started, release = Event(), Event()
    proof = letter_filter.letter_bits
    workers = []

    def delayed(*args, **kwargs):
        workers.append(current_thread())
        if not started.is_set():
            started.set()
            assert release.wait(15)
        return proof(*args, **kwargs)

    monkeypatch.setattr(letter_filter, "letter_bits", delayed)
    window = MainWindow(service.session_factory, user_settings=service._settings())
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    queue = window.review_queue_controller
    queue.set_review_state_filter("all")
    window.show()
    try:
        button = window.review_page.review_filters_rail.entries["issue:letters"]
        qtbot.waitUntil(started.is_set, timeout=15000)
        assert not button.isEnabled()
        window._user_settings = window._user_settings.model_copy(
            update={"review_garbled_letters": False}
        )
        queue.update_review_apply_bar()
        release.set()
        qtbot.waitUntil(lambda: not queue._letter_filter.busy, timeout=15000)
        assert button.isHidden()
        window._user_settings = service._settings()
        queue.update_review_apply_bar()
        qtbot.waitUntil(lambda: button.isEnabled() and button.count.text() == "1", timeout=15000)
        assert not button.isHidden() and button.name.text() == "Garbled letters"
        assert all(worker is not main_thread() for worker in workers)
        button.click()
        qtbot.waitUntil(lambda: window.review_page.review_model.rowCount() == 1)
        assert queue.review_facets == frozenset({"issue:letters"})
        window._user_settings = window._user_settings.model_copy(
            update={
                "field_policy_title": "never_change",
                "field_policy_artist": "never_change",
                "field_policy_album": "never_change",
            }
        )
        queue.refresh_letter_filter()
        qtbot.waitUntil(lambda: button.isEnabled() and button.count.text() == "0", timeout=15000)
        assert window.review_page.review_model.rowCount() == 0
    finally:
        release.set()
        window.close()


def test_other_issues_narrow_the_proven_songs_and_counts_too():
    from beatneat.application.review_facets import (
        ReviewDynamic,
        ReviewFacets,
        ReviewQuery,
        counts_for,
        query_bits,
    )

    facets = ReviewFacets(
        4,
        {"issue:damaged": 0b0011, "issue:copy": 0, "writes": 0, "attention": 0},
        bytes(4),
        {"decide": 15, "applied": 0},
    )
    query = ReviewQuery(facets=frozenset({"issue:letters", "issue:damaged"}))
    dynamic = ReviewDynamic(letters=0b0101)
    assert query_bits(facets, query, dynamic) == 0b0001
    counts = counts_for(facets, query, dynamic)
    assert counts["issue:letters"] == counts["issue:damaged"] == counts["shown"] == 1
