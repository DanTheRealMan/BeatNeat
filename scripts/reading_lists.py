"""Build the volunteer reading lists from the English messages and editable draft catalogs."""

from __future__ import annotations

import argparse
import html
from collections import Counter
from gettext import GNUTranslations, NullTranslations
from io import BytesIO
from pathlib import Path

from beatneat.messages import LANGUAGES, Message

if __package__:
    from .message_catalog import SOURCES, Entries, compile_po, extract
else:
    from message_catalog import SOURCES, Entries, compile_po, extract

INDEX = Path(__file__).with_name("reading_contexts.txt")
OUTPUT = SOURCES / "reading"
type Selection = dict[str, tuple[int, str]]

# The page owning a shared message counts it once. Keep context families together.
PAGES = {
    "home": ("Start", "Accueil", "Inicio"),
    (
        "review apply confirm decision detail joinalbum joinstatus "
        "keys research standing why wikidata"
    ): (
        "Prüfen",
        "Vérification",
        "Revisión",
    ),
    "library release_fill local_lyrics": ("Bibliothek", "Bibliothèque", "Biblioteca"),
    "duplicates look recover": ("Duplikate", "Doublons", "Duplicados"),
    "activity undo": ("Aktivität", "Activité", "Actividad"),
    (
        "tools decode decode_result effect integrity_recheck changed_files "
        "m3u playlists recipe recheck scope sync_dialog"
    ): (
        "Werkzeuge",
        "Outils",
        "Herramientas",
    ),
    "analytics accuracy refit gboards gcards gmood gnotes gplayed grelations gstrip gtime": (
        "Analysen",
        "Statistiques",
        "Estadísticas",
    ),
    "claudeplay nameerror naming settings": ("Einstellungen", "Paramètres", "Ajustes"),
    "setup installer": ("Einrichtung", "Installation", "Configuración inicial"),
    "alerts dialog help nav tray": (
        "Menüs, Dialoge und Hilfe",
        "Menus, fenêtres et aide",
        "Menús, diálogos y ayuda",
    ),
}
PAGE_FOR = {prefix: group for group in PAGES for prefix in group.split()}

# These instructions belong to the reading lists only. None are application messages.
INTRO = {
    "de": (
        "BeatNeat auf Deutsch",
        "BeatNeat hilft Ihnen, Ihre Musiksammlung zu ordnen. Bitte vergleichen Sie die "
        "deutschen Entwürfe mit dem englischen Original. Ist klar, was sich ändert, was "
        "erhalten bleibt und wann Sie den Vorgang rückgängig machen können? Nennen Sie "
        "in Ihrer Antwort die Satznummer und schlagen Sie eine bessere Formulierung vor.",
        "Platzhalter wie `{count}` ersetzt BeatNeat später durch Werte. Die Zahlen vor "
        "den Varianten zeigen, welche Form bei welcher Anzahl erscheint.",
        "Warnungen und Bestätigungen",
        "Zuerst prüfen · mögliche Datenverluste",
        "Weitere Warnungen und Bestätigungen",
        "Nr.",
        "Englisch",
        "Deutscher Entwurf",
        "Übrige Texte nach Seite",
        "Seite",
        "Anzahl",
    ),
    "fr": (
        "BeatNeat en français",
        "BeatNeat vous aide à organiser votre bibliothèque musicale. Comparez la "
        "traduction proposée avec le texte anglais. Comprenez-vous ce qui va changer, ce "
        "qui sera conservé et dans quels cas vous pourrez annuler l\u2019opération\u202f? "
        "Dans votre réponse, indiquez le numéro de la phrase et suggérez un autre texte.",
        "BeatNeat remplace les champs comme `{count}` par des valeurs. Les nombres devant "
        "les variantes indiquent quand chaque forme apparaît.",
        "Avertissements et confirmations",
        "À lire en premier · risque de perte de données",
        "Autres avertissements et confirmations",
        "Nº",
        "Anglais",
        "Traduction proposée",
        "Autres textes par page",
        "Page",
        "Nombre",
    ),
    "es": (
        "BeatNeat en español",
        "BeatNeat te ayuda a organizar tu biblioteca de música. Compara el borrador con "
        "el original en inglés. ¿Se entiende qué va a cambiar, qué se conserva y cuándo "
        "puedes deshacer la operación? En tu respuesta, indica el número de la frase "
        "y sugiere una redacción más clara.",
        "BeatNeat sustituye los marcadores como `{count}` por valores. Los números que "
        "preceden a las variantes indican cuándo aparece cada forma.",
        "Avisos y confirmaciones",
        "Lee primero · riesgo de perder datos",
        "Otros avisos y confirmaciones",
        "N.º",
        "Inglés",
        "Borrador en español",
        "Otros textos por página",
        "Página",
        "Cantidad",
    ),
}


def read_selection(entries: Entries, path: Path = INDEX) -> Selection:
    """Numbers are permanent review references, independent of wording and priority."""
    choices: Selection = {}
    numbers: set[int] = set()
    for line, row in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not row or row.startswith("#"):
            continue
        parts = row.split()
        if len(parts) != 3 or not parts[0].isdecimal():
            raise ValueError(f"{path.name} line {line}: expected number, priority and context")
        number, tier, key = int(parts[0]), parts[1], parts[2]
        if (
            number < 1
            or number in numbers
            or key in choices
            or key not in entries
            or tier not in {"risk", "other"}
        ):
            raise ValueError(f"{path.name} line {line}: invalid or duplicate entry {row}")
        numbers.add(number)
        choices[key] = number, tier
    if not choices:
        raise ValueError("No reading list entries")
    return choices


def _cell(text: str) -> str:
    """Keep draft punctuation literal inside a GitHub Markdown table."""
    return html.escape(text, quote=False).translate({ord(c): f"&#{ord(c)};" for c in r"\|[]*_~`"})


def _pair(msg: Message, draft: NullTranslations, language: str) -> tuple[str, str]:
    if not msg.plural:
        return _cell(msg.text), _cell(draft.pgettext(msg.context, msg.text))
    # Use the catalog's rules. French and Spanish have a third form for whole millions.
    counts = (1, 2) if language == "de" else (1, 2, 1_000_000)
    originals, translations = [], []
    for n in counts:
        label = f"{n:,}".replace(",", " ") + " · "
        originals.append(label + _cell(msg.text if n == 1 else msg.plural))
        translations.append(label + _cell(draft.npgettext(msg.context, msg.text, msg.plural, n)))
    return "<br>".join(originals), "<br>".join(translations)


def render(language: str, entries: Entries, selected: Selection, draft: NullTranslations) -> str:
    title, intro, fields, part, first, other, no, source, target, rest, page, count = INTRO[
        language
    ]
    lines = [f"# {title}", "", intro, "", fields, "", f"## 1. {part} ({len(selected)})", ""]
    remaining: Counter[str] = Counter()
    groups: dict[tuple[str, str], list[tuple[int, str]]] = {}
    for key in entries:
        group = PAGE_FOR.get(key.partition(".")[0])
        if not group:
            raise ValueError(f"Assign a page for {key}")
        if key in selected:
            number, tier = selected[key]
            groups.setdefault((tier, group), []).append((number, key))
        else:
            remaining[group] += 1
    index = LANGUAGES.index(language)
    for tier, heading in (("risk", first), ("other", other)):
        total = sum(1 for _, priority in selected.values() if priority == tier)
        lines.extend([f"### {heading} ({total})", ""])
        for group, names in PAGES.items():
            items = groups.get((tier, group))
            if not items:
                continue
            lines.extend(
                [
                    f"#### {names[index]}",
                    "",
                    f"| {no} | {source} | {target} |",
                    "| ---: | --- | --- |",
                ]
            )
            for number, key in sorted(items):
                english, translated = _pair(entries[key][1], draft, language)
                lines.append(f"| {number} | {english} | {translated} |")
            lines.append("")
    lines.extend(
        [f"## 2. {rest} ({remaining.total()})", "", f"| {page} | {count} |", "| --- | ---: |"]
    )
    for group, names in PAGES.items():
        lines.append(f"| [{names[index]}](../{language}.po) | {remaining[group]} |")
    return "\n".join(lines) + "\n"


def generate(output: Path = OUTPUT, *, write: bool) -> None:
    entries = extract()
    selected = read_selection(entries)
    for language in LANGUAGES:
        source = (SOURCES / f"{language}.po").read_text(encoding="utf-8")
        draft = GNUTranslations(BytesIO(compile_po(language, source, entries)))
        data = render(language, entries, selected, draft).encode("utf-8")
        path = output / f"{language}.md"
        if len(data) >= 500_000:
            raise ValueError(f"{path.name} exceeds the GitHub reading list size budget")
        if write:
            output.mkdir(exist_ok=True)
            path.write_bytes(data)
        elif not path.is_file() or path.read_bytes() != data:
            raise ValueError(f"Stale {path.name}. Run scripts/reading_lists.py --write.")
        risk = sum(tier == "risk" for _, tier in selected.values())
        print(
            f"{language}: {risk} priority, {len(selected)} listed, "
            f"{len(entries) - len(selected)} remaining, {len(data)} bytes"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    generate(write=parser.parse_args().write)
