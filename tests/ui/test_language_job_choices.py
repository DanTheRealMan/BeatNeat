"""Pause and cancellation questions describe the choices in the viewer's language."""

from copy import deepcopy
from typing import Any

import pytest
from PySide6.QtCore import QObject

from beatneat.messages import display_number, load_catalog, using_catalog
from beatneat.ui import job_choices
from beatneat.ui.activity_jobs import job_name
from beatneat.ui.window_jobs import JobControls, WindowJob

_DRAFTS = ("de", "fr", "es", "pseudo")


@pytest.mark.parametrize("language", _DRAFTS)
def test_cancelling_a_write_never_promises_to_reverse_it(language: str) -> None:
    with using_catalog(load_catalog(language)):
        name = "Repairing genres"
        running = job_choices.cancel_question(name, done=12345, total=23000, writes_files=True)
        paused = job_choices.cancel_question(
            name, done=12345, total=23000, writes_files=True, paused=True
        )
        read = job_choices.cancel_question(name, paused=True)
        assert job_name(name) in running.title and job_name(name) in running.text
        assert name not in running.title and name not in paused.text
        assert display_number(12345) in running.text and display_number(23000) in running.text
        assert "files" not in running.text and "its progress" not in running.text
        assert running.text != paused.text and running.detail == paused.detail
        assert running.detail != read.detail
        assert "No more files" not in running.detail
        assert "already finished" not in read.detail
        if language != "pseudo":
            assert {"de": "rückgängig", "fr": "annuler", "es": "deshacer"}[
                language
            ] in running.detail.lower()


@pytest.mark.parametrize("language", _DRAFTS)
def test_paused_question_preserves_custom_names_units_and_choices(language: str) -> None:
    saved: dict[str, Any] = {
        "progress": {"done": 1, "total": 12000, "unit_name": "tracks"},
        "status": "paused",
    }
    original = deepcopy(saved)
    with using_catalog(load_catalog(language)):
        with job_choices.answer_with(start="start_over") as asked:
            assert (
                job_choices.run_start_choice(None, "Finding lyrics", saved, writes_files=True)
                == "start_over"
            )
        question = asked[0]
        assert isinstance(question, job_choices.StartQuestion)
        assert "Finding lyrics" not in question.title
        assert "is paused" not in question.text
        assert "tracks" not in question.text and "tracks" not in question.continue_label
        assert display_number(12000) in question.text
        assert display_number(12000) in question.continue_label
        assert "Start over discards" not in question.detail
        assert saved == original
        custom = job_choices.start_question("My {job}", done=3, total=None, unit="x {n} y")
        assert "My {job}" in custom.title and "My {job}" in custom.text
        assert "x {n} y" in custom.text and "x {n} y" in custom.continue_label
        assert "is paused" not in custom.text
        assert "The job" not in job_choices.cancel_question("").title
        assert "The job" not in job_choices.start_question("The job", done=1, total=0).title


@pytest.mark.parametrize("language", _DRAFTS)
def test_unit_choices_and_paused_job_state_survive_translation(language: str) -> None:
    job: WindowJob[QObject] = WindowJob(
        "genre_repair",
        label="Repairing genres",
        controls=JobControls(
            pause=True,
            stop=True,
            continue_after_stop=True,
            writes_files=True,
        ),
        on_continue=lambda: True,
    )
    job.begin(12000)
    job.advance(2010, 12000)
    job.state = "stopped"
    with using_catalog(load_catalog(language)):
        with job_choices.answer_with(start=None) as asked:
            assert not job_choices.guard_start(None, job)
        assert len(asked) == 1
        assert job_name(job.label) in asked[0].title
        assert display_number(2010) in asked[0].text
        assert job.label == "Repairing genres" and job.key == "genre_repair"
        assert job.state == "stopped" and job.progress.done == 2010
        for unit in (
            "files",
            "tracks",
            "folders",
            "records",
            "covers",
            "groups",
            "pictures",
            "rows",
        ):
            reader = job_choices.start_question("Synthetic", done=1, total=None, unit=unit)
            assert unit not in reader.continue_label
            assert unit not in reader.text
