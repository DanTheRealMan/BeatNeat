"""0.9.10: a control nobody touched gives back exactly the stored setting.

The standing check goes through every editor of Settings with values between two steps of its
control, saves something else, and finds every other setting as it was. Beside it: an import, a
contradiction saved elsewhere, the setup window, folder names that hold a separator, and the
number fields of a tool page. Synthetic settings only.
"""

from __future__ import annotations

import typing
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QAbstractButton, QApplication, QDoubleSpinBox, QPlainTextEdit

from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.name_lists import join_names, split_names
from beatneat.domain.placeholder_tags import library_containers
from beatneat.ui import settings_form
from beatneat.ui.exact_values import GIB, show_number
from beatneat.ui.main_window import MainWindow
from beatneat.ui.playlist_rule_rows import PlaylistRules
from beatneat.ui.settings_deferred import DeferredSettingsGroup

MIB = 1024**2


class Desktop:
    """A window and the settings another client saves beside it."""

    def __init__(self, folder: Path, saved: UserSettings) -> None:
        self.factory: SessionFactory = create_session_factory(
            create_database(folder / "inventory.sqlite3")
        )
        self.save(saved)
        # As the program opens it: most editors are built when they are opened.
        self.window = MainWindow(self.factory, defer_startup_work=True)
        self.form = self.window.settings_form

    def save(self, settings: UserSettings) -> None:
        with self.factory.begin() as session:
            UserSettingsRepository(session).save(settings)

    @property
    def saved(self) -> UserSettings:
        with self.factory() as session:
            return UserSettingsRepository(session).read()

    @property
    def shown(self) -> UserSettings:
        return self.form.settings_from_controls()

    def open(self, field: str) -> QObject:
        editor = self.window.settings_workspace.open_field(field)
        assert editor is not None, field
        return editor

    def open_every_editor(self) -> None:
        for group in tuple(vars(self.window.settings_controls).values()):
            for form in group._forms if isinstance(group, DeferredSettingsGroup) else ():
                if form.editors is None:
                    self.open(form.fields[0])
                assert form.editors is not None, form.fields


@pytest.fixture
def desktop(tmp_path: Path, qtbot: Any) -> Callable[..., Desktop]:
    def make(**saved: Any) -> Desktop:
        made = Desktop(tmp_path, UserSettings(**saved))
        qtbot.addWidget(made.window)
        return made

    return make


def _differing(before: UserSettings, after: UserSettings) -> dict[str, tuple[object, object]]:
    return {
        field: (getattr(before, field), getattr(after, field))
        for field in UserSettings.model_fields
        if getattr(before, field) != getattr(after, field)
    }


# ---- the standing check ----------------------------------------------------------------------

_NAMES = ("Rock; Pop", "Talk, Live", "Jazz")


def _between_two_steps() -> UserSettings:
    """Every number setting near a middle no control has a step for, every list of folders or
    names with an entry that holds a separator."""

    defaults, found = UserSettings(), UserSettings()
    values: dict[str, object] = {}
    for field, info in UserSettings.model_fields.items():
        value = getattr(defaults, field)
        kinds = {type(value)} if value is not None else {*typing.get_args(info.annotation)}
        tries: tuple[object, ...] = ()
        if float in kinds:
            low, high = _limits(info.metadata, value or 0.0)
            tries = tuple(
                float(round(low + (high - low) * part, 7))
                for part in (Fraction(1234567, 10**7), Fraction(7654321, 10**7))
            )
        elif int in kinds and bool not in kinds:
            low, high = _limits(info.metadata, value or 0)
            tries = tuple(int(low + (high - low) * Fraction(part, 1000)) for part in (377, 731))
        elif isinstance(value, list):
            tries = (list(_NAMES), [f"C:/{name}" for name in _NAMES])
        elif isinstance(value, str) and field in _NAME_LISTS:
            tries = (join_names(_NAMES),)
        for candidate in tries:
            try:
                found = UserSettings(**{**values, field: candidate})  # type: ignore[arg-type]
            except ValueError:
                continue
            values[field] = candidate
            break
    return found


def _limits(metadata: list[Any], default: float) -> tuple[Fraction, Fraction]:
    low = next((m.ge for m in metadata if getattr(m, "ge", None) is not None), 0)
    high = next((m.le for m in metadata if getattr(m, "le", None) is not None), None)
    return Fraction(low), Fraction(max(default, 1) * 3 if high is None else high)


_NAME_LISTS = {
    "album_choice_charity_ensemble_names",
    "credit_model_composer_names",
    "jriver_own_fields",
    "library_container_folders",
    "plex_various_artists_convention_albums",
}


def test_saving_one_setting_changes_no_other(
    desktop: Callable[..., Desktop],
    monkeypatch: pytest.MonkeyPatch,
    temporary_worker_limit: None,
) -> None:
    before = _between_two_steps()
    changed = _differing(UserSettings(), before)
    assert len(changed) > 160
    assert {"ai_research_report_run_budget_usd", "recovery_max_bytes"} <= changed.keys()
    made = desktop()
    made.save(before)
    made.form.refresh_from_database()
    assert _differing(before, made.shown) == {}
    # Each editor built from the settings, and filled again with them.
    made.open_every_editor()
    assert _differing(before, made.shown) == {}
    made.form.discard_settings_changes()
    assert _differing(before, made.shown) == {}

    monkeypatch.setattr(settings_form, "confirm_recognition_settings", lambda *_a, **_k: True)
    recursive = made.open("default_recursive")
    assert isinstance(recursive, QAbstractButton)
    recursive.setChecked(not before.default_recursive)
    made.form.save_settings()

    assert _differing(before, made.saved).keys() == {"default_recursive"}
    QApplication.processEvents()


# ---- numbers and sizes -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "stored"),
    [
        ("duplicate_copies_duration_tolerance_seconds", 0.16),
        ("ai_research_report_run_budget_usd", 0.4999),
        ("musicbrainz_requests_per_second", 0.75),
        ("audio_trim_keep_seconds", 0.25),
    ],
)
def test_a_number_field_shows_the_stored_number(
    desktop: Callable[..., Desktop], field: str, stored: float
) -> None:
    made = desktop(**{field: stored})
    spin = made.open(field)
    assert isinstance(spin, QDoubleSpinBox)
    assert spin.value() == stored
    assert getattr(made.shown, field) == stored
    spin.setValue(0.5)
    assert getattr(made.shown, field) == 0.5
    spin.setValue(stored)
    assert getattr(made.shown, field) == stored


def test_a_number_field_goes_back_to_its_own_decimals(qtbot: Any) -> None:
    spin = QDoubleSpinBox()
    qtbot.addWidget(spin)
    spin.setDecimals(1)
    for value, text in ((0.16, "0.16"), (2.0, "2.0"), (0.1234567, "0.123457"), (30.0, "30.0")):
        show_number(spin, value)
        assert spin.text() == spin.locale().toString(value, "f", len(text.split(".")[1]))


@pytest.mark.parametrize("size", [500 * MIB, 5_200 * MIB])
def test_an_imported_recovery_limit_stays_exact(desktop: Callable[..., Desktop], size: int) -> None:
    """An import is a draft: 500 MiB was saved as 1 GiB."""

    made = desktop()
    made.form._set_settings_controls(UserSettings(recovery_max_bytes=size))
    assert made.shown.recovery_max_bytes == size
    made.form.save_settings()
    assert made.saved.recovery_max_bytes == size

    gib = made.window.settings_controls.recovery_max_gib_setting
    gib.setValue(7)
    assert made.shown.recovery_max_bytes == 7 * GIB


# ---- a contradiction is looked for in what is really saved -----------------------------------

_CIRCLE = "Alice = Bob; Bob = Alice"


def test_a_contradiction_with_a_setting_saved_elsewhere_is_not_saved(
    desktop: Callable[..., Desktop],
) -> None:
    made = desktop(rule_conflict_updates="warn_only")
    spelling = made.open("artist_name_preferred_spellings")
    assert isinstance(spelling, QPlainTextEdit)
    spelling.setPlainText("Alice = Bob\nBob = Alice")
    elsewhere = made.saved.model_copy(
        update={"rule_conflict_updates": "refuse_unresolvable", "theme": "light"}
    )
    made.save(elsewhere)

    made.form.save_settings()

    assert made.saved == elsewhere
    assert made.window.settings_save_status.text() == "Not saved · rules without a winner"
    # The window shows what was saved elsewhere, and the refused edit is still there.
    assert _differing(elsewhere, made.shown) == {
        "artist_name_preferred_spellings": ("98 Degrees = 98°", _CIRCLE)
    }
    spelling.setPlainText("Alice = Bob")
    made.form.save_settings()
    assert made.saved.artist_name_preferred_spellings == "Alice = Bob"


def test_one_choice_that_contradicts_the_saved_rules_is_not_saved(
    desktop: Callable[..., Desktop],
) -> None:
    made = desktop(rule_conflict_updates="warn_only")
    elsewhere = made.saved.model_copy(update={"rule_conflict_updates": "refuse_unresolvable"})
    made.save(elsewhere)

    problem = made.form.save_choice("artist_name_preferred_spellings", _CIRCLE)

    assert problem
    assert made.saved == elsewhere
    assert made.window._user_settings.artist_name_preferred_spellings != _CIRCLE


# ---- the setup window ------------------------------------------------------------------------


def test_a_choice_of_the_setup_reaches_an_editor_that_opens_later(
    desktop: Callable[..., Desktop],
) -> None:
    made = desktop()
    unsaved = made.open("default_recursive")
    assert isinstance(unsaved, QAbstractButton)
    unsaved.setChecked(False)
    fields = ("plex_enabled", "plex_refresh_metadata", "ai_evidence_ollama_url", "deezer_enabled")
    previous = made.window._user_settings
    chosen = previous.model_copy(
        update={
            "plex_enabled": not previous.plex_enabled,
            "plex_refresh_metadata": not previous.plex_refresh_metadata,
            "ai_evidence_ollama_url": "http://127.0.0.1:11500",
            "deezer_enabled": not previous.deezer_enabled,
        }
    )
    assert made.window.navigation_controller._persist_setup(chosen)
    made.form.show_saved_setup(previous, fields)

    for field in fields:
        made.open(field)
    assert _differing(made.saved, made.shown) == {"default_recursive": (True, False)}
    made.form.save_settings()
    assert _differing(chosen, made.saved) == {"default_recursive": (True, False)}


# ---- a name that holds a separator stays one name --------------------------------------------


@pytest.mark.parametrize(
    "field", ["fingerprint_skip_folders", "duplicate_copies_analysis_skip_folders"]
)
def test_a_folder_with_a_semicolon_in_its_name_stays_one_folder(
    desktop: Callable[..., Desktop], field: str
) -> None:
    folders = ["Radio; Talk", "X:\\Audio\\One, Two"]
    made = desktop(**{field: folders})
    edit = made.open(field)
    assert isinstance(edit, QPlainTextEdit)
    assert edit.toPlainText() == "Radio; Talk\nX:\\Audio\\One, Two"
    edit.setPlainText("Radio; Talk\n\n  Podcasts \npodcasts\n")
    made.form.save_settings()
    assert getattr(made.saved, field) == ["Radio; Talk", "Podcasts"]


@pytest.mark.parametrize("field", sorted(_NAME_LISTS))
def test_a_name_with_a_comma_stays_one_name(desktop: Callable[..., Desktop], field: str) -> None:
    made = desktop(**{field: "Blue; Green"})
    assert getattr(made.saved, field) == "Blue, Green"  # as every version read and saved it
    edit = made.open(field)
    assert isinstance(edit, QPlainTextEdit)
    assert edit.toPlainText() == "Blue\nGreen"
    edit.setPlainText("Blue, Green")
    made.form.save_settings()
    saved = getattr(made.saved, field)
    assert [name for name in split_names(saved) if name] == ["Blue, Green"]
    assert UserSettings(**{field: saved}) == made.saved.model_copy()
    if field == "library_container_folders":
        assert library_containers(saved) == ("Blue, Green",)


# ---- the tool pages --------------------------------------------------------------------------


def test_the_tempo_of_a_playlist_rule_stays_as_it_was_saved(qtbot: Any) -> None:
    rows = PlaylistRules()
    qtbot.addWidget(rows)
    rule = {"bpm_min": 119.96, "bpm_max": 128.04}
    rows.set_rule(rule)
    kept = rows.rule()
    assert (kept["bpm_min"], kept["bpm_max"]) == (119.96, 128.04)
