"""Translated Settings captions keep their English references and machine values."""

from pathlib import Path

import pytest
from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QPushButton, QWidget
from tests.ui.test_v08xs_settings_workspace import _window

from beatneat.config import UserSettings
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.field_policy_settings import FieldPolicySettingsGroup
from beatneat.ui.review_evidence_settings import ReviewEvidenceSettingsGroup
from beatneat.ui.settings_layout import GROUP_KEYS, SETTINGS_GROUPS
from beatneat.ui.tray import Menu
from beatneat.ui.v0797a_settings import WritePath0797aSettingsGroup
from beatneat.ui.v0798b_settings import PartB0798SettingsGroup
from beatneat.ui.write_safety_settings import FileWritePolicySettingsGroup


@pytest.mark.parametrize(
    ("language", "caption", "option"),
    [
        ("de", "Sicherungsstrategie", "Vollständige Dateisicherung"),
        ("fr", "Stratégie de sauvegarde", "Sauvegarde complète du fichier"),
        ("es", "Estrategia de copia de seguridad", "Copia de seguridad del archivo completo"),
    ],
)
def test_choices_and_fields_translate_without_changing_values(qtbot, language, caption, option):
    settings = UserSettings()
    with using_catalog(load_catalog(language)):
        widget = QWidget()
        qtbot.addWidget(widget)
        form = QFormLayout(widget)
        policy = FileWritePolicySettingsGroup(settings)
        policy.add_rows(form)
        backup = policy.controls["backup_strategy"]
        assert form.labelForField(backup).text() == caption
        assert backup.currentText().startswith(option)
        assert backup.currentData() == "full_file"
        backup.setCurrentIndex(backup.findData("database_history"))
        assert "Undo" not in backup.currentText()
        assert policy.values()["backup_strategy"] == "database_history"
        for group, key in (
            (WritePath0797aSettingsGroup(settings), "frames_only_backup"),
            (PartB0798SettingsGroup(settings), "library_manifest_scope"),
            (ReviewEvidenceSettingsGroup(settings), "review_why_pane_start"),
        ):
            group.add_rows(form)
            control = group.controls[key]
            assert form.labelForField(control).text() != SETTINGS_BY_FIELD[key].topic
            assert "Recommended" not in control.itemText(0)
            assert group.values()[key] == getattr(settings, key)
        fields = FieldPolicySettingsGroup(settings)
        fields.add_rows(form)
        box = fields.policies["cover"]
        box.setCurrentIndex(box.findData("never_change"))
        assert box.currentText() != "Never change"
        assert fields.values()["field_policy_cover"] == "never_change"
    assert SETTINGS_BY_FIELD["backup_strategy"].topic == "Backup strategy"


def test_draft_group_search_and_cleanup_have_the_same_targets(qtbot, tmp_path: Path):
    with using_catalog(load_catalog("de")):
        window = _window(qtbot, tmp_path / "settings.sqlite3")
        workspace = window.settings_workspace
        i = GROUP_KEYS.index("safety")
        assert workspace.group_choice.itemData(i) == "safety"
        assert workspace.group_choice.itemText(i) == "Sicherungen und Wiederherstellung"
        assert workspace.group_index.item(i).text() == workspace.group_choice.itemText(i)
        for query in ("Sicherungsstrategie", "Backup strategy"):
            workspace.search_box.setText(query)
            assert any(
                "Sicherungsstrategie" in workspace.search_results.item(j).text()
                for j in range(workspace.search_results.count())
            )
        workspace.search_box.clear()
        page = workspace.open_group("safety")
        assert workspace.current_group() == "safety"
        assert any(
            label.text() == "Sicherungen und Rückgängig machen"
            for label in page.findChildren(QLabel)
        )
        clear = page.findChild(QPushButton, "clearAllBackupsButton")
        assert clear.text() == "Alle Sicherungen löschen…"
        destination = page.findChild(QComboBox, "backupClearDestinationComboBox")
        assert [destination.itemData(n) for n in range(2)] == ["recycle_bin", "permanent"]
        assert "nicht wiederherstellbar" in destination.itemText(1).casefold()
        assert destination.currentData() == "recycle_bin"
    assert SETTINGS_GROUPS[i].label == "Backups and recovery"


def test_tray_close_caption_does_not_choose_an_action(qtbot):
    calls = []
    with using_catalog(load_catalog("es")):
        menu = Menu(dispatch=lambda action, state: calls.append((action, state)))
        qtbot.addWidget(menu)
        assert menu.close_icon.text() == "Cerrar este icono…"
        menu.close_icon.trigger()
        assert calls == [("close", menu.view)]


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_the_writer_explanation_matches_review_tools_and_status(qtbot, tmp_path, language):
    from dataclasses import replace

    from tests.ui.test_v0775_writer_takeover_window import (
        DESKTOP_WRITER_KIND,
        MCP_SERVER_KIND,
        SERVER,
        _writer_actions,
    )
    from tests.ui.test_v0775_writer_takeover_window import _window as writer_window

    from beatneat.ui import review_messages as words

    with using_catalog(load_catalog(language)):
        window, _writer, lease, _, transport = writer_window(qtbot, tmp_path)
        controller = window.writer_lease_controller
        qtbot.waitUntil(lambda: not controller._tool_server_probe.busy, timeout=10_000)
        for holder, answered, action, reason in (
            (SERVER, False, words.WRITER_CHECK_SERVER, words.WRITER_WAITING),
            (SERVER, True, words.SETTINGS_ACTION_TAKE_OVER, words.WRITER_ANSWERED),
            (replace(SERVER, kind=MCP_SERVER_KIND), False, None, words.WRITER_HELPER),
            (replace(SERVER, kind=DESKTOP_WRITER_KIND), False, None, words.WRITER_WINDOW),
            (replace(SERVER, kind="unknown"), False, None, words.WRITER_PROCESS),
        ):
            lease.other_holder_record = holder
            lease.other_holder = holder.describe()
            controller._server_holder = holder.holder if answered else None
            controller.show_database_writer_state()
            expected = reason()
            assert expected != reason.text
            assert _writer_actions(window) == ([action()] if action else [],) * 3
            assert window.top_bar.writer_chip.toolTip() == expected
            assert window.settings_controls.writer_handover_row.status.text() == expected
            assert controller.unrouted_tool_reason() == expected
            assert controller.review_read_only_hint("approve") == expected
            show = window.review_approvals_controller._show_review_status
            controller.show_review_refusal(
                controller.review_refusal_text("Not approved", "approve"), show
            )
            status = window.status_label.text()
            assert "Not approved" not in status and status.endswith(expected)
            assert window.review_page.review_action_status.toolTip() == status
            assert status in window.banners.banner("writer").text()
        assert not transport.requests


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_stale_decisions_uses_the_visible_names_in_each_draft(language):
    from beatneat.ui import review_messages as words
    from beatneat.ui.logic_settings import STALE_ROUTE_ROW
    from beatneat.ui.settings_captions import (
        advanced_caption,
        field_caption,
        group_caption,
        section_caption,
    )
    from beatneat.ui.settings_layout import GROUPS_BY_KEY, placement

    key = "reviewer_decision_stale_route"
    item = placement(key)
    group = GROUPS_BY_KEY[item.group]
    with using_catalog(load_catalog(language)):
        parts = [group_caption(group), section_caption(group.key, group.section(item.section))]
        if not item.essential:
            parts.append(advanced_caption(group))
        parts.append(field_caption(key, STALE_ROUTE_ROW))
        location = " > ".join(parts)
        assert location in words.STANDING_STALE_ROUTE()
        assert location in words.STANDING_OBSOLETE()


def test_read_only_banner_uses_the_same_takeover_caption(qtbot, tmp_path: Path):
    from tests.ui.test_v0775_writer_takeover_window import _answered, _notices, _publish
    from tests.ui.test_v0775_writer_takeover_window import _window as writer_window

    with using_catalog(load_catalog("de")):
        window, *_ = writer_window(qtbot, tmp_path)
        _publish(tmp_path)
        _answered(qtbot, window)
        window.show_read_only_notice()
        [notice] = _notices(window, "readOnlyStartupNotice")
        button = notice.findChild(QPushButton, "readOnlyTakeOverButton")
        assert button is not None
        assert button.text() == "Schreibzugriff übernehmen…"


def test_setup_controls_match_the_draft_windows_they_open(qtbot, tmp_path: Path, monkeypatch):
    from beatneat.ui import program_download

    monkeypatch.setattr(program_download, "can_download", lambda name: name == "fpcalc")
    with using_catalog(load_catalog("de")):
        window = _window(qtbot, tmp_path / "controls.sqlite3")
        workspace = window.settings_workspace
        workspace.open_group("updates")
        addons = window.findChild(QPushButton, "manageOptionalAddonsButton")
        workspace.open_field("fingerprint_executable")
        get = window.findChild(QPushButton, "settingsGetFpcalcButton")
        panel = window.help_panel
        panel.show_topic("overview")
        panel.ensure_built()
        link = panel.findChild(QPushButton, "helpSetupLink")
        assert addons is not None and get is not None and link is not None
        heading = addons.parentWidget().findChild(QLabel, "maintenanceTaskName")
        assert (heading.text(), addons.text(), addons.accessibleName()) == (
            "Erweiterungen",
            "Hinzufügen oder entfernen…",
            "Erweiterungen hinzufügen oder entfernen",
        )
        assert get.text() == get.accessibleName() == "Chromaprint holen"
        assert panel.setup_action.text() == link.text() == "BeatNeat einrichten"
