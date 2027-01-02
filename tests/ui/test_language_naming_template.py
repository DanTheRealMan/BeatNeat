"""The trial translates instructions around naming parts, leaving the template intact."""

import pytest
from PySide6.QtWidgets import QFormLayout, QWidget
from pytestqt.qtbot import QtBot

from beatneat.config import UserSettings
from beatneat.domain.naming_parts import NAMING_PARTS
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.path_naming_settings import PathNamingSettingsGroup


@pytest.mark.parametrize(
    ("language", "name", "tip", "unavailable"),
    [
        (
            "de",
            "„{part}“ zur Pfadvorlage hinzufügen",
            "Fügt < ({year})> ein",
            "Kein Beispiel verfügbar. Die Pfadvorlage funktioniert noch nicht.",
        ),
        (
            "fr",
            "Ajouter «\u00a0{part}\u00a0» au modèle de chemin",
            "Ajoute < ({year})>",
            "Aucun exemple disponible. Le modèle de chemin ne fonctionne pas encore.",
        ),
        (
            "es",
            "Añadir «{part}» a la plantilla de ruta",
            "Añade < ({year})>",
            "No hay ningún ejemplo disponible. La plantilla de ruta aún no funciona.",
        ),
    ],
    ids=["de", "fr", "es"],
)
def test_naming_instructions_keep_the_actual_button_label_and_insert(
    qtbot: QtBot, language: str, name: str, tip: str, unavailable: str
) -> None:
    with using_catalog(load_catalog(language)):
        page = QWidget()
        qtbot.addWidget(page)
        group = PathNamingSettingsGroup(UserSettings(), parent=page)
        group.add_rows(QFormLayout(page))
        buttons = group.parts_picker.buttons
        assert buttons["year"].accessibleName() == name.format(part=buttons["year"].text())
        assert buttons["year"].toolTip() == tip
        for part in NAMING_PARTS:
            button = buttons[part.name]
            assert button.text() in button.accessibleName()
            assert part.insert.strip() in button.toolTip()
        combo = group.naming_preset_setting
        combo.setCurrentIndex(combo.findData("custom"))
        edit = group.naming_template_setting
        edit.setText("{album}/{composer}.mp3")
        assert group.naming_pattern_preview.text() == unavailable
        assert edit.text() == "{album}/{composer}.mp3"
        edit.setText("{title}.mp3")
        edit.setCursorPosition(0)
        buttons["year"].click()
        assert edit.text() == "{title}< ({year})>.mp3"


@pytest.mark.parametrize(
    ("lang", "year", "heading", "missing", "rename", "parts"),
    [
        ("de", "Jahr", "Fertige Muster", "Ohne Jahr", "Umbenennen", "Musterbestandteile"),
        ("fr", "Année", "Modèles prédéfinis", "Sans année", "Renommer", "Éléments du modèle"),
        ("es", "Año", "Patrones predefinidos", "Sin año", "Cambiar nombre", "Partes del patrón"),
    ],
    ids=["de", "fr", "es"],
)
def test_naming_picker_preserves_data_while_instructions_follow_the_draft(
    qtbot: QtBot, lang: str, year: str, heading: str, missing: str, rename: str, parts: str
) -> None:
    from beatneat.domain.naming import NAMING_PRESETS

    with using_catalog(load_catalog(lang)):
        page = QWidget()
        qtbot.addWidget(page)
        form = QFormLayout(page)
        group = PathNamingSettingsGroup(UserSettings(), parent=page)
        group.add_rows(form)
        picker = group.parts_picker
        assert picker.buttons["year"].text() == year
        assert form.labelForField(picker).text() == parts
        assert group.naming_preset_list.accessibleName() == heading
        assert rename in group.write_policy.text()
        assert "Choose a part" not in picker.hint.text()
        assert "<" in picker.hint.text() and ">" in picker.hint.text()
        for part in NAMING_PARTS:
            button = picker.buttons[part.name]
            assert button.accessibleDescription() != part.explanation
            assert part.insert.strip() in button.toolTip()
        combo = group.naming_preset_setting
        for preset in NAMING_PRESETS:
            row = combo.findData(preset.preset_id)
            combo.setCurrentIndex(row)
            assert group.values()["naming_template"] == preset.template
            assert group.naming_preset_list.currentRow() == row
            item = group.naming_preset_list.item(row)
            assert item.text().splitlines()[0] == combo.currentText()
            assert preset.template in item.toolTip()
            if "{year}" in preset.template:
                assert year in item.text()
                preview = group.naming_pattern_preview.text()
                assert "1969" in preview and missing in preview


@pytest.mark.parametrize(
    ("language", "verb", "moves"),
    [("de", "umbenannt", "verschoben"), ("fr", "renommés", "déplacés"), ("es", "nombre", "mueven")],
)
def test_setup_distinguishes_renaming_from_moving_in_each_draft(
    language: str, verb: str, moves: str
) -> None:
    from beatneat.ui.first_run import names_note

    with using_catalog(load_catalog(language)):
        flat = names_note(UserSettings(naming_template="{artist} - {title}.mp3"))
        default = names_note(UserSettings())
        own = names_note(UserSettings(naming_template="{first_letter}/{title}.mp3"))
        assert verb in flat and moves not in flat
        assert default != own
        assert all(verb in note and moves in note for note in (default, own))
        assert names_note(UserSettings(path_update_mode="keep_current")) == ""
        assert names_note(UserSettings(naming_template="{broken")) == ""


@pytest.mark.parametrize(
    ("language", "label"),
    [("de", "Fertige Muster"), ("fr", "Modèles prédéfinis"), ("es", "Patrones predefinidos")],
)
def test_deferred_pattern_search_keeps_the_english_index_and_shows_the_local_topic(
    qtbot: QtBot, language: str, label: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from beatneat.ui import settings_workspace
    from beatneat.ui.path_naming_settings import DISPLAYS
    from beatneat.ui.settings_deferred import DeferredSettingsRows
    from beatneat.ui.settings_rehome import SourceRow

    with using_catalog(load_catalog(language)):
        marker = DeferredSettingsRows(
            (), lambda _form: pytest.fail("built editors"), displays=DISPLAYS
        )
        qtbot.addWidget(marker)
        row = SourceRow("tags", QFormLayout(), None, marker, True, (), 0, key="naming_template")
        workspace = SimpleNamespace(
            _switch_row=None,
            _profile_row=None,
            _header_references=(),
            _overviews=(),
            _inbox_window=None,
        )
        monkeypatch.setattr(settings_workspace, "collect_rows", lambda *_: [])
        entries = settings_workspace.SettingsWorkspace._build_search_entries(
            workspace, [(row, 0, False, "Settings")]
        )
        entry = next(item for item in entries if item.control == "namingPresetList")
        assert entry.topic == label
        assert label.casefold() in entry.searchable_text
        assert "ready-made patterns" in entry.searchable_text


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_pattern_advice_in_the_example_preserves_the_rendered_path(
    qtbot: QtBot, language: str
) -> None:
    from beatneat.domain.naming_parts import pattern_note
    from beatneat.ui.naming_errors import naming_error_text

    template = "{artist}/<{year}>/{album}/{title}.mp3"
    note = pattern_note(template)
    assert note
    page = QWidget()
    qtbot.addWidget(page)
    group = PathNamingSettingsGroup(UserSettings(), parent=page)
    with using_catalog(load_catalog(language)):
        text = group._example(template)
        assert text.endswith(naming_error_text(note)) and note not in text
        assert "Example Artist" in text and "Example Song.mp3" in text


@pytest.mark.parametrize(
    ("language", "prefix", "problem"),
    [
        ("de", "Die Pfadvorlage des Profils", "{year} kann fehlen."),
        ("fr", "Le modèle de chemin du profil", "{year} peut manquer."),
        ("es", "La plantilla de ruta del perfil", "Puede faltar {year}."),
    ],
    ids=["de", "fr", "es"],
)
def test_profile_refusal_translates_only_the_complete_known_naming_error(
    language: str, prefix: str, problem: str
) -> None:
    from types import SimpleNamespace

    from beatneat.application.settings_profile import SettingsProfileError, SettingsProfileService
    from beatneat.ui import named_profiles_controller as profiles

    service = SettingsProfileService()
    settings = UserSettings()
    document = service.portable_document(settings)
    document["settings"]["naming_template"] = "{album}/{year}/{title}.mp3"
    with using_catalog(load_catalog(language)), pytest.raises(SettingsProfileError) as refused:
        service.preview_document(document, settings)
    source = str(refused.value)
    assert source.startswith("The profile's path template does not work in this BeatNeat. ")
    seen: list[str] = []
    dialog = SimpleNamespace(
        isVisible=lambda: True, set_busy=lambda _: None, status=SimpleNamespace(setText=seen.append)
    )
    receiver = SimpleNamespace(
        _request_thread=None,
        _request_worker=None,
        _completion=None,
        _closed=False,
        _dialog=dialog,
        _refresh_dialog=False,
    )
    with using_catalog(load_catalog(language)):
        for text in [source, source + " Extra detail."]:
            receiver._reply = profiles._Reply(refusal=text)
            profiles.NamedProfilesController._finish_request(receiver)
            assert receiver._reply.refusal == text
    assert seen[0].startswith(prefix) and problem in seen[0] and "< ({year})>" in seen[0]
    assert seen[1] == source + " Extra detail."
