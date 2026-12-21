from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QPlainTextEdit

from beatneat.config import UserSettings


@pytest.mark.parametrize(
    ("location", "effect"),
    [
        ("beside", "The original stays beside the new file."),
        ("replace", "The original goes to the recovery folder."),
        ("mirror_tree", "The original stays where it is."),
        ("export_only", "The original stays where it is."),
    ],
)
def test_conversion_confirmation_describes_the_bound_location(qtbot, location, effect) -> None:
    from beatneat.ui.format_conversion_page import FormatConversionPage

    confirmations = []

    def decline(_parent, spec):
        confirmations.append(spec)
        return False

    page = FormatConversionPage(lambda: None, confirm=decline)
    qtbot.addWidget(page)
    # A preset can override the value in the disabled location picker.
    page.location.setCurrentIndex(page.location.findData("beside"))
    page._preview = {
        "confirmation_id": "a" * 64,
        "location": location,
        "items": [
            {
                "source": "Album/Song.wav",
                "target": "Album/Song.flac",
                "retire_source": location == "replace",
                "status": "ready",
            }
        ],
    }
    page._write()
    (spec,) = confirmations
    assert effect in spec.summary
    assert "1 track " in spec.summary
    assert spec.rows[0].after == "Album/Song.flac"
    if location == "replace":
        assert "Undo brings it back" in spec.reversibility
        assert spec.rows[0].before == "Album/Song.wav"
    else:
        # A crossed-out path means a file is leaving.
        assert spec.rows[0].before is None
        assert "Album/Song.wav" in spec.rows[0].tooltip
        assert "original stays" in spec.reversibility.lower()


def test_preview_reports_tags_and_sidecars_before_confirmation() -> None:
    from beatneat.ui.format_conversion_page import _preview_row

    row = _preview_row(
        {
            "source": "One.wav",
            "tag_note": "Copies title and front cover.",
            "unmapped_fields": ["Invalid date 70s"],
            "sidecars": ["One.tag"],
        },
        (),
    )
    assert "Copies title and front cover." in row[-1]
    assert "Invalid date 70s" in row[-1]
    assert "One.tag" in row[-1]


@pytest.mark.parametrize("language", ["en", "de", "fr", "es"])
def test_conversion_preview_explains_the_separate_artist_list_once(language) -> None:
    from beatneat.messages import load_catalog, using_catalog
    from beatneat.ui.format_conversion_page import _preview_row

    warning = "The converted file will leave out the separate artist list (ARTISTS)."
    with using_catalog(load_catalog(language)):
        details = _preview_row(
            {
                "source": "One.flac",
                "tags_to_copy": ["artist"],
                "tag_note": "Copies artist.",
                "song_artists_note": warning,
                "unmapped_fields": ["Artists", "Mood"],
            },
            (),
        )[-1]
    assert (warning in details) == (language == "en")
    assert details.count("(ARTISTS)") == 1
    assert "Artists," not in details
    assert "Mood" in details


@pytest.mark.parametrize("from_library", [False, True])
@pytest.mark.parametrize("via_server", [False, True])
def test_conversion_wizard_counts_the_selection_before_a_confirmed_run(
    qtbot, tmp_path: Path, from_library: bool, via_server: bool
):
    from beatneat.ui.format_conversion_page import FormatConversionPage
    from beatneat.ui.tool_server_service import ToolServerService

    source = tmp_path / "Track.wav"
    target = source.with_suffix(".flac")
    calls = []
    runs = SimpleNamespace(background=False)

    def invoke(operation, arguments):
        calls.append((operation, arguments))
        if operation.endswith(".plan"):
            return {"total": 1, "potential_count": 1}
        return {
            "confirmation_id": "a" * 64,
            "ready_count": 1,
            "total": 1,
            "items": [
                {
                    "source": str(source),
                    "target": str(target),
                    "status": "ready",
                    "verification": "Exact copy of the source audio.",
                }
            ],
        }

    def submit(operation, arguments, *, transport):
        calls.append((operation, arguments, transport))
        return {
            "status": "running",
            "run_id": "b" * 32,
            "progress": {"percent": 25, "done": 1, "total": 4, "eta_seconds": 90},
        }

    def get_run(run_id):
        assert run_id == "b" * 32
        return {
            "status": "completed",
            "run_id": run_id,
            "progress": {"percent": 100},
            "result": {
                "items": [
                    {
                        "id": "c" * 32,
                        "state": "COMMITTED",
                        "scope": str(source),
                        "message": "Converted and verified.",
                    }
                ]
            },
        }

    service = SimpleNamespace(
        operation_runs=runs,
        derived_writes_allowed=lambda: True,
        invoke=invoke,
        submit_operation_run=submit,
        get_operation_run=get_run,
    )
    factory_calls = 0

    def factory():
        nonlocal factory_calls
        factory_calls += 1
        if not via_server:
            return service
        server = SimpleNamespace(
            call=invoke,
            submit=lambda operation, arguments: submit(operation, arguments, transport="api"),
            get=lambda run_id, **_kwargs: get_run(run_id),
        )
        return ToolServerService(object(), server)

    page = FormatConversionPage(factory, confirm=lambda *_: True)
    qtbot.addWidget(page)
    page.open_selection((source,), UserSettings(), audit_on_open=from_library)
    page.show()
    assert page.steps.names == ("Audit", "Review results", "Preview", "Apply", "Undo if needed")
    if not from_library:
        assert page.steps.current == 0
        page.next_button.click()
    qtbot.waitUntil(lambda: page.steps.current == 1)
    page.next_button.click()
    assert page.steps.current == 1
    page.next_button.click()
    qtbot.waitUntil(page.write_button.isEnabled)
    assert page.steps.current == 2
    details = page.preview_table.parentWidget().findChild(QPlainTextEdit, "toolRunDetails")
    assert "Exact copy of the source audio" in details.toPlainText()
    assert len(calls) == 2
    assert calls[0][1]["request"]["scope"]["paths"] == [str(source)]
    page.write_button.click()
    qtbot.waitUntil(lambda: page.progress.value() == 25)
    assert page.steps.current == 3
    assert page.job.active()
    assert "1 of 4 tracks done · 25%" in page.job.line()
    assert "2 min left" in page.job.line()
    qtbot.waitUntil(lambda: page.steps.current == 4 and page.progress.value() == 100)
    assert not page.job.active()
    assert calls[-1][1]["confirmation_id"] == "a" * 64
    assert calls[-1][2] == ("api" if via_server else "desktop")
    assert factory_calls == 1
    page.shutdown()


def test_conversion_pilot_requires_a_distinct_preview_and_confirmation_for_the_remainder(
    qtbot,
    tmp_path: Path,
):
    from beatneat.ui.format_conversion_page import FormatConversionPage

    sources = tuple(tmp_path / f"Track {number:04}.wav" for number in range(1_001))
    requests = []
    confirmations = []
    submitted = []
    approve = True

    def invoke(operation, arguments):
        request = arguments["request"]
        if operation.endswith(".plan"):
            return {"total": len(sources), "potential_count": len(sources)}
        requests.append(request)
        pilot = request.get("pilot_first", False)
        selected = (
            sources[:50] if pilot else tuple(Path(path) for path in request["scope"]["paths"])
        )
        response = {
            "confirmation_id": ("a" if pilot else "b") * 64,
            "ready_count": len(selected),
            "total": len(selected),
            "items": [
                {"source": str(path), "target": str(path.with_suffix(".flac")), "status": "ready"}
                for path in selected
            ],
        }
        if pilot:
            response["pilot"] = {"remaining_paths": [str(path) for path in sources[50:]]}
        return response

    def submit(operation, arguments, *, transport):
        submitted.append(arguments["confirmation_id"])
        return {
            "status": "completed",
            "run_id": "c" * 32,
            "progress": {"percent": 100},
            "result": {
                "items": [
                    {
                        "id": "d" * 32,
                        "state": "COMMITTED",
                        "scope": str(sources[0]),
                        "message": "Converted and verified.",
                    }
                ]
            },
        }

    def confirm(_owner, spec):
        confirmations.append(spec)
        return approve

    service = SimpleNamespace(
        operation_runs=SimpleNamespace(background=False),
        derived_writes_allowed=lambda: True,
        invoke=invoke,
        submit_operation_run=submit,
    )
    page = FormatConversionPage(lambda: service, confirm=confirm)
    qtbot.addWidget(page)
    page.open_selection(sources, UserSettings(), audit_on_open=True)
    page.show()
    qtbot.waitUntil(lambda: page.steps.current == 1)
    page.next_button.click()
    page.location.setCurrentIndex(page.location.findData("mirror_tree"))
    assert not page.pilot_first.isVisibleTo(page)
    page.location.setCurrentIndex(page.location.findData("beside"))
    assert page.pilot_first.isVisibleTo(page) and page.pilot_first.isChecked()
    page.next_button.click()
    qtbot.waitUntil(page.write_button.isEnabled)
    assert "951" in page.status.text()
    page.write_button.click()
    qtbot.waitUntil(lambda: page.next_button.text() == "Preview remaining 951 tracks")
    assert submitted == ["a" * 64]
    assert len(requests) == 1

    page.next_button.click()
    qtbot.waitUntil(page.write_button.isEnabled)
    assert requests[-1]["scope"] == {"paths": [str(path) for path in sources[50:]]}
    assert not requests[-1].get("pilot_first", False)
    page.back_button.click()
    assert page.receipt_rows.rowCount() == 1
    assert page.next_button.text() == "Preview remaining 951 tracks"
    page.next_button.click()
    qtbot.waitUntil(page.write_button.isEnabled)
    assert requests[-1] == requests[-2]
    approve = False
    page.write_button.click()
    assert submitted == ["a" * 64]
    assert len(confirmations) == 2
    approve = True
    page.write_button.click()
    qtbot.waitUntil(lambda: len(submitted) == 2)
    assert submitted == ["a" * 64, "b" * 64]
    page.shutdown()


def test_cancel_asks_first_says_converted_files_stay_and_sends_the_runs_cancel(qtbot) -> None:
    """0.8.61: no Stop. Cancel asks first (the converted files stay, with their Undo) and sends
    the run's cancel, which discards its progress."""

    from beatneat.ui.format_conversion_page import FormatConversionPage
    from beatneat.ui.job_choices import answer_with

    calls = []
    running = {
        "status": "running",
        "run_id": "b" * 32,
        "progress": {"percent": 50, "done": 2, "total": 4, "unit_name": "tracks"},
        "controls": {"pause": True, "cancel": True, "resume": False},
    }

    def cancel(run_id):
        calls.append(("cancel", run_id))
        return {**running, "status": "cancelled", "controls": {"cancel": False}}

    service = SimpleNamespace(
        operation_runs=SimpleNamespace(background=False),
        derived_writes_allowed=lambda: True,
        cancel_operation_run=cancel,
        get_operation_run=lambda _run_id: running,
    )
    page = FormatConversionPage(lambda: service, confirm=lambda *_: True)
    qtbot.addWidget(page)
    page._run = dict(running)
    page._update()
    assert not hasattr(page, "stop_button")
    assert [button.text() for button in (page.pause_button, page.continue_button)] == [
        "Pause",
        "Continue",
    ]
    assert page.cancel_button.text() == "Cancel…" and page.cancel_button.isEnabled()
    with answer_with(cancel=False) as asked:
        page.cancel_button.click()
    assert calls == []
    question = asked[0]
    assert "2 of 4 tracks done" in question.text and "is discarded" in question.text
    assert "stay written" in question.detail and "Undo" in question.detail
    with answer_with(cancel=True):
        page.cancel_button.click()
    qtbot.waitUntil(lambda: calls == [("cancel", "b" * 32)])
    qtbot.waitUntil(lambda: page.status.text().startswith("Cancelled"))
    assert "Undo" in page.status.text()
    page.shutdown()
