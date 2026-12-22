"""A separate, explicit lookup in Fill. Consent never approves a tag edit."""

from threading import Event
from urllib.parse import urlsplit

from PySide6.QtWidgets import QMessageBox
from tests.ui.test_conductor_fill_dialog import _dialog, _preview
from tests.unit.automation.test_conductor_fill import origin as origin
from tests.unit.automation.test_conductor_fill import song as song
from tests.unit.automation.test_conductor_research import setup as setup
from tests.unit.providers.test_musicbrainz_performance_roles import _conductor

from beatneat.application import provider_runtime
from beatneat.messages import load_catalog, using_catalog
from beatneat.providers.http import ProviderHttpError


def test_research_formats_the_two_counts_independently_in_each_catalog(qtbot, song):
    service, _path, selection, _save = song
    dialog = _dialog(qtbot, service, selection["tracks"])

    def summary(done, left):
        dialog._research_result(
            {"status": "completed", "result": {"refreshed": done, "remaining": left}}
        )
        return dialog.status.text()

    for language, singular, plural, one_left, two_left in (
        (
            "en",
            "Refreshed 1 recording.",
            "Refreshed 2 recordings.",
            "1 still needs",
            "2 still need",
        ),
        (
            "de",
            "1 Aufnahme aktualisiert.",
            "2 Aufnahmen aktualisiert.",
            "1 Aufnahme muss",
            "2 Aufnahmen müssen",
        ),
        (
            "es",
            "1 grabación actualizada.",
            "2 grabaciones actualizadas.",
            "Queda 1 grabación",
            "Quedan 2 grabaciones",
        ),
        (
            "fr",
            "1 enregistrement actualisé.",
            "2 enregistrements actualisés.",
            "Il reste 1 enregistrement à",
            "Il reste 2 enregistrements à",
        ),
    ):
        with using_catalog(load_catalog(language)):
            first = summary(1, 2)
            second = summary(2, 1)
            assert singular in first and two_left in first
            assert plural in second and one_left in second


def test_retired_recordings_are_separate_from_the_lookup_and_retry(qtbot, song, monkeypatch):
    service, _path, selection, _save = song
    prompts = []

    def decline(_parent, _title, text, *args):
        prompts.append(text)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", decline)
    dialog = _dialog(qtbot, service, selection["tracks"])
    dialog._ask_research({"missing": 0, "retired": 3})
    assert "3 recordings are no longer at MusicBrainz." in dialog.status.text()
    assert not prompts
    dialog._ask_research(
        {
            "missing": 2,
            "retired": 1,
            "confirmation_id": "a" * 64,
            "policy": "cached_only",
            "mirror": False,
        }
    )
    assert len(prompts) == 1 and "One recording is no longer at MusicBrainz." in prompts[0]
    assert "Recordings needing research: 2" in prompts[0]
    dialog._research_result(
        {"status": "completed", "result": {"refreshed": 1, "remaining": 0, "retired": 2}}
    )
    assert "2 recordings are no longer at MusicBrainz." in dialog.status.text()
    assert "again" not in dialog.status.text()
    assert not dialog.write.isEnabled()


def test_research_asks_after_count_and_again_after_no_then_needs_separate_preview(
    qtbot, song, monkeypatch
):
    service, path, selection, _save = song
    before = path.read_bytes()
    service.update_settings(
        {
            "online_lookup_enabled": True,
            "musicbrainz_enabled": True,
            "musicbrainz_mirror_url": "http://localhost:5000",
            "musicbrainz_mirror_fallback": "public_rate_limited",
            "credit_model_work_lookups": "cached_only",
        }
    )
    prompts, calls = [], []

    def ask(parent, title, text, buttons, default):
        assert default == QMessageBox.StandardButton.No
        prompts.append(text)
        return (
            QMessageBox.StandardButton.No if len(prompts) == 1 else QMessageBox.StandardButton.Yes
        )

    class Http:
        requests_per_second = 1.0

        def request_json(self, request):
            url = urlsplit(request.url)
            assert url.netloc == "localhost:5000"
            assert request.method == "GET" and request.body is None
            assert url.path.startswith("/ws/2/recording/")
            calls.append(url.path)
            return {"id": url.path.rsplit("/", 1)[-1], "relations": [_conductor()]}

    monkeypatch.setattr(QMessageBox, "question", ask)
    monkeypatch.setattr(provider_runtime, "musicbrainz_http_client", lambda *a, **kw: Http())
    dialog = _dialog(qtbot, service, selection["tracks"])
    assert dialog.research.isVisible() and dialog.research.accessibleName()
    dialog.only_manual.click()
    dialog.research.click()
    qtbot.waitUntil(lambda: len(prompts) == 1 and not dialog._runner.busy, timeout=15000)
    assert not calls and not dialog.write.isEnabled()
    assert "automatic" in prompts[0] and "mirror" in prompts[0] and "public" in prompts[0]
    dialog.research.click()
    qtbot.waitUntil(
        lambda: dialog._run.get("status") == "completed" and not dialog._runner.busy,
        timeout=20000,
    )
    assert dialog._run["result"]["refreshed"] == 1
    assert dialog._run["arguments"]["conductor_only_manual"] is True
    assert len(calls) == 1 and prompts[0] == prompts[1]
    assert "Preview" in dialog.status.text() and not dialog.write.isEnabled()
    _preview(qtbot, dialog)
    assert dialog._report["fields_changed"] == {"conductor": 1}
    assert dialog.write.isEnabled() and len(calls) == 1
    dialog.research.click()
    qtbot.waitUntil(lambda: not dialog._runner.busy, timeout=15000)
    assert not dialog.write.isEnabled() and not dialog._report
    assert len(calls) == 1 and len(prompts) == 2 and path.read_bytes() == before


def test_online_off_offers_settings_without_a_confirmation_or_a_request(qtbot, song):
    service, _path, _selection, _save = song
    service.update_settings({"online_lookup_enabled": False})
    dialog = _dialog(qtbot, service)
    dialog.research.click()
    qtbot.waitUntil(lambda: not dialog._runner.busy, timeout=15000)
    assert "Settings" in dialog.status.text()
    assert not dialog._run and not dialog.write.isEnabled()


def test_stop_real_job_then_count_remaining_recordings_again(qtbot, setup, monkeypatch):
    service, _tracks, http = setup
    prompts = []

    def ask(_parent, _title, text, *args):
        prompts.append(text)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", ask)
    waiting = Event()
    release = Event()
    respond = http.request_json

    def wait_on_second(request):
        if len(http.calls) == 1 and not waiting.is_set():
            waiting.set()
            for _ in range(300):
                if request.is_cancelled():
                    raise ProviderHttpError(
                        "Stopped.", status=None, retryable=False, failure_kind="cancelled"
                    )
                if release.wait(0.05):
                    break
            raise AssertionError("Stop never reached the current lookup.")
        return respond(request)

    monkeypatch.setattr(http, "request_json", wait_on_second)
    dialog = _dialog(qtbot, service)
    dialog.research.click()
    try:
        qtbot.waitUntil(lambda: waiting.is_set() and dialog.stop.isEnabled(), timeout=20000)
        dialog.stop.click()
        qtbot.waitUntil(
            lambda: dialog.research.isEnabled() and not dialog._runner.busy, timeout=20000
        )
    finally:
        release.set()
    assert dialog._run["status"] == "cancelled", dialog.status.text()
    assert not dialog.resume.isEnabled() and not dialog.write.isEnabled()
    assert len(http.calls) == 1
    dialog.research.click()
    qtbot.waitUntil(
        lambda: dialog._run.get("status") == "completed" and not dialog._runner.busy,
        timeout=20000,
    )
    assert len(prompts) == 2 and "2" in prompts[0] and "1" in prompts[1]
    assert len(set(http.calls)) == 2 and len(http.calls) == 2
