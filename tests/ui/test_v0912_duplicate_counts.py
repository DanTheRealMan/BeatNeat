from typing import Any

from beatneat.ui.duplicate_patterns_view import DuplicatePatternsView


def test_a_filtered_pattern_keeps_its_whole_removal_count(qtbot: Any) -> None:
    view = DuplicatePatternsView()
    qtbot.addWidget(view)
    view.search.setText("blue")
    counts = [
        dict(
            id="bitrate",
            label="Quality",
            rule="Quality",
            groups=400,
            removable_groups=340,
            matching_groups=12,
        )
    ]
    view.set_counts(counts, "bitrate", pilot_count=10, stale=False)
    assert "12 of 340" in view.pattern_button.text()
    assert "12 of 340" in view.pattern_button.accessibleName()
    assert view.selected_group_count() == 340
    assert not view.remove.isEnabled()
    view.set_skipped_count(21, matching=2)
    assert "2 of 21" in view.subset_buttons["skipped"].text()
    view.search.clear()
    view.set_counts(counts, "bitrate", pilot_count=10, stale=False)
    assert "12 of" not in view.pattern_button.text()
    assert view.remove.isEnabled()
