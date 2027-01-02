"""Keep the names of actions consistent with their buttons in the language trial."""

import re

import pytest
from scripts.message_catalog import extract

from beatneat.messages import load_catalog


@pytest.fixture(scope="module")
def words():
    entries = extract()

    def translate(language, context, n=1):
        _, message = entries[context]
        translations = load_catalog(language).translations
        if message.plural:
            return translations.npgettext(context, message.text, message.plural, n)
        return translations.pgettext(context, message.text)

    return translate


def test_french_undo_explanations_name_undo_instead_of_cancel(words):
    undo = words("fr", "tools.artist_images.undo")
    assert undo == "Annuler la modification"
    contexts = (
        "activity.recovery_check.mark",
        "activity.recovery_check.marked",
        "activity.recovery_space.intro",
        "activity.recovery_space.kept",
        "activity.recovery_space.needed",
        "library.unreadable.reversibility",
        "library.unreadable.stop",
        "tools.artist_images.keep",
        "tools.artist_images.reversible",
        "tools.tag_import.undo",
        "tools.tag_import.written",
    )
    assert not [
        key for key in contexts if any(undo not in words("fr", key, n) for n in (1, 2, 10**6))
    ]
    assert words("fr", "library.unreadable.cancel") == "Annuler…"


@pytest.mark.parametrize(
    ("language", "start", "copy"),
    [("de", "Starten", "Kopieren"), ("fr", "Démarrer", "Copier"), ("es", "Iniciar", "Copiar")],
)
def test_status_buttons_are_verbs(words, language, start, copy):
    assert (words(language, "tray.tray_panel.start"), words(language, "tray.tray_logs.copy")) == (
        start,
        copy,
    )
    for key in ("tray.tray_health.start", "tray.tray_health.stopped"):
        assert start in words(language, key)


def test_french_recovery_refuses_changes(words):
    assert "refusées" in words("fr", "window.writer_access.took")


def test_french_instructions_name_the_actual_buttons(words):
    check = words("fr", "tray.tray_health.check")
    for suffix in ("again", "allow", "connection", "foot", "match", "saved", "try", "versions"):
        assert check in words("fr", "tray.tray_health." + suffix)
    for key in (
        "settings.database_size.error",
        "settings.database_size.paused",
        "library.unreadable.more",
    ):
        assert "Reprendre" in words("fr", key)


@pytest.mark.parametrize("language", ["de", "fr"])
def test_index_instructions_match_the_button(words, language):
    for count in (1, 2):
        assert words(language, "library.index") in words(
            language, "library.saved_views.pending", count
        )


@pytest.mark.parametrize("language", ["fr", "es"])
def test_database_instructions_name_the_action_and_window(words, language):
    assert words(language, "settings.action.database_backup") in words(
        language, "settings.database_size.hint"
    )
    for suffix in ("pause", "cancel"):
        # The window's own title, not the name of the job in it.
        assert words(language, "recover.db.title") in words(
            language, "settings.database_size." + suffix
        )


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_paths_to_settings_name_the_real_pages(words, language):
    group = words(language, "settings.group.updates")
    section = words(language, "settings.section.diagnostics")
    for key in (
        "activity.strip.update_tip",
        "settings.database_size.hint",
        "setup.data_move.dismiss",
        "setup.data_move.request",
        "setup.install_offers.later_hint",
        "setup.install_offers.retry",
    ):
        assert f"> {group}" in words(language, key), key
    for key in ("settings.database_size.hint", "setup.install_offers.later_hint"):
        assert f"> {section}" in words(language, key), key


def test_no_french_sentence_calls_undo_what_cancel_is_called():
    """The bare word Annuler is Cancel. A button that says what it undoes is fine."""
    translations = load_catalog("fr").translations
    # "Annuler" and then a verb: the word stands for the command itself.
    command = re.compile(
        r"\b(?:commande|[Uu]tilisez|[Cc]hoisissez|à) Annuler\b(?! (?:la|le|l.|cette|ces|ce)\b)"
        r"|\bAnnuler (?:ne |peut|permet|remet|restaure|rétablit|supprime|retire|vérifie)",
    )
    wrong = {
        context: text
        for context, (_, message) in extract().items()
        if re.search(r"\bUndo\b", message.text)
        and command.search(text := translations.pgettext(context, message.text))
    }
    assert wrong == {}


@pytest.mark.parametrize(("language", "verb"), [("fr", "Retirer"), ("es", "Quitar")])
def test_interrupted_copies_are_removed(words, language, verb):
    for suffix in ("clear", "question"):
        assert verb in words(language, "activity.interrupted_stage." + suffix)


@pytest.mark.parametrize(("language", "title"), [("fr", "Listes Plex"), ("es", "Listas de Plex")])
def test_saved_view_column_title(words, language, title):
    assert words(language, "library.saved_views.column_plex_playlists") == title


def test_spanish_destination(words):
    assert words("es", "setup.data_move.target") == "A"


def test_german_kept_files(words):
    assert "bleiben bereits geschriebene Dateien erhalten" in words("de", "tray.tray_panel.kept")
