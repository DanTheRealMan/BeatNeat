from unittest.mock import MagicMock

from beatneat.ui.activity_wiring import ActivityController


def test_a_local_undo_in_a_read_only_window_explains_before_the_question() -> None:
    controller = MagicMock(spec=ActivityController)
    controller._window = window = MagicMock()
    window.database_writer_state = "read_only"
    lease = window.writer_lease_controller
    lease.tool_server_holder.return_value = None
    lease.unrouted_tool_reason.return_value = "Another window is writing."
    entry = MagicMock(source="review", undo_operation=None, batch_undo_operation_id=None)
    assert (
        ActivityController._undo_writer_blocker(controller, entry) == "Another window is writing."
    )
    lease.tool_server_holder.return_value = object()
    assert ActivityController._undo_writer_blocker(controller, entry) is None
