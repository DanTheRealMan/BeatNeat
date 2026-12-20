"""The trial may show a current draft. A release requires approval in every important part."""

import sys
from pathlib import Path

import pytest
from scripts import help_sections
from scripts.guide_site.catalog import inspect_language
from scripts.guide_site.sections import Section

INTRO = Section("intro", "# Setup\n\n[First steps](guide.md#start)\n")
WARNING = Section("warning", "## Recovery\n\n> [!WARNING]\n> Keep a backup.\n")
DRAFT = "# Installation\n\n[Début](guide.md#start)"
PAGES = {"guide": [INTRO], "app": [WARNING]}


def test_reviewer_can_read_the_exact_source_for_an_in_app_entry(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["help_sections.py", "--source", "app.tour.navigation"])
    assert help_sections.main() == 0
    output = capsys.readouterr().out
    assert "app.tour.navigation" in output
    assert "# Move between workspaces" in output


def entry(section: Section, text: str, *, approved: bool = True) -> str:
    return (
        f'[sections."{section.key}"]\n'
        f'source_sha256 = "{section.digest}"\n'
        f"approved = {str(approved).lower()}\n"
        f"text = '''\n{text}\n'''\n"
    )


def catalog(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "fr.toml"
    path.write_text('language = "fr"\n' + body, "utf8")
    return path


def test_only_important_parts_block_release_including_the_program(tmp_path: Path) -> None:
    intro = entry(INTRO, DRAFT)
    with pytest.raises(ValueError, match="missing"):
        inspect_language("fr", PAGES, catalog(tmp_path, intro)).require_approval()
    body = intro + entry(WARNING, "## Récupération\n\n> [!WARNING]\n> Gardez une copie.")
    ready = inspect_language("fr", PAGES, catalog(tmp_path, body))
    ready.require_approval()
    assert not ready.issues
    assert ready.current[INTRO.key].strip() == DRAFT


def test_even_approved_translation_of_an_old_warning_is_unusable(tmp_path: Path) -> None:
    old = Section("warning", WARNING.markdown.replace("a backup", "two backups"))
    body = entry(old, "## Récupération\n\n> [!WARNING]\n> Gardez deux copies.")
    trial = inspect_language("fr", PAGES, catalog(tmp_path, body))
    assert trial.issues == {"intro": "missing", "warning": "stale"}
    assert not trial.current
    with pytest.raises(ValueError, match="stale"):
        trial.require_approval()


def test_current_draft_is_for_preview_only(tmp_path: Path) -> None:
    path = catalog(tmp_path, entry(INTRO, DRAFT, approved=False))
    trial = inspect_language("fr", PAGES, path)
    assert trial.current["intro"].strip() == DRAFT
    assert trial.issues == {"intro": "unapproved", "warning": "missing"}
    with pytest.raises(ValueError, match="unapproved"):
        trial.require_approval()


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("#start", "#broken"),
        ("guide.md", "another.md"),
        ("intro", "unlisted"),
        ("true", '"yes"'),
        ("true", "1"),
        ('"fr"', '"de"'),
        (INTRO.digest, "unknown"),
        ("approved", "reviewed"),
        ("Début", "<script>bad()</script>"),
    ],
)
def test_malformed_or_misleading_translation_is_refused(tmp_path: Path, old: str, new: str) -> None:
    path = catalog(tmp_path, entry(INTRO, DRAFT))
    path.write_text(path.read_text("utf8").replace(old, new), "utf8")
    with pytest.raises(ValueError):
        inspect_language("fr", PAGES, path)


def test_missing_catalog_means_every_section_needs_translation(tmp_path: Path) -> None:
    trial = inspect_language("es", PAGES, tmp_path / "missing.toml")
    assert trial.issues == {"intro": "missing", "warning": "missing"}


@pytest.mark.parametrize("language", ["es", "de", "fr"])
def test_pilot_and_further_drafts_never_count_as_approved(language: str) -> None:
    from scripts.guide_site.sections import english_pages

    pages = english_pages()
    trial = inspect_language(language, pages)
    assert "glossary.album-artist" in trial.current
    assert trial.issues["glossary.album-artist"] == "unapproved"
    assert len(trial.issues) == sum(map(len, pages.values()))
    assert set(trial.issues.values()) <= {"unapproved", "missing"}
    with pytest.raises(ValueError, match="unapproved"):
        trial.require_approval()


def test_long_lists_stay_whole_for_review_and_fallback(tmp_path: Path) -> None:
    english = Section("steps", "# Steps\n\n1. Read.\n2. Check.\n")
    path = catalog(
        tmp_path,
        f'[sections.steps]\nsource_sha256 = "{english.digest}"\n'
        "approved = false\nparts = 2\ncontinued_list = true\n",
    )
    folder = tmp_path / "review/fr"
    folder.mkdir(parents=True)
    (folder / "steps.1.md").write_text("# Étapes\n\n1. Lire.\n", "utf8")
    (folder / "steps.2.md").write_text("2. Vérifier.\n", "utf8")
    trial = inspect_language("fr", {"page": [english]}, path)
    assert trial.current == {"steps": "# Étapes\n\n1. Lire.\n2. Vérifier.\n"}
    assert trial.issues == {"steps": "unapproved"}

    changed = Section("steps", english.markdown.replace("Check.", "Check first."))
    stale = inspect_language("fr", {"page": [changed]}, path)
    assert not stale.current
    assert stale.issues == {"steps": "stale"}

    (folder / "steps.2.md").write_text("2. [Voir](other.md)\n", "utf8")
    with pytest.raises(ValueError):
        inspect_language("fr", {"page": [english]}, path)


def test_review_parts_cannot_be_silently_dropped(tmp_path: Path) -> None:
    path = catalog(
        tmp_path,
        f'[sections.intro]\nsource_sha256 = "{INTRO.digest}"\n'
        "approved = true\nparts = 2\ncontinued_list = false\n",
    )
    folder = tmp_path / "review/fr"
    folder.mkdir(parents=True)
    (folder / "intro.1.md").write_text(DRAFT, "utf8")
    with pytest.raises(ValueError, match=r"intro\.2\.md"):
        inspect_language("fr", PAGES, path)
