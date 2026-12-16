"""0.7.64: the Full Auto summary counts reviewed covers (artwork_choices) that were not embedded."""

from beatneat.ui.full_auto_panel import FullAutoDecisionPanel


def test_finished_panel_counts_reviewed_covers_not_embedded(qtbot, tmp_path):
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    path = tmp_path / "B.W. Stevenson - My Maria.mp3"
    panel.begin((path,))
    item = {
        "path": str(path),
        "outcome": "applied",
        "applied": True,
        "requires_attention": True,
        "metadata_operation_id": "verified-write",
        "artwork_choice_not_applied": True,
        "artwork_choice_not_applied_reason": "release_preserved",
    }
    panel.set_finished(
        {
            "count": 1,
            "applied_count": 1,
            "artwork_choice_not_applied_count": 1,
            "items": [item],
        }
    )
    assert panel.state_badge.text() == "Attention"
    assert "1 reviewed cover(s) not embedded" in panel.summary_label.text()


def test_finished_panel_without_unapplied_choices_is_unchanged(qtbot, tmp_path):
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    path = tmp_path / "song.mp3"
    panel.begin((path,))
    item = {"path": str(path), "outcome": "applied", "applied": True}
    panel.set_finished(
        {"count": 1, "applied_count": 1, "artwork_choice_not_applied_count": 0, "items": [item]}
    )
    assert panel.state_badge.text() == "Completed"
    assert "reviewed cover" not in panel.summary_label.text()
