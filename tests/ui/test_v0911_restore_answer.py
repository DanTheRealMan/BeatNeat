from unittest.mock import MagicMock

from beatneat.ui.library_delete_controller import LibraryDeleteController


def test_stopping_before_the_first_file_never_claims_verification() -> None:
    controller = MagicMock()
    controller._restore_left = ()
    LibraryDeleteController._finish_restore(controller, "restore", {"restored": []}, None)
    answer = controller._end_restore.call_args.args[0]
    assert "No files were restored." in answer
    assert "verified" not in answer
    controller._window.shell.announce.assert_not_called()
