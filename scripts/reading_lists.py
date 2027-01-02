"""Build the volunteer reading lists from the English messages and editable draft catalogs.

GitHub shows no page of more than 500,000 bytes, so a list has parts: ``de.md`` with the guide and
a table that names the part of each number, then ``de-2.md`` and so on. A page of the program
stays whole, and all languages have the same parts."""

from __future__ import annotations

import argparse
import html
from collections import Counter
from gettext import GNUTranslations, NullTranslations
from io import BytesIO
from pathlib import Path

from beatneat.messages import LANGUAGES, Message

if __package__:
    from .message_catalog import SOURCES, Entries, compile_po, extract, waiting
else:
    from message_catalog import SOURCES, Entries, compile_po, extract, waiting

INDEX = Path(__file__).with_name("reading_contexts.txt")
OUTPUT = SOURCES / "reading"
PART_BYTES = 400_000  # room below GitHub's limit for texts that get longer
_BLOCK_BYTES = PART_BYTES - 10_000  # the guide, the headings and the two small tables
type Selection = dict[str, tuple[int, str]]
type Block = tuple[str, str]  # "risk" or "other", and the group of PAGES
type Part = tuple[Block, ...]

# The page owning a shared message counts it once. Keep context families together.
PAGES = {
    "home work startup": ("Start", "Accueil", "Inicio"),
    (
        "review inbox apply confirm decision detail joinalbum joinstatus "
        "keys research standing why wikidata"
    ): (
        "Prüfen",
        "Vérification",
        "Revisión",
    ),
    "library albums release_fill local_lyrics processing removal": (
        "Bibliothek",
        "Bibliothèque",
        "Biblioteca",
    ),
    "duplicates look recover": ("Duplikate", "Doublons", "Duplicados"),
    "activity undo jobs recovery system write": ("Aktivität", "Activité", "Actividad"),
    (
        "tools tools_tags tools_audio tools_plex decode decode_result "
        "effect integrity_recheck changed_files write_space "
        "m3u playlists recipe recheck rename scope sync_dialog"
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
    "claudeplay database_copies moved_folder nameerror naming settings": (
        "Einstellungen",
        "Paramètres",
        "Ajustes",
    ),
    "setup installer": ("Einrichtung", "Installation", "Configuración inicial"),
    "full_auto auto": ("Vollautomatik", "Mode automatique", "Modo automático"),
    "intake": ("Eingang", "Arrivée", "Entrada"),
    "alerts assistant dialog help nav tray window guide search": (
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

# Part, its pages, its numbers; the line above the table; the link of the further parts.
PARTS = {
    "de": (
        "Teil",
        "Seiten",
        "Nummern",
        "Diese Liste hat {count} Teile. So finden Sie eine Satznummer:",
        "Anleitung und Übersicht aller Teile",
    ),
    "fr": (
        "Partie",
        "Pages",
        "Numéros",
        "Cette liste compte {count} parties. Pour retrouver le numéro d\u2019une phrase\u202f:",
        "Consignes et sommaire de toutes les parties",
    ),
    "es": (
        "Parte",
        "Páginas",
        "Números",
        "Esta lista tiene {count} partes. Así encuentras el número de una frase:",
        "Instrucciones e índice de todas las partes",
    ),
}


def read_selection(entries: Entries, path: Path = INDEX) -> Selection:
    """Numbers are permanent review references, independent of wording and priority.

    A tool text can have its number before it has a translation. The lists show it as soon as all
    drafts have it."""
    choices: Selection = {}
    numbers: set[int] = set()
    later = set(waiting()) - entries.keys()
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
            or (key not in entries and key not in later)
            or tier not in {"risk", "other"}
        ):
            raise ValueError(f"{path.name} line {line}: invalid or duplicate entry {row}")
        numbers.add(number)
        choices[key] = number, tier
    if not choices:
        raise ValueError("No reading list entries")
    return {key: choice for key, choice in choices.items() if key not in later}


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


def _group(key: str) -> str:
    group = PAGE_FOR.get(key.partition(".")[0])
    if not group:
        raise ValueError(f"Assign a page for {key}")
    return group


def _rows(
    language: str, entries: Entries, selected: Selection, draft: NullTranslations
) -> dict[Block, list[tuple[int, str]]]:
    """The table lines of each block, in the order of their numbers."""
    rows: dict[Block, list[tuple[int, str]]] = {}
    for key, (number, tier) in selected.items():
        english, translated = _pair(entries[key][1], draft, language)
        line = f"| {number} | {english} | {translated} |"
        rows.setdefault((tier, _group(key)), []).append((number, line))
    return {block: sorted(lines) for block, lines in rows.items()}


def split(lists: list[dict[Block, list[tuple[int, str]]]]) -> tuple[Part, ...]:
    """Fill the parts with whole pages in their order. The longest language decides for all.

    Only a page too long for one part is divided: its first warnings, then the others."""

    def size(blocks: Part) -> int:
        return max(
            sum(len(line.encode()) + 1 for block in blocks for _, line in rows.get(block, ()))
            for rows in lists
        )

    parts: list[Part] = [()]
    for group in PAGES:
        whole: Part = tuple((tier, group) for tier in ("risk", "other"))
        for unit in (whole,) if size(whole) <= _BLOCK_BYTES else ((block,) for block in whole):
            if parts[-1] and size(parts[-1] + unit) > _BLOCK_BYTES:
                parts.append(())
            parts[-1] += unit
    return tuple(parts)


def _file(language: str, part: int) -> str:
    return f"{language}.md" if part == 1 else f"{language}-{part}.md"


def _numbers(parts: tuple[Part, ...], rows: dict[Block, list[tuple[int, str]]]) -> list[str]:
    """Each part's numbers from and to. A number that no list shows does not end a range."""
    at = {block: index for index, part in enumerate(parts) for block in part}
    ranges: list[list[list[int]]] = [[] for _ in parts]
    last = None
    for number, index in sorted((n, at[block]) for block in rows for n, _ in rows[block]):
        if index == last:
            ranges[index][-1][1] = number
        else:
            ranges[index].append([number, number])
        last = index
    return [
        ", ".join(f"{low}\u2013{high}" if low < high else f"{low}" for low, high in part)
        for part in ranges
    ]


def render(
    language: str,
    entries: Entries,
    rows: dict[Block, list[tuple[int, str]]],
    parts: tuple[Part, ...],
    part: int = 1,
) -> str:
    title, intro, fields, warnings, first, other, no, source, target, rest, page, count = INTRO[
        language
    ]
    part_name, pages_name, numbers_name, several, guide = PARTS[language]
    index = LANGUAGES.index(language)
    if part == 1:
        lines = [f"# {title}", "", intro, "", fields, ""]
        if len(parts) > 1:
            lines += [several.format(count=len(parts)), ""]
            lines += [f"| {part_name} | {pages_name} | {numbers_name} |", "| ---: | --- | --- |"]
            for at, (blocks, numbers) in enumerate(
                zip(parts, _numbers(parts, rows), strict=True), 1
            ):
                shown = {group for block in blocks if block in rows for group in block[1:]}
                names = ", ".join(PAGES[group][index] for group in PAGES if group in shown)
                lines.append(f"| [{part_name} {at}]({_file(language, at)}) | {names} | {numbers} |")
            lines.append("")
    else:
        lines = [f"# {title} · {part_name} {part}", "", f"[{guide}]({_file(language, 1)})", ""]
        lines += [fields, ""]
    here = {block: rows[block] for block in parts[part - 1] if block in rows}
    lines.extend([f"## 1. {warnings} ({sum(map(len, here.values()))})", ""])
    for tier, heading in (("risk", first), ("other", other)):
        total = sum(len(lines_) for block, lines_ in here.items() if block[0] == tier)
        lines.extend([f"### {heading} ({total})", ""])
        for group, names_ in PAGES.items():
            if (tier, group) not in here:
                continue
            lines += [f"#### {names_[index]}", ""]
            lines += [f"| {no} | {source} | {target} |", "| ---: | --- | --- |"]
            lines += [line for _, line in here[tier, group]]
            lines.append("")
    if part > 1:
        return "\n".join(lines[:-1]) + "\n"
    listed = Counter({group: 0 for group in PAGES})
    for (_, group), found in rows.items():
        listed[group] += len(found)
    remaining = Counter(_group(key) for key in entries)
    remaining.subtract(listed)
    lines.extend(
        [f"## 2. {rest} ({remaining.total()})", "", f"| {page} | {count} |", "| --- | ---: |"]
    )
    for group, names_ in PAGES.items():
        lines.append(f"| [{names_[index]}](../{language}.po) | {remaining[group]} |")
    return "\n".join(lines) + "\n"


def generate(output: Path = OUTPUT, *, write: bool) -> None:
    entries = extract()
    selected = read_selection(entries)
    lists = []
    for language in LANGUAGES:
        source = (SOURCES / f"{language}.po").read_text(encoding="utf-8")
        draft = GNUTranslations(BytesIO(compile_po(language, source, entries)))
        lists.append(_rows(language, entries, selected, draft))
    parts = split(lists)
    risk = sum(tier == "risk" for _, tier in selected.values())
    for language, rows in zip(LANGUAGES, lists, strict=True):
        files = {
            _file(language, part): render(language, entries, rows, parts, part).encode("utf-8")
            for part in range(1, len(parts) + 1)
        }
        for name, data in files.items():
            if len(data) >= PART_BYTES:
                raise ValueError(f"{name} exceeds the GitHub reading list size budget")
        old = [path for path in output.glob(f"{language}-*.md") if path.name not in files]
        if write:
            output.mkdir(exist_ok=True)
            for name, data in files.items():
                (output / name).write_bytes(data)
            for path in old:
                path.unlink()
        else:
            for name, data in files.items():
                path = output / name
                if not path.is_file() or path.read_bytes() != data:
                    raise ValueError(f"Stale {name}. Run scripts/reading_lists.py --write.")
            if old:
                raise ValueError(f"Stale {old[0].name}. Run scripts/reading_lists.py --write.")
        sizes = " + ".join(str(len(data)) for data in files.values())
        print(
            f"{language}: {risk} priority, {len(selected)} listed, "
            f"{len(entries) - len(selected)} remaining, {sizes} bytes"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    generate(write=parser.parse_args().write)
