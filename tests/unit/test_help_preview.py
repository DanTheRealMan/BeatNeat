"""The offline preview uses the same navigation and checks as the English export."""

import sys
from pathlib import Path

import pytest
from scripts import docs_site
from scripts.guide_site.catalog import PENDING, Trial
from scripts.guide_site.check import audit_resources, compare
from scripts.guide_site.preview import localized_pages
from scripts.guide_site.render import render, source_html
from scripts.guide_site.sections import Section

GUIDE = "docs/user-guide.md"
OUTSIDE = "docs/data-safety.md"


def test_preview_keeps_english_targets_and_indexes_exactly_the_displayed_text() -> None:
    parts = [
        Section("intro", "# Home\n\n[Details](data-safety.md#limits)"),
        Section("item", "## First\n\nFirst English paragraph."),
        Section("next", "## First\n\n> [!WARNING]\n> Stop here."),
    ]
    guide = {GUIDE: parts}
    pages = {GUIDE: "".join(s.html for s in parts), OUTSIDE: source_html("# Limits\n\nText.")}
    trial = Trial(
        "fr",
        {"intro": "# Accueil\n\n[Détails](data-safety.md#limits)", "item": "## Choix\n\nBonjour."},
        {"next": "stale"},
    )
    result = localized_pages(pages, guide, trial)
    assert result[OUTSIDE].index(PENDING["fr"]) < result[OUTSIDE].index("Limits")
    body = render(GUIDE, result[GUIDE], set(result))
    assert not compare(GUIDE, result[GUIDE], body, set(result))
    assert audit_resources(body).ids == {"home", "first", "first-1"}
    assert 'href="data-safety.html#limits"' in body
    assert body.count(PENDING["fr"]) == 1
    assert "Stop here." in body and "markdown-alert-warning" in body
    assert 'lang="fr"' in body
    search = docs_site.search_script(result)
    assert '["user-guide.html#first","Accueil","Choix","Bonjour."]' in search
    assert "First English paragraph" not in search
    assert "Stop here." in search and "#first-1" in search


def test_release_build_refuses_unapproved_help_before_creating_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    output = tmp_path / "release"
    monkeypatch.setattr(
        sys, "argv", ["docs_site.py", "--output", str(output), "--release-language", "de"]
    )
    with pytest.raises(ValueError, match="release blocked"):
        docs_site.main()
    assert not output.exists()


def test_incomplete_language_is_never_selected_by_default() -> None:
    page = "docs/glossary.md"
    pages = docs_site.build_pages()
    assert "###" not in pages[page]
    assert "Album artist" in pages[page] and "Albuminterpret" not in pages[page]
    assert "help:glossary." not in pages[page]
    assert not any(label in pages[page] for label in PENDING.values())


def test_fallback_repeats_no_chapter_navigation() -> None:
    nav = "**[User guide](../user-guide.md)** · Next: [Next](next.md)"
    part = Section("chapter", f"# A chapter\n\n{nav}\n\nA paragraph.\n\n{nav}\n")
    trial = Trial("es", {}, {"chapter": "missing"})
    result = localized_pages({GUIDE: part.html}, {GUIDE: [part]}, trial)
    assert result[GUIDE].count("Next:") == 1
    assert result[GUIDE].index("A paragraph.") < result[GUIDE].index("Next:")


@pytest.mark.parametrize("last_translated", [False, True])
def test_translated_chapter_keeps_only_the_final_navigation(last_translated: bool) -> None:
    nav = "**[User guide](../user-guide.md)** · Next: [Next](next.md)"
    translated = "**[Guía de uso](../user-guide.md)** · Siguiente: [Otro](next.md)"
    intro = Section("intro", f"# A chapter\n\n{nav}\n\nA paragraph.\n")
    end = Section("end", f"## End\n\nLast paragraph.\n\n{nav}\n")
    texts = {"intro": f"# Un capítulo\n\n{translated}\n\nUn párrafo.\n"}
    if last_translated:
        texts["end"] = f"## Fin\n\nÚltimo párrafo.\n\n{translated}\n"
    result = localized_pages(
        {GUIDE: intro.html + end.html}, {GUIDE: [intro, end]}, Trial("es", texts, {})
    )[GUIDE]
    assert result.count('href="next.md"') == 1
    assert result.index("</h2>") < result.index('href="next.md"')
    assert ("Siguiente:" if last_translated else "Next:") in result


def test_preview_does_not_remove_a_unique_leading_link() -> None:
    intro = Section("intro", "# A chapter\n\n**[How it works](guide.md)**\n")
    trial = Trial("es", {"intro": "# Un capítulo\n\n**[Cómo funciona](guide.md)**\n"}, {})
    result = localized_pages({GUIDE: intro.html}, {GUIDE: [intro]}, trial)
    assert result[GUIDE].count('href="guide.md"') == 1
