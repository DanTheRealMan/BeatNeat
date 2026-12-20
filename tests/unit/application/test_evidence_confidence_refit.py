"""The confidence model refit: a preview with before and after measures, an apply only on its
confirmation, and Undo back to the previous model (temporary databases only)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.accuracy_report_fixtures import Track, build_library

from beatneat.application import evidence_confidence_refit as refit
from beatneat.application import evidence_confidence_refresh
from beatneat.application.evidence_confidence import default_model


def _library(tmp_path: Path) -> Any:
    tracks = [
        *(Track() for _ in range(10)),
        *(Track(outcome="title") for _ in range(4)),
        *(Track(outcome="album") for _ in range(2)),
        Track(outcome="kept"),
        Track(outcome="held"),
    ]
    return build_library(tmp_path, tracks)


def _preview(factory: Any, **arguments: Any) -> dict[str, Any]:
    return refit.preview(factory, folds=2, minimum=8, **arguments)


def test_the_preview_fits_on_the_decisions_and_shows_before_and_after(tmp_path: Path) -> None:
    factory = _library(tmp_path)
    seen: list[tuple[int, int]] = []
    preview = _preview(factory, progress=lambda done, total, _text: seen.append((done, total)))
    assert preview["stored"] is True and preview["stopped"] is False
    # Every decided proposal with a known answer (the hold has none).
    assert preview["examples"] == 17 and preview["folds"] == 2
    assert preview["current_model"] == default_model().name
    assert preview["model"].startswith("evidence-v1-17-")
    # 0.8.58: the facts a client shows instead of a model's internal name.
    assert preview["current_model_facts"] == {
        "decisions": default_model().fitted_on,
        "fitted_at": None,
        "shipped": True,
    }
    assert preview["model_facts"]["decisions"] == 17
    assert preview["model_facts"]["shipped"] is False
    assert preview["model_facts"]["fitted_at"]
    assert preview["confirmation_id"] == preview["preview_id"]
    assert seen[0] == (0, 10) and seen[-1] == (10, 10)  # reading, then 9 fits
    for side in ("before", "after"):
        for name in ("song", "album", "date"):
            measure = preview[side][name]
            assert set(measure) == {"auc", "calibration_error", "confident"}
            assert set(measure["confident"]) == {
                "count",
                "right",
                "share",
                "precision",
                "low",
                "high",
            }
    assert isinstance(preview["improves"], bool)
    # Stored as the one waiting preview; nothing else changed.
    with factory() as session:
        rows = session.execute(
            text("SELECT status, based_on, examples FROM evidence_confidence_models")
        ).all()
        assert [tuple(row) for row in rows] == [("previewed", default_model().name, 17)]
        assert refit.active_model(session).name == default_model().name
    # A second preview replaces the first.
    second = _preview(factory)
    with factory() as session:
        ids = session.execute(text("SELECT id FROM evidence_confidence_models")).scalars().all()
    assert ids == [second["preview_id"]]


def test_a_preview_needs_enough_decisions_and_stops_between_fits(tmp_path: Path) -> None:
    factory = _library(tmp_path)
    with pytest.raises(ValueError, match="at least 500"):
        refit.preview(factory, folds=2)
    calls = {"n": 0}

    def cancelled() -> bool:
        calls["n"] += 1
        return calls["n"] > 3

    assert _preview(factory, is_cancelled=cancelled) == {
        "stopped": True,
        "cancelled": True,
        "stored": False,
        "fits_done": 2,
        "fits_total": 9,
        "continue_note": "Stopped before it finished: nothing was stored.",
    }
    with factory() as session:
        assert (
            session.execute(text("SELECT COUNT(*) FROM evidence_confidence_models")).scalar_one()
            == 0
        )


def test_apply_needs_the_confirmation_and_undo_restores_the_previous_model(
    tmp_path: Path,
) -> None:
    factory = _library(tmp_path)
    preview = _preview(factory)
    with pytest.raises(ValueError, match="32-character"):
        refit.execute(factory, confirmation_id="not-an-id")
    with pytest.raises(ValueError, match="no longer waiting"):
        refit.execute(factory, confirmation_id="f" * 32)
    applied = refit.execute(factory, confirmation_id=preview["confirmation_id"])
    assert applied["model"] == preview["model"]
    assert applied["previous_model"] == default_model().name
    assert applied["undo"]["operation"] == "library.evidence_confidence.refit.undo"
    # Every current research candidate is now from another model: the refresh selects them.
    assert applied["refresh"] == {
        "operation": "library.evidence_confidence.refresh",
        "selected": 36,
    }
    with factory() as session:
        model = refit.active_model(session)
        assert model.name == preview["model"]
        assert evidence_confidence_refresh.count(session, model=model) == 36
    refreshed = evidence_confidence_refresh.refresh(factory, model=refit.active_model_of(factory))
    assert refreshed["model"] == preview["model"] and refreshed["refreshed"] == 36
    # The preview was used once.
    with pytest.raises(ValueError, match="no longer waiting"):
        refit.execute(factory, confirmation_id=preview["confirmation_id"])

    undone = refit.undo(factory, operation_id=applied["operation_id"])
    assert undone["undone"] is True and undone["undone_model"] == preview["model"]
    assert undone["model"] == default_model().name
    assert undone["refresh"]["selected"] == 36
    assert refit.active_model_of(factory).name == default_model().name
    with pytest.raises(ValueError, match="already undone"):
        refit.undo(factory, operation_id=applied["operation_id"])
    with pytest.raises(ValueError, match="No refit"):
        refit.undo(factory, operation_id="e" * 32)


def test_a_preview_is_refused_when_the_model_changed_since(tmp_path: Path) -> None:
    factory = _library(tmp_path)
    first = _preview(factory)
    applied = refit.execute(factory, confirmation_id=first["confirmation_id"])
    stale = _preview(factory)
    # Undo the apply: the stale preview was compared with the refitted model, not this one.
    refit.undo(factory, operation_id=applied["operation_id"])
    with pytest.raises(ValueError, match="changed since the preview"):
        refit.execute(factory, confirmation_id=stale["confirmation_id"])


def test_a_later_refit_must_be_undone_first(tmp_path: Path) -> None:
    factory = _library(tmp_path)
    first = refit.execute(factory, confirmation_id=_preview(factory)["confirmation_id"])
    second_preview = _preview(factory)
    assert second_preview["current_model"] == first["model"]
    assert second_preview["current_model_facts"] == first["model_facts"]
    assert first["model_facts"]["decisions"] == 17 and first["model_facts"]["shipped"] is False
    second = refit.execute(factory, confirmation_id=second_preview["confirmation_id"])
    with pytest.raises(ValueError, match="undo the later refit first"):
        refit.undo(factory, operation_id=first["operation_id"])
    back = refit.undo(factory, operation_id=second["operation_id"])
    assert back["model"] == first["model"]
    assert back["model_facts"] == first["model_facts"]
    assert refit.undo(factory, operation_id=first["operation_id"])["model"] == (
        default_model().name
    )
