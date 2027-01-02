"""The offline language trial, including its English escape route."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest


@pytest.mark.parametrize(
    "language,check,one,many",
    [
        ("de", "Prüfen Sie", "wartet auf Sie", "warten auf Sie"),
        ("fr", "Vérifiez", "vous attend", "vous attendent"),
        ("es", "Revise", "le espera", "le esperan"),
    ],
)
def test_inbox_addresses_the_reader_consistently(language, check, one, many):
    from beatneat.messages import load_catalog, using_catalog
    from beatneat.ui import messages_inbox, messages_inbox_run

    with using_catalog(load_catalog(language)):
        assert messages_inbox_run.INBOX_RUN_ALBUM().startswith(check)
        for count, ending in ((1, one), (2, many), (1_000_000, many)):
            assert messages_inbox.INBOX_COUNT_WAITS(n=count).endswith(ending)


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_scope_ends_and_malformed_or_missing_entries_fall_back(language: str) -> None:
    from beatneat.messages import Message, load_catalog, using_catalog
    from beatneat.ui import review_messages as words

    english = words.WELCOME()
    assert english == "Welcome to BeatNeat"
    with using_catalog(load_catalog(language)):
        assert words.WELCOME() != english
        if language != "pseudo":
            assert Message("missing", "Welcome to BeatNeat", "No translation here")() == english
        with using_catalog(load_catalog("../../de")):
            assert words.WELCOME() == english
        with ThreadPoolExecutor(1) as worker:
            assert worker.submit(words.WELCOME).result() == english
    assert words.WELCOME() == english


def test_unusable_translation_cannot_rewrite_or_hide_the_arguments() -> None:
    from gettext import NullTranslations

    from beatneat.messages import Catalog, Message, using_catalog

    class Broken(NullTranslations):
        def pgettext(self, context: str, message: str) -> str:
            return context

    path = r"M:\Music\{name}\<01> Órbita.mp3"
    for unsafe in ("", "   ", "Missing", "{path.name}", "{path[0]}", "{path!r}", "<i>{path}</i>"):
        with using_catalog(Catalog("de", Broken())):
            message = Message(unsafe, "Restore {path}", "Before Undo", fields={"path": "text"})
            assert message(path=path) == f"Restore {path}"
    with pytest.raises(ValueError):
        message()


def test_number_date_and_count_use_explicit_locales_without_changing_data() -> None:
    from PySide6.QtCore import QLocale

    from beatneat.messages import Message, load_catalog, using_catalog
    from beatneat.ui import review_messages as words

    before = QLocale().name()
    measure = Message(
        "test.measure",
        "{amount} · {day}",
        "Formatting only",
        fields={"amount": "number", "day": "date"},
    )
    with using_catalog(load_catalog("de")):
        assert measure(amount=1234.5, day=date(2026, 12, 18)) == "1.234,5 · 18.12.26"
        assert words.APPLY_TITLE(n=1) == "1 Änderung anwenden"
        assert words.APPLY_TITLE(n=2) == "2 Änderungen anwenden"
        assert "1.000.000" in words.APPLY_TITLE(n=1_000_000)
    with using_catalog(load_catalog("fr")):
        assert words.APPLY_TITLE(n=0) == "Appliquer 0 modification"
        assert words.APPLY_TITLE(n=2) == "Appliquer 2 modifications"
        assert "1\u202f000\u202f000" in words.APPLY_TITLE(n=1_000_000)
    with using_catalog(load_catalog("es")):
        assert words.APPLY_TITLE(n=0) == "Aplicar 0 cambios"
        assert words.APPLY_TITLE(n=1) == "Aplicar 1 cambio"
        assert words.APPLY_TITLE(n=1_000_000) == "Aplicar 1.000.000 de cambios"
    assert words.APPLY_TITLE(n=1_000_000) == "Apply 1,000,000 changes"
    assert QLocale().name() == before
    for bad in (True, -1, 1.1, "4"):
        with pytest.raises(ValueError):
            words.APPLY_TITLE(n=bad)


def test_expansion_keeps_a_supplied_value_exact() -> None:
    from beatneat.messages import Message, load_catalog, using_catalog

    with using_catalog(load_catalog("pseudo")):
        word = "Illustration"
        label = Message("test.label", word, "Width stress")()
        assert len(label) >= 1.35 * len(word)
        assert not label.isascii()
        path = r"M:\Music\{track}\Déjà vu.mp3"
        assert (
            Message("test.place", "{path}", "No changes", fields={"path": "text"})(path=path)
            == path
        )


def test_every_message_of_the_program_reaches_the_translations() -> None:
    """A file of messages that the catalogue does not read stays English in every language, and
    nothing else says so."""

    import ast
    from pathlib import Path

    from scripts.message_catalog import extract

    known, unread = set(extract(everything=True)), []
    source = Path(__file__).resolve().parents[2] / "src"
    for path in source.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "Message(" not in text:
            continue
        for node in ast.walk(ast.parse(text)):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "Message"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and node.args[0].value not in known
            ):
                unread.append(f"{path.name}: {node.args[0].value}")
    assert not unread


@pytest.mark.parametrize("language", ["en", "de", "fr", "es", "pseudo"])
def test_every_named_field_can_be_supplied_to_the_renderer(language: str) -> None:
    from beatneat.messages import Message, load_catalog, using_catalog
    from beatneat.ui import review_messages as words

    samples = {"text": "Outlaw {name}", "number": 7, "date": date(2025, 7, 31)}
    with using_catalog(load_catalog(language)):
        for entry in vars(words).values():
            if isinstance(entry, Message):
                arguments = {k: samples[t] for k, t in entry.fields.items()}
                if entry.plural:
                    arguments["n"] = 7
                assert entry(**arguments), entry.context
