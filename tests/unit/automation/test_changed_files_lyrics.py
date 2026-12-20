"""A fully synthetic lyric review with a stub gateway; no provider calls."""

from tests.unit.automation.test_changed_files import engine
from tests.unit.automation.test_review_lyrics import _enable, _execute, _preview
from tests.unit.automation.test_review_lyrics import library as _fixture

library = _fixture


def test_lyrics_apply_and_undo_follow_only_the_proven_file(library, monkeypatch):
    service, path = library
    _enable(service, monkeypatch)
    original = path.read_bytes()
    check = engine(service)
    assert check.run(remember=True)["counts"] == {"remembered": 1}
    preview = _preview(service, path)
    result = _execute(service, path, preview["confirmation_id"])
    assert path.read_bytes() != original
    assert check.run()["counts"] == {"written": 1}
    service.invoke("review.undo", {"operation_id": result["operation_id"]})
    assert path.read_bytes() == original
    assert check.run()["counts"] == {"written": 1}
