"""0.8.62 (T0991): a bad or old checkpoint never stops start-up and is never offered.

* A window opens on a database whose job checkpoints are malformed (a wrong type in the database
  binding, no binding, details the job never writes): the jobs are not paused, each checkpoint is
  set aside, and the window says so once, naming the job.
* Fingerprinting paused, continued, then paused again while its checkpoint can't be written: the
  window says so (status line and the job's Continue tooltip), and after a restart the old place
  is set aside with a notice instead of being offered (which would fingerprint files again).

No worker thread starts; synthetic paths and a temporary database only.
"""

from __future__ import annotations

import gzip
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import beatneat.application.job_checkpoints as checkpoints
from beatneat.application.job_checkpoints import (
    CHECKPOINT_VERSION,
    FOLDER_NAME,
    JobCheckpointStore,
    make_checkpoint,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.ui.durable_job import NOTICES_ATTRIBUTE
from beatneat.ui.main_window import MainWindow


@pytest.fixture
def database(tmp_path: Path) -> Iterator[tuple[Path, SessionFactory]]:
    path = tmp_path / "library" / "inventory.sqlite3"
    path.parent.mkdir()
    engine = create_database(path)
    try:
        yield path, create_session_factory(engine)
    finally:
        engine.dispose()


def _window(qtbot: Any, factory: SessionFactory) -> MainWindow:
    window = MainWindow(factory)
    qtbot.addWidget(window)
    return window


def _write(path: Path, job: str, document: dict[str, Any]) -> None:
    folder = path.parent / FOLDER_NAME
    folder.mkdir(exist_ok=True)
    (folder / f"{job}.json.gz").write_bytes(
        gzip.compress(json.dumps(document).encode("utf-8"), mtime=0)
    )


def _document(path: Path, job: str, **changes: Any) -> dict[str, Any]:
    store = JobCheckpointStore.beside(path)
    binding = store.binding() if hasattr(store, "binding") else str(path)
    document = make_checkpoint(job, ["a.mp3", "b.mp3"], total=5).document(binding)
    document.update({"version": CHECKPOINT_VERSION, **changes})
    return document


def _notices(window: MainWindow) -> list[str]:
    return list(window.__dict__.get(NOTICES_ATTRIBUTE, []))


def test_malformed_checkpoints_never_stop_start_up_and_are_set_aside(
    qtbot: Any, database: tuple[Path, SessionFactory]
) -> None:
    path, factory = database
    _write(path, "fingerprint", _document(path, "fingerprint", database=[]))
    _write(path, "identification", _document(path, "identification", database=None))
    _write(path, "audio_integrity", _document(path, "audio_integrity", details=["x"]))
    _write(path, "library_delete", _document(path, "library_delete", details={"server": "no"}))

    window = _window(qtbot, factory)

    assert not window.fingerprint_controller.job.can_continue()
    assert window.fingerprint_controller.job.state == "idle"
    assert not window.identification_controller.job.can_continue()
    assert not window.audio_tools_controller.integrity_job.can_continue()
    assert not window.library_delete_controller.job.can_continue()
    folder = path.parent / FOLDER_NAME
    assert not list(folder.glob("*.json.gz"))
    assert len(list((folder / "set-aside").glob("*.json.gz"))) == 4
    notices = _notices(window)
    assert len(notices) == 4
    assert any(text.startswith("Fingerprinting could not be continued") for text in notices)
    assert all("nothing was changed" in text for text in notices)

    # The next start finds nothing to say.
    again = _window(qtbot, factory)
    assert not _notices(again)


def test_a_failed_save_after_a_continue_is_said_and_never_offered_after_a_restart(
    qtbot: Any, database: tuple[Path, SessionFactory], monkeypatch: pytest.MonkeyPatch
) -> None:
    path, factory = database
    files = [str(path.parent / "Music" / f"{index:02d}.mp3") for index in range(10)]
    window = _window(qtbot, factory)
    controller = window.fingerprint_controller
    job = controller.job
    started: list[tuple[Path, ...]] = []

    def start(paths: tuple[Path, ...], *, automatic: bool, carried: bool = False) -> None:
        started.append(paths)
        job.begin(len(paths), carried=carried)

    monkeypatch.setattr(controller, "start_fingerprinting_paths", start)
    # Paused after 4 of 10, kept on disk.
    job.begin(10)
    job.advance(4)
    controller.durable.keep(files[4:])
    job.state = "stopped"
    # Continue from there, then a Pause after 6 of 10 that can't be written.
    assert job.continue_()
    assert started == [tuple(Path(item) for item in files[4:])]
    job.advance(2)

    def refuse(_source: object, _target: object) -> None:
        raise PermissionError(13, "refused")

    real_unlink = Path.unlink

    def unlink(self: Path, *args: Any, **kwargs: Any) -> None:
        if self.parent.name == FOLDER_NAME:
            raise PermissionError(13, "refused")
        real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(checkpoints.os, "replace", refuse)
    monkeypatch.setattr(Path, "unlink", unlink)
    controller.durable.keep(files[6:])
    monkeypatch.undo()
    job.state = "stopped"

    text = window.status_label.text()
    assert "couldn't save where this job paused" in text
    assert "until you close the window" in text
    assert "couldn't save where this job paused" in job.controls.continue_tooltip()
    # In this session it still continues from 6 of 10.
    assert controller.durable.saved is not None
    assert controller.durable.saved.remaining == tuple(files[6:])

    restarted = _window(qtbot, factory)
    restored = restarted.fingerprint_controller.job
    assert restored.state == "idle" and not restored.can_continue()
    notices = _notices(restarted)
    assert notices and "was continued after it paused" in notices[0]
    assert list((path.parent / FOLDER_NAME / "set-aside").glob("*.json.gz"))
