"""The question and receipt name the files, independently of the number of tag changes."""

from typing import Any

from beatneat.ui.duplicates_controller import removal_confirmation
from beatneat.ui.tool_adapters_duplicates import DuplicateCopiesTool
from beatneat.ui.tool_model import ApplyOutcome
from beatneat.ui.tool_status_line import OutcomeCard


def test_receipt_lists_only_what_finished_and_clears_on_the_next_step(qtbot: Any) -> None:
    card = OutcomeCard()
    qtbot.addWidget(card)
    card.show_outcome("Restored 7 files.")
    paths = tuple(f"Album/Song {i}.mp3" for i in range(7))
    card.show_files(paths)
    assert "and 2 more" in card.accessibleName()
    assert "Song 5" not in card.accessibleName()
    card.files_button.click()
    assert card.files_list.toPlainText().splitlines() == list(paths)
    card.show_outcome("Stopped.")
    assert card.files_list.isHidden() and card.files_button.isHidden()
    assert "Song" not in card.accessibleName()


def test_only_five_names_up_front_and_every_path_in_the_list() -> None:
    files = [f"Album/Song {n}.flac" for n in range(7)]
    question = removal_confirmation(
        {
            "files_removed": len(files),
            "groups": [{"remove_paths": files}],
            "removal_destinations": dict.fromkeys(files, "managed_recovery"),
        }
    )
    assert "7 files" in question.scope and "and 2 more" in question.scope
    assert all(f"Song {n}.flac" in question.scope for n in range(5))
    assert "Song 5" not in question.scope
    assert question.other_files.splitlines() == files
    assert question.can_undo and not question.no_undo


def test_bin_never_gains_an_undo_badge() -> None:
    question = removal_confirmation(
        {
            "files_removed": 1,
            "groups": [{"remove_paths": ["One.mp3"]}],
            "removal_destinations": {"One.mp3": "windows_recycle_bin"},
        }
    )
    assert question.no_undo and not question.can_undo


def test_restoring_copies_does_not_guarantee_the_kept_tags_are_reversed() -> None:
    spec = DuplicateCopiesTool().undo_spec(
        ApplyOutcome("", "run", 1, context={"paths": ["Bay.mp3"]})
    )
    assert "Bay.mp3" in spec.scope
    assert "where possible" in spec.summary
