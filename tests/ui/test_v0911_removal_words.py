from pathlib import Path
from types import SimpleNamespace

import beatneat.ui
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import library_delete_controller as controller


def test_restoring_a_file_is_explained_in_the_readers_language(monkeypatch):
    seen = []
    monkeypatch.setattr(controller, "confirm_write", lambda window, spec: seen.append(spec))
    job = SimpleNamespace(
        _window=SimpleNamespace(_user_settings=SimpleNamespace(plex_enabled=False)),
        _restore_operations=(),
        job=SimpleNamespace(),
        _end_restore=seen.append,
    )
    with using_catalog(load_catalog("fr")):
        controller.LibraryDeleteController._confirm_restore(
            job, {"confirmation_id": "preview", "restorable": [{"path": "Example.flac"}]}
        )
    spec, cancelled = seen
    assert "Restore" not in spec.title + cancelled
    assert "recovery" not in spec.summary.lower()
    assert "Location" not in spec.rows[0].field
    assert "Check each" not in spec.steps[0]


def test_delete_waits_in_the_readers_language():
    seen = []
    window = SimpleNamespace(
        _safe_mode=False,
        _background_processing_conflicts=lambda paths: True,
        _show_notice_box=lambda title, text, **kwargs: seen.append(title),
    )
    with using_catalog(load_catalog("de")):
        controller.LibraryDeleteController.start_recoverable_library_delete(
            SimpleNamespace(_window=window, _clear_library_delete_context=lambda: None),
            (Path("song.flac"),),
        )
    assert seen and seen[0] != "Delete waiting"


def test_follow_up_refusals_use_everyday_words():
    for program in ("jriver", "kodi"):
        path = Path(beatneat.ui.__file__).parent.parent / "application" / f"{program}_follow_up.py"
        assert "follow-up is not in the journal" not in path.read_text(encoding="utf8")


def test_a_missing_image_copy_names_the_reason_in_the_selected_language():
    from beatneat.ui.change_undo import images_back

    item = {"path": "art/front.jpg", "message": "The recovery copy is missing or unreadable."}
    with using_catalog(load_catalog("es")):
        answer = images_back(
            {"restored_count": 0, "blocked_count": 1, "restores": [{"blocked": [item]}]}
        )
        assert "front.jpg" in answer
        assert "missing or unreadable" not in answer
