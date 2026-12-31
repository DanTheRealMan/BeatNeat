from typing import Any
from unittest.mock import Mock


def test_navidrome_has_a_way_to_stop_waiting(qtbot: Any) -> None:
    from beatneat.ui.media_server_settings import MediaServerSettingsGroup, UserSettings
    from beatneat.ui.shell_wiring import _HOME_SETTINGS_FIELDS

    service = Mock()
    service.submit_operation_run.return_value = {"run_id": "one"}
    service.get_operation_run.return_value = {"status": "running", "progress": {"message": "idle"}}
    controls = MediaServerSettingsGroup(
        UserSettings(),
        can_store_credentials=lambda: False,
        mark_changed=Mock(),
        saved_lidarr=Mock(),
        check_lidarr=Mock(),
        ui_service=lambda: service,
    )
    row = controls._rows["navidrome"]
    qtbot.addWidget(row)
    row.enabled.setChecked(True)
    controls._navidrome_scan.click()
    qtbot.waitUntil(lambda: not controls._navidrome_runner.busy or service.get_operation_run.called)
    assert controls._navidrome_scan.text() == "Stop waiting"
    controls._navidrome_scan.click()
    qtbot.waitUntil(lambda: not controls._navidrome_runner.busy)
    service.cancel_operation_run.assert_called_once_with("one")
    assert _HOME_SETTINGS_FIELDS["navidrome"] == "media_server_navidrome"
