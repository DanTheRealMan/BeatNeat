"""State transitions of the Review queue."""

from tests.ui.test_v0858_review_facets import _item

from beatneat.ui.review_facets import ReviewDynamic, state_bits


def test_tabs_partition_each_transition_including_skips_and_undo() -> None:
    from beatneat.application.review_rows import review_state_word_pair
    from beatneat.config import UserSettings
    from beatneat.ui.review_queue_index import build_review_queue_index

    for state, status, undone, skipped, expected in (
        ("required", "proposed", False, 0, "decide"),
        ("required", "proposed", False, 1, "skipped"),
        ("approved", "selected", False, 1, "approved"),
        ("not_ready", "applied", False, 1, "applied"),
        ("not_ready", "applied", True, 0, "decide"),
        ("not_ready", "applied", True, 1, "decide"),
        ("required", "proposed", False, 0, "decide"),
        ("approved", "selected", False, 0, "approved"),
        ("not_ready", "applied", False, 0, "applied"),
    ):
        item = _item(
            98, review_state=state, candidate_status=status, apply_undone=undone, saved_cover=True
        )
        index = build_review_queue_index([item], settings=UserSettings(), roots=())
        dynamic = ReviewDynamic(skipped=skipped)
        tabs = ("decide", "approved", "applied", "skipped")
        assert [key for key in tabs if state_bits(index.facets(), key, dynamic)] == [expected]
        if undone:
            assert (
                review_state_word_pair(item, has_metadata_changes=True, artwork_updated=False)[0]
                == "Undone"
            )


def test_applied_summary_compares_saved_match_with_approved_values() -> None:
    from beatneat.application.why_builder import WhyContext
    from beatneat.ui.review_items import applied_summary

    row = _item(98, candidate_status="applied", review_state="not_ready", proposed_title="The Hill")
    assert "Hill → The Hill" in applied_summary(row, WhyContext(title="Hill"))
    assert "No changes" not in applied_summary(row, None)


def test_default_columns_show_warning_and_undo_without_losing_score_order() -> None:
    from PySide6.QtCore import Qt

    from beatneat.config import UserSettings
    from beatneat.domain.musicbrainz_recheck import RECHECK_MARKER
    from beatneat.ui.review_queue_index import (
        CELL_KEYS,
        CELL_TEXTS,
        CHANGES_COLUMN,
        CONFIDENCE_COLUMN,
        build_review_queue_index,
    )

    items = [_item(1, reason=RECHECK_MARKER), _item(1, apply_undone=True), _item(1)]
    index = build_review_queue_index(items, settings=UserSettings(), roots=())
    warning, undone, normal = index.cells
    from beatneat.ui.review_queue_model import ReviewQueueModel

    assert warning[CELL_TEXTS][CONFIDENCE_COLUMN] == "⚠ " + normal[CELL_TEXTS][CONFIDENCE_COLUMN]
    assert warning[CELL_TEXTS][CHANGES_COLUMN] == normal[CELL_TEXTS][CHANGES_COLUMN]
    model = ReviewQueueModel()
    model.reset_rows([2, 0], index.cells, orders=index)
    marked = model.index(1, CONFIDENCE_COLUMN)
    assert "MusicBrainz" in marked.data(Qt.ItemDataRole.ToolTipRole)
    assert "MusicBrainz" in marked.data(Qt.ItemDataRole.AccessibleTextRole)
    assert not model.index(0, CONFIDENCE_COLUMN).data(Qt.ItemDataRole.ToolTipRole)
    score = normal[CELL_TEXTS][CONFIDENCE_COLUMN]
    assert undone[CELL_TEXTS][CONFIDENCE_COLUMN] == f"Original match {score} · Undone"
    assert undone[CELL_KEYS][CONFIDENCE_COLUMN] == normal[CELL_KEYS][CONFIDENCE_COLUMN]
    assert warning[CELL_KEYS][CONFIDENCE_COLUMN] == normal[CELL_KEYS][CONFIDENCE_COLUMN]
