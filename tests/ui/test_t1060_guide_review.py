"""Setup guide review with a synthetic library, memory-only keys and queued replies."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from tests.ui.test_v0867_first_run_assistant import (
    Guide,
    _keys,
    guide,  # noqa: F401
    session_factory,  # noqa: F401
    window,  # noqa: F401
)

from beatneat.application.assistant_trial import Trial
from beatneat.config import AppPaths, UserSettings
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui import app, first_run, list_layout_store

_SAMPLE = "private-sample-12345"
_ORIGINAL = "existing-sample-1234"


def test_skipping_an_untested_replacement_keeps_the_stored_value(
    guide: Guide,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _keys()
    store.store("claude", _ORIGINAL)
    step = guide.open()
    step.cloud_option.radio.click()
    step.key_edit.setText(_SAMPLE)
    monkeypatch.setattr(store, "store", lambda *_a: pytest.fail("stored on skip"))
    monkeypatch.setattr(store, "remove", lambda *_a: pytest.fail("removed on skip"))
    assert guide.dialog.next_button.text() == "Skip this step"
    assert _SAMPLE not in guide.summary()
    guide.dialog.finish(start_tour=False)
    assert not guide.asked and store.keys == {"claude": _ORIGINAL}
    with guide.window._session_factory() as session:
        assert _SAMPLE not in UserSettingsRepository(session).load().model_dump_json()


def test_a_provider_change_cannot_undo_the_clear(guide: Guide) -> None:  # noqa: F811
    step = guide.open()
    step.cloud_option.radio.click()
    step.key_edit.setText(_SAMPLE)
    step.service_box.setCurrentIndex(step.service_box.findData("openai"))
    step.key_edit.undo()
    assert not step.key_edit.text() and not step.can_test


def test_a_closed_guide_drops_the_tested_choice(guide: Guide) -> None:  # noqa: F811
    step = guide.open()
    step.cloud_option.radio.click()
    step.key_edit.setText(_SAMPLE)
    guide.test()
    guide.dialog.reject()
    step.key_edit.undo()
    assert not step.key_edit.text()
    QCoreApplication.sendPostedEvents(guide.dialog, QEvent.Type.DeferredDelete)
    assert step._tested is None or not step._tested.key


def test_finishing_does_not_forward_the_typed_key(guide: Guide) -> None:  # noqa: F811
    step = guide.open()
    step.cloud_option.radio.click()
    step.key_edit.setText(_SAMPLE)
    guide.test()
    guide.summary()
    finished: list[tuple[object, ...]] = []
    guide.dialog.completed.connect(lambda *values: finished.append(values))
    guide.dialog.finish(start_tour=False)
    assert finished == [(False, False)]
    assert step._tested is None


@pytest.mark.parametrize("state", ["read_only", "recovering", "recovery_failed"])
def test_a_read_only_window_cannot_manually_start_the_guide(
    guide: Guide,  # noqa: F811
    state: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(type(guide.window), "database_writer_state", property(lambda _: state))
    assert guide.window.guidance.show_first_run() is None


def test_a_delayed_scroll_after_the_dialog_is_destroyed(
    guide: Guide,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    step = guide.open()
    pending: list[Callable[[], None]] = []

    def schedule(_ms: int, context: object, call: Callable[[], None]) -> None:
        assert context is guide.dialog
        pending.append(call)

    timer = SimpleNamespace(singleShot=schedule)
    monkeypatch.setattr(first_run, "QTimer", timer)
    step.answered.emit()
    assert pending
    guide.dialog.reject()
    QCoreApplication.sendPostedEvents(guide.dialog, QEvent.Type.DeferredDelete)
    for call in pending:
        call()


@pytest.mark.parametrize("how", ["page", "guide", "window"])
def test_a_late_test_answer_after_leaving_never_counts(
    guide: Guide,  # noqa: F811
    how: str,
) -> None:
    entered, release, returned = threading.Event(), threading.Event(), threading.Event()
    replies = []

    def slow() -> Trial:
        entered.set()
        assert release.wait(20)
        returned.set()
        return Trial("works")

    step = guide.open()
    guide.answer = slow
    step.cloud_option.radio.click()
    step.key_edit.setText(_SAMPLE)
    step.answered.connect(lambda: replies.append(True))
    try:
        step.test_button.click()
        guide.qtbot.waitUntil(entered.is_set)
        if how == "page":
            guide.dialog.go_next()
        elif how == "guide":
            guide.dialog.reject()
        else:
            assert guide.window.close()
    finally:
        release.set()
    guide.qtbot.waitUntil(returned.is_set)
    guide.qtbot.waitUntil(lambda: not step.busy)
    assert not replies and not _keys().keys


def test_a_failed_worker_does_not_echo_the_sample(guide: Guide) -> None:  # noqa: F811
    step = guide.open()
    step.cloud_option.radio.click()
    step.key_edit.setText(_SAMPLE)

    def failed() -> Trial:
        raise ValueError(f"Unexpected failure with {_SAMPLE}")

    guide.answer = failed
    result = guide.test()
    assert _SAMPLE not in result and _SAMPLE not in step.result_label.accessibleDescription()


def test_a_storage_error_does_not_echo_the_sample(
    guide: Guide,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(_provider: str, value: str) -> None:
        raise ValueError(f"Cannot store {value}")

    step = guide.open()
    step.cloud_option.radio.click()
    step.key_edit.setText(_SAMPLE)
    guide.test()
    guide.summary()
    monkeypatch.setattr(_keys(), "store", fail)
    guide.dialog.finish(start_tour=False)
    assert _SAMPLE not in guide.dialog.finish_status.text()


def test_refusing_the_settings_save_keeps_the_old_key(
    guide: Guide,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _keys().store("claude", _ORIGINAL)
    step = guide.open()
    step.cloud_option.radio.click()
    step.key_edit.setText(_SAMPLE)
    guide.test()
    guide.summary()
    monkeypatch.setattr(
        guide.window.settings_form, "persist_and_activate_settings", lambda *_a, **_kw: False
    )
    guide.dialog.finish(start_tour=False)
    assert "Settings were not saved" in guide.dialog.finish_status.text()
    assert _keys().keys == {"claude": _ORIGINAL}


def test_refusing_the_settings_save_does_not_grant_consent() -> None:
    settings = UserSettings(assistant_provider="claude", assistant_enabled=False)
    plan = first_run.FirstRunPlan(
        folders=(),
        recursive=True,
        fingerprint_executable="fpcalc",
        online_lookup_enabled=False,
        acoustid_enabled=False,
        musicbrainz_enabled=False,
        plex_enabled=False,
        plex_server_url="",
        assistant=first_run.AssistantChoice("claude", key=_SAMPLE),
    )
    consents = []
    result = first_run.apply_first_run_plan(
        plan,
        settings=settings,
        persist=lambda _candidate: False,
        add_root=lambda *_a: pytest.fail("unexpected folder"),
        store_secret=lambda *_a: pytest.fail("unexpected secret"),
        assistant_keys=_keys(),
        confirm_assistant=consents.append,
    )
    assert not result.complete and not result.settings.assistant_enabled
    assert not consents


@pytest.mark.parametrize("scenario", ["safe", "no_writer", "interrupted"])
def test_a_new_library_keeps_the_guide_for_its_first_writable_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scenario: str
) -> None:
    paths = AppPaths.from_base(tmp_path / "profile")
    fake = SimpleNamespace(
        begin_session=lambda **_kw: None, install_exception_hooks=lambda **_kw: None
    )
    writer = SimpleNamespace(start=lambda: scenario != "no_writer", stop=lambda: None)
    monkeypatch.setattr(app, "apply_pending_restore_at_startup", lambda *_a: None)
    monkeypatch.setattr(app, "create_desktop_writer", lambda *_a, **_kw: writer)
    monkeypatch.setattr(app, "configure_logging", lambda **_kw: None)
    monkeypatch.setattr(app, "diagnostic_event", lambda *_a, **_kw: None)
    monkeypatch.setattr(app, "load_user_settings", lambda _factory: UserSettings())
    monkeypatch.setattr(list_layout_store, "configure_layout_store", lambda *_a: None)
    layout = SimpleNamespace(load=lambda *_a: None)
    monkeypatch.setattr(list_layout_store, "layout_store", lambda *_a: layout)

    def stop(_factory: Any) -> None:
        raise RuntimeError("Stop after database creation")

    if scenario == "interrupted":
        with pytest.raises(RuntimeError, match="Stop after"):
            app._prepare_desktop(paths, fake, lambda: None, safe_mode=False, database_opened=stop)
    else:
        first = app._prepare_desktop(paths, fake, lambda: None, safe_mode=scenario == "safe")
        try:
            if scenario == "no_writer":
                assert not first.first_install, "The guide is offered to a read-only window."
        finally:
            first.engine.dispose()
    writer.start = lambda: True
    second = app._prepare_desktop(paths, fake, lambda: None, safe_mode=False)
    try:
        assert second.first_install
    finally:
        second.engine.dispose()
